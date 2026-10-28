from collections import defaultdict
from datetime import date, timedelta

from langgraph.types import interrupt

from app.core.config import get_settings
from app.core.db import SessionLocal
from app.models import Vendor, Warehouse, PurchaseOrder, POStatus
from app.agents import db_tools
from app.agents.llm import narrate, decide, decide_forecast_adjustment
from app.agents.state import GraphState

settings = get_settings()


# ---------------------------------------------------------------------------
# Forecasting agent
# ---------------------------------------------------------------------------
#
# For each low-stock product, a deterministic weighted-moving-average
# baseline is always computed first (same approach as before). The LLM is
# then given that baseline plus the underlying trend/volatility stats and
# asked to propose an adjusted forecast — e.g. nudging a volatile or
# trending item up or down. Its answer is clamped to +/-40% of the
# baseline (see `decide_forecast_adjustment`), so the model can meaningfully
# shift the number but never produce a forecast wildly detached from the
# actual history. If the model is unreachable or returns something
# unusable, the baseline is used as-is.

def forecasting_node(state: GraphState) -> GraphState:
    run_id = state["run_id"]
    db = SessionLocal()
    try:
        low_stock = db_tools.find_low_stock_items(db)
        db_tools.log_message(
            db, run_id, "forecasting",
            f"Scanned inventory: {len(low_stock)} item(s) at or below reorder point.",
        )

        forecasts = []
        for item in low_stock:
            stats = db_tools.demand_stats_for_product(db, item["product_id"])
            baseline = db_tools.baseline_forecast_from_stats(stats)

            ai_result = None
            if stats["has_history"]:
                ai_result = decide_forecast_adjustment(
                    system_prompt=(
                        "You are the forecasting agent in a supply-chain AI pipeline. "
                        "Given recent demand statistics for a product, propose a 30-day demand "
                        "forecast. Weigh the trend and volatility — e.g. lean toward the upper "
                        "end of a reasonable range for a strongly trending-up, low-volatility "
                        "item, and be more conservative for a volatile one. "
                        'Respond with ONLY JSON: {"predicted_qty": <number>, "confidence": <0-1>, '
                        '"rationale": "<one sentence>"}'
                    ),
                    user_prompt=(
                        f"SKU: {item['sku']}\n"
                        f"Recent 30-day avg daily demand: {stats['recent_avg']}\n"
                        f"Prior period avg daily demand: {stats['older_avg']}\n"
                        f"Trend: {stats['trend_pct']}%\n"
                        f"Volatility (stdev of daily demand): {stats['volatility']}\n"
                        f"Sample size: {stats['sample_count']} days\n"
                        f"Deterministic baseline forecast (30-day horizon): {baseline['predicted_qty']} units"
                    ),
                    baseline_qty=baseline["predicted_qty"],
                )

            if ai_result:
                forecast_row = db_tools.save_forecast(
                    db, item["product_id"], run_id,
                    predicted_qty=ai_result["predicted_qty"],
                    confidence=ai_result["confidence"],
                    method="llm_adjusted_weighted_moving_average_90d",
                    rationale=ai_result["rationale"],
                )
                forecasts.append({
                    "product_id": item["product_id"],
                    "sku": item["sku"],
                    "predicted_qty": forecast_row.predicted_qty,
                    "confidence": forecast_row.confidence,
                    "method": forecast_row.method,
                    "ai_adjusted": True,
                    "baseline_qty": baseline["predicted_qty"],
                })
            else:
                forecast_row = db_tools.save_forecast(
                    db, item["product_id"], run_id,
                    predicted_qty=baseline["predicted_qty"],
                    confidence=baseline["confidence"],
                    method=baseline["method"],
                    rationale=None,
                )
                forecasts.append({
                    "product_id": item["product_id"],
                    "sku": item["sku"],
                    "predicted_qty": forecast_row.predicted_qty,
                    "confidence": forecast_row.confidence,
                    "method": forecast_row.method,
                    "ai_adjusted": False,
                    "baseline_qty": baseline["predicted_qty"],
                })

        if forecasts:
            lines = "\n".join(
                f"- {f['sku']}: predicted demand {f['predicted_qty']} units over 30 days "
                f"(confidence {int(f['confidence'] * 100)}%, "
                f"{'AI-adjusted from a ' + str(f['baseline_qty']) + '-unit baseline' if f['ai_adjusted'] else 'deterministic baseline'})"
                for f in forecasts
            )
            rationale = narrate(
                system_prompt=(
                    "You are the forecasting agent in a supply-chain AI pipeline. "
                    "Explain these demand forecasts in 2-4 concise sentences for a supply chain "
                    "manager. Be specific and practical, no fluff."
                ),
                user_prompt=f"Forecasts just computed:\n{lines}",
            )
        else:
            rationale = "No items are currently low on stock, so no new forecasts were needed this run."

        db_tools.log_message(db, run_id, "forecasting", rationale)

        return {
            "low_stock_items": low_stock,
            "forecasts": forecasts,
        }
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Supplier-scoring agent
# ---------------------------------------------------------------------------
#
# For every low-stock product, builds a deterministic, cost/lead-time/
# reliability-scored list of vendors able to supply it (`VendorProduct`
# options), and asks the LLM to choose among them — not just default to
# whichever vendor happens to be marked "preferred". The model's choice is
# restricted to the given candidate ids; an invalid or unreachable response
# falls back to the top deterministically-scored candidate.

def supplier_scoring_node(state: GraphState) -> GraphState:
    run_id = state["run_id"]
    low_stock = state.get("low_stock_items", [])
    if not low_stock:
        return {"vendor_assignments": {}}

    db = SessionLocal()
    try:
        assignments: dict[str, dict] = {}
        unsourced = []

        for item in low_stock:
            candidates = db_tools.vendor_candidates_for_product(db, item["product_id"])
            if not candidates:
                unsourced.append(item)
                continue

            top = candidates[0]
            chosen = top
            ai_chosen = False
            rationale = (
                f"Best deterministic score on cost/lead-time/reliability "
                f"({top['composite_score']})."
            )

            if len(candidates) > 1:
                options_text = "\n".join(
                    f"- id {c['vendor_product_id']}: {c['vendor_name']}, "
                    f"${c['unit_cost']:.2f}/unit, {c['lead_time_days']}-day lead time, "
                    f"{int(c['reliability_score'] * 100)}% reliability, "
                    f"min order {c['min_order_qty']}"
                    for c in candidates
                )
                result = decide(
                    system_prompt=(
                        "You are the supplier-scoring agent in a supply-chain AI pipeline. "
                        "Choose the best vendor option for this product, weighing unit cost, "
                        "lead time, and reliability together — not cost alone. "
                        'Respond with ONLY JSON: {"choice_id": "<id>", "rationale": "<one sentence>"}'
                    ),
                    user_prompt=f"Product: {item['sku']} ({item['product_name']})\nOptions:\n{options_text}",
                    valid_ids={c["vendor_product_id"] for c in candidates},
                    id_key="choice_id",
                )
                if result:
                    chosen = next(c for c in candidates if c["vendor_product_id"] == result["choice_id"])
                    rationale = result["rationale"]
                    ai_chosen = True

            assignments[item["product_id"]] = {
                "vendor_id": chosen["vendor_id"],
                "vendor_name": chosen["vendor_name"],
                "unit_cost": chosen["unit_cost"],
                "lead_time_days": chosen["lead_time_days"],
                "reliability_score": chosen["reliability_score"],
                "rationale": rationale,
                "ai_chosen": ai_chosen,
                "candidate_count": len(candidates),
            }

        if assignments:
            sku_by_product = {i["product_id"]: i["sku"] for i in low_stock}
            lines = "\n".join(
                f"- {sku_by_product.get(pid, pid)}: -> {a['vendor_name']} "
                f"(${a['unit_cost']:.2f}, {a['lead_time_days']}d, "
                f"{'AI-selected' if a['ai_chosen'] else 'best deterministic score'})"
                for pid, a in assignments.items()
            )
            summary = narrate(
                system_prompt=(
                    "You are the supplier-scoring agent in a supply-chain AI pipeline. "
                    "In 2-3 sentences, summarize these vendor selections for a supply chain "
                    "manager, noting any cases where a non-default vendor was chosen and why "
                    "that's reasonable."
                ),
                user_prompt=f"Vendor assignments just made:\n{lines}",
            )
        else:
            summary = "No vendor assignments were made this run."
        if unsourced:
            skus = ", ".join(i["sku"] for i in unsourced)
            summary += f" {len(unsourced)} item(s) have no vendor sourcing option on file: {skus}."

        db_tools.log_message(db, run_id, "supplier_scoring", summary)

        return {"vendor_assignments": assignments}
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Procurement agent
# ---------------------------------------------------------------------------

def procurement_node(state: GraphState) -> GraphState:
    """Drafts purchase orders for every low-stock vendor group (using the
    vendor each product was assigned to by `supplier_scoring_node`) and
    pauses on `interrupt()` for human approval on anything over the
    auto-approval threshold.

    IMPORTANT: when a node containing `interrupt()` is resumed, LangGraph
    re-runs the *entire node function from the top* — it does not continue
    from the middle. Any database write placed before an `interrupt()` call
    would therefore execute again on every resume (duplicate purchase
    orders, duplicate approval rows, duplicate log lines). To stay
    idempotent, this node is split into two phases:

      1. Planning (pure, deterministic, no DB writes): compute every
         candidate PO and collect a human decision for each one that needs
         it via `interrupt()`.
      2. Commit (runs exactly once, only after every decision in this node
         is known): write the purchase orders, approval records and agent
         log messages in a single pass.
    """
    run_id = state["run_id"]
    low_stock = state.get("low_stock_items", [])
    forecasts = {f["product_id"]: f for f in state.get("forecasts", [])}
    vendor_assignments = state.get("vendor_assignments", {})

    if not low_stock:
        db = SessionLocal()
        try:
            db_tools.log_message(db, run_id, "procurement", "Nothing to reorder — all inventory levels are healthy.")
        finally:
            db.close()
        return {"po_actions": []}

    # --- Phase 1: plan (read-only; safe to replay) ---------------------
    db = SessionLocal()
    try:
        by_vendor: dict[str, list[dict]] = defaultdict(list)
        unassigned = []
        for item in low_stock:
            assignment = vendor_assignments.get(item["product_id"])
            if assignment:
                by_vendor[assignment["vendor_id"]].append({**item, "_assignment": assignment})
            else:
                unassigned.append(item)

        drafts = []
        for vendor_id, items in by_vendor.items():
            vendor = db.query(Vendor).get(vendor_id)
            lines = []
            # Every item in this group was assigned the same vendor, but
            # keep each item's own assigned unit cost/lead time (vendor
            # pricing can still vary per product).
            lead_time_days = vendor.lead_time_days if vendor else 7
            for item in items:
                assignment = item["_assignment"]
                unit_cost = assignment["unit_cost"]
                lead_time_days = assignment["lead_time_days"]
                qty = db_tools.recommended_order_qty(
                    {**item, "unit_cost": unit_cost}, forecasts.get(item["product_id"])
                )
                lines.append({
                    "product_id": item["product_id"], "sku": item["sku"], "qty": qty,
                    "unit_cost": unit_cost, "warehouse_id": item["warehouse_id"],
                })
            total_amount = sum(l["qty"] * l["unit_cost"] for l in lines)
            expected_date = date.today() + timedelta(days=lead_time_days)
            # Simplification: a draft PO ships to a single destination
            # warehouse, so use the first line's warehouse for the whole PO.
            destination_warehouse_id = lines[0]["warehouse_id"] if lines else None
            drafts.append(
                {
                    "vendor_id": vendor_id,
                    "vendor_name": vendor.name if vendor else vendor_id,
                    "vendor_lead_time_days": lead_time_days,
                    "vendor_reliability": items[0]["_assignment"]["reliability_score"],
                    "lines": lines,
                    "total_amount": total_amount,
                    "expected_date": expected_date,
                    "destination_warehouse_id": destination_warehouse_id,
                    "auto_approved": total_amount <= settings.agent_auto_approve_below,
                }
            )
    finally:
        db.close()

    # --- Phase 2: collect human decisions for anything over threshold --
    # A single batched interrupt (rather than one interrupt() call per
    # vendor draft) keeps this reliable: LangGraph resumes a node by
    # re-running it from the top and feeding each interrupt() call its
    # matching resume value in call order. One call per node execution is
    # unambiguous; several sequential calls fed by a single resume per HTTP
    # request round-trip is easy to get out of sync with. The human reviews
    # every draft that needs a decision in one batch instead.
    needs_approval = [d for d in drafts if not d["auto_approved"]]
    decisions: dict[str, dict] = {}
    if needs_approval:
        resume_value = interrupt(
            {
                "action_type": "review_purchase_orders",
                "drafts": [
                    {
                        "vendor_id": d["vendor_id"],
                        "vendor_name": d["vendor_name"],
                        "total_amount": d["total_amount"],
                        "lines": d["lines"],
                    }
                    for d in needs_approval
                ],
            }
        )
        decided_by = resume_value.get("decided_by", "user")
        approval_id = resume_value.get("approval_id")
        for vendor_id, approved in (resume_value.get("decisions") or {}).items():
            decisions[vendor_id] = {"approved": bool(approved), "decided_by": decided_by, "approval_id": approval_id}

    # --- Phase 3: commit everything exactly once ------------------------
    db = SessionLocal()
    try:
        if unassigned:
            skus = ", ".join(i["sku"] for i in unassigned)
            db_tools.log_message(
                db, run_id, "procurement",
                f"Skipped {len(unassigned)} low-stock item(s) with no vendor sourcing option on file: {skus}. "
                "Add a vendor_products entry for these to let the agent draft a PO automatically.",
            )

        po_actions = []
        for draft in drafts:
            po = db_tools.create_draft_purchase_order(
                db, run_id, draft["vendor_id"], draft["lines"], draft["expected_date"]
            )
            po_id, po_total = po.id, po.total_amount

            line_summary = "\n".join(f"- {l['sku']}: qty {l['qty']} @ ${l['unit_cost']:.2f}" for l in draft["lines"])
            rationale = narrate(
                system_prompt=(
                    "You are the procurement agent in a supply-chain AI pipeline. In 2-3 sentences, "
                    "justify this draft purchase order to a supply chain manager, referencing the "
                    "vendor's lead time and reliability where relevant."
                ),
                user_prompt=(
                    f"Vendor: {draft['vendor_name']} "
                    f"(lead time {draft['vendor_lead_time_days'] or '?'} days, "
                    f"reliability {draft['vendor_reliability'] or '?'})\n"
                    f"Draft PO total: ${po_total:.2f}\nLines:\n{line_summary}"
                ),
            )
            db_tools.log_message(
                db, run_id, "procurement", rationale,
                extra={"purchase_order_id": po_id, "total_amount": po_total},
            )

            approval_id = None
            if draft["auto_approved"]:
                db_tools.auto_approve_po(db, po_id)
                db_tools.log_message(
                    db, run_id, "procurement",
                    f"PO {po_id} for ${po_total:.2f} is under the "
                    f"${settings.agent_auto_approve_below:.0f} auto-approval threshold — approved automatically.",
                )
            else:
                decision = decisions.get(draft["vendor_id"], {})
                approved = bool(decision.get("approved"))
                approval_id = decision.get("approval_id")
                db_tools.set_po_status(db, po_id, POStatus.approved if approved else POStatus.rejected)
                if approval_id:
                    db_tools.attach_po_to_approval(db, approval_id, po_id)
                db_tools.log_message(
                    db, run_id, "procurement",
                    f"PO {po_id} totals ${po_total:.2f}, above the auto-approval threshold. "
                    f"Human reviewer {'approved' if approved else 'rejected'} it.",
                )

            po_actions.append(
                {
                    "vendor_id": draft["vendor_id"],
                    "vendor_name": draft["vendor_name"],
                    "lines": draft["lines"],
                    "total_amount": po_total,
                    "expected_date": draft["expected_date"].isoformat(),
                    "destination_warehouse_id": draft["destination_warehouse_id"],
                    "auto_approved": draft["auto_approved"],
                    "purchase_order_id": po_id,
                    "approval_id": approval_id,
                }
            )

        return {"po_actions": po_actions}
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Logistics agent
# ---------------------------------------------------------------------------
#
# Two jobs: (1) for every approved PO from this run that hasn't shipped yet,
# score the candidate shipping routes into its destination warehouse and ask
# the LLM to pick one — balancing cost, transit time, and carrier
# reliability — falling back to the top-scored route if the model is
# unavailable; (2) check in-flight shipments against their ETA, same as
# before.

def logistics_node(state: GraphState) -> GraphState:
    run_id = state["run_id"]
    po_actions = state.get("po_actions", [])
    db = SessionLocal()
    try:
        shipment_actions = []
        approved_pos = [p for p in po_actions if p.get("purchase_order_id") and _po_is_approved(db, p["purchase_order_id"])]

        for po_action in approved_pos:
            warehouse = db.query(Warehouse).get(po_action["destination_warehouse_id"]) if po_action.get("destination_warehouse_id") else None
            destination = warehouse.name if warehouse else None
            candidates = db_tools.route_candidates_for_destination(db, destination) if destination else []

            if not candidates:
                db_tools.log_message(
                    db, run_id, "logistics",
                    f"No candidate shipping routes on file into "
                    f"{destination or 'the destination warehouse'} for PO {po_action['purchase_order_id']} — "
                    "left unshipped.",
                )
                continue

            top = candidates[0]
            chosen = top
            ai_chosen = False
            rationale = f"Best deterministic score on cost/transit-time/reliability ({top['composite_score']})."

            if len(candidates) > 1:
                options_text = "\n".join(
                    f"- id {c['route_id']}: {c['carrier']} via {c['origin']}, "
                    f"${c['cost']:.2f}, {c['avg_transit_days']}-day avg transit, "
                    f"{int(c['reliability_score'] * 100)}% on-time"
                    for c in candidates
                )
                result = decide(
                    system_prompt=(
                        "You are the logistics agent in a supply-chain AI pipeline. Choose the best "
                        "shipping route for this purchase order, weighing cost, transit time, and "
                        "carrier reliability together. "
                        'Respond with ONLY JSON: {"choice_id": "<id>", "rationale": "<one sentence>"}'
                    ),
                    user_prompt=(
                        f"Purchase order total: ${po_action['total_amount']:.2f}\n"
                        f"Destination: {destination}\nRoute options:\n{options_text}"
                    ),
                    valid_ids={c["route_id"] for c in candidates},
                    id_key="choice_id",
                )
                if result:
                    chosen = next(c for c in candidates if c["route_id"] == result["choice_id"])
                    rationale = result["rationale"]
                    ai_chosen = True

            shipment = db_tools.create_shipment_for_po(db, po_action["purchase_order_id"], chosen)
            db_tools.log_message(
                db, run_id, "logistics",
                f"PO {po_action['purchase_order_id']} shipped via {chosen['carrier']} "
                f"(${chosen['cost']:.2f}, ~{chosen['avg_transit_days']}-day transit) — "
                f"{'AI-selected' if ai_chosen else 'best deterministic score'}. {rationale}",
                extra={"shipment_id": shipment.id, "route_id": chosen["route_id"]},
            )
            shipment_actions.append({
                "purchase_order_id": po_action["purchase_order_id"],
                "shipment_id": shipment.id,
                "route_id": chosen["route_id"],
                "carrier": chosen["carrier"],
                "cost": chosen["cost"],
                "avg_transit_days": chosen["avg_transit_days"],
                "ai_chosen": ai_chosen,
            })

        issues = db_tools.find_delayed_shipments(db)
        if issues:
            lines = "\n".join(
                f"- tracking {i['tracking_number'] or i['shipment_id']}: {i['days_late']} day(s) past ETA"
                for i in issues
            )
            rationale = narrate(
                system_prompt=(
                    "You are the logistics agent in a supply-chain AI pipeline. In 2-3 sentences, "
                    "summarize these shipment delays for a supply chain manager and suggest a next action "
                    "(e.g. contact carrier, expedite, notify affected orders)."
                ),
                user_prompt=f"Delayed shipments:\n{lines}",
            )
        else:
            rationale = "No shipments are currently past their ETA — logistics is on track."
        db_tools.log_message(db, run_id, "logistics", rationale)
        return {"shipment_issues": issues, "shipment_actions": shipment_actions}
    finally:
        db.close()


def _po_is_approved(db, po_id: str) -> bool:
    po = db.query(PurchaseOrder).get(po_id)
    return bool(po and po.status == POStatus.approved)


# ---------------------------------------------------------------------------
# Supervisor — compiles a final run summary
# ---------------------------------------------------------------------------

def supervisor_node(state: GraphState) -> GraphState:
    run_id = state["run_id"]
    db = SessionLocal()
    try:
        low_stock = state.get("low_stock_items", [])
        po_actions = state.get("po_actions", [])
        shipment_issues = state.get("shipment_issues", [])
        shipment_actions = state.get("shipment_actions", [])
        forecasts = state.get("forecasts", [])

        approved = [p for p in po_actions if p["auto_approved"]]
        awaiting = [p for p in po_actions if not p["auto_approved"]]
        ai_forecasts = [f for f in forecasts if f.get("ai_adjusted")]
        ai_routes = [s for s in shipment_actions if s.get("ai_chosen")]

        summary_prompt = (
            f"Low-stock items found: {len(low_stock)}\n"
            f"Demand forecasts computed: {len(forecasts)} ({len(ai_forecasts)} AI-adjusted)\n"
            f"Purchase orders auto-approved: {len(approved)} (total "
            f"${sum(p['total_amount'] for p in approved):.2f})\n"
            f"Purchase orders awaiting/decided by human approval: {len(awaiting)}\n"
            f"Shipments booked this run: {len(shipment_actions)} ({len(ai_routes)} AI-selected route)\n"
            f"Delayed shipments flagged: {len(shipment_issues)}\n"
        )
        summary = narrate(
            system_prompt=(
                "You are the supervisor agent closing out a supply-chain run. Write a short "
                "executive summary (3-5 sentences) of what the forecasting, supplier-scoring, "
                "procurement, and logistics agents did this run, for a supply chain manager "
                "skimming a dashboard."
            ),
            user_prompt=summary_prompt,
        )
        db_tools.log_message(db, run_id, "supervisor", summary)
        return {"summary": summary}
    finally:
        db.close()
