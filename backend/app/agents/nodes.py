from collections import defaultdict
from datetime import date, timedelta

from langgraph.types import interrupt

from app.core.config import get_settings
from app.core.db import SessionLocal
from app.models import Vendor, Warehouse, PurchaseOrder, POStatus
from app.agents import db_tools, reasoning_log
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
    target_product_id = state.get("target_product_id")
    db = SessionLocal()
    try:
        low_stock = db_tools.find_low_stock_items(db, product_id=target_product_id)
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
                        f"Product: {item['product_name']}\n"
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
                    "product_name": item["product_name"],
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
                    "product_name": item["product_name"],
                    "predicted_qty": forecast_row.predicted_qty,
                    "confidence": forecast_row.confidence,
                    "method": forecast_row.method,
                    "ai_adjusted": False,
                    "baseline_qty": baseline["predicted_qty"],
                })

        if forecasts:
            lines = "\n".join(
                f"- {f['product_name']} ({f['sku']}): predicted demand {f['predicted_qty']} units over 30 days "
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
        assignments: dict[int, dict] = {}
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
            subject = f"{item['sku']} ({item['product_name']})"
            options_text = "\n".join(
                f"- id {c['vendor_product_id']}: {c['vendor_name']}, "
                f"${c['unit_cost']:.2f}/unit, {c['lead_time_days']}-day lead time, "
                f"{int(c['reliability_score'] * 100)}% reliability, "
                f"min order {c['min_order_qty']}, composite score {c['composite_score']}"
                for c in candidates
            )

            if len(candidates) > 1:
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
                    log_meta={"node": "supplier_scoring", "run_id": run_id, "subject": subject},
                )
                if result:
                    chosen = next(c for c in candidates if c["vendor_product_id"] == result["choice_id"])
                    rationale = result["rationale"]
                    ai_chosen = True

            reasoning_log.log_final_decision(
                node="supplier_scoring",
                run_id=run_id,
                subject=subject,
                candidates=options_text,
                chosen=chosen["vendor_name"],
                rationale=rationale,
                ai_chosen=ai_chosen,
            )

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

        if len(assignments) == 1:
            # Scoped (single-product) runs resolve to exactly one vendor —
            # cache it on the run row so the Runs list can show it directly
            # without joining through purchase orders.
            from app.models import AgentRun
            only_assignment = next(iter(assignments.values()))
            run = db.query(AgentRun).get(run_id)
            if run:
                run.vendor_name = only_assignment["vendor_name"]
                db.commit()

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
        by_vendor: dict[int, list[dict]] = defaultdict(list)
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
            # Any currently-active disruption that plausibly raises what this
            # vendor actually charges (tariffs, a trade war, a factory/
            # trucker strike, currency swings, customs fees, a container
            # shortage — see PROCUREMENT_COST_CATEGORIES) — NOT freight-only
            # categories, since logistics hasn't booked a shipping route yet
            # at this point. `total_amount` below (and the PO actually
            # committed if approved) reflects this disrupted "actual" cost;
            # `baseline_total_amount` is what it would be with no disruption,
            # shown alongside it so a human reviewer can judge whether the
            # disruption surcharge is worth paying right now.
            impact = db_tools.vendor_cost_disruption_impact(db, vendor) if vendor else {"multiplier": 1.0, "disruptions": []}
            cost_multiplier = impact["multiplier"]
            lines = []
            # Every item in this group was assigned the same vendor, but
            # keep each item's own assigned unit cost/lead time (vendor
            # pricing can still vary per product).
            lead_time_days = vendor.lead_time_days if vendor else 7
            for item in items:
                assignment = item["_assignment"]
                baseline_unit_cost = assignment["unit_cost"]
                unit_cost = round(baseline_unit_cost * cost_multiplier, 2)
                lead_time_days = assignment["lead_time_days"]
                qty = db_tools.recommended_order_qty(
                    {**item, "unit_cost": unit_cost}, forecasts.get(item["product_id"])
                )
                lines.append({
                    "product_id": item["product_id"], "sku": item["sku"], "qty": qty,
                    "unit_cost": unit_cost, "baseline_unit_cost": baseline_unit_cost,
                    "warehouse_id": item["warehouse_id"],
                })
            total_amount = sum(l["qty"] * l["unit_cost"] for l in lines)
            baseline_total_amount = sum(l["qty"] * l["baseline_unit_cost"] for l in lines)
            expected_date = db_tools.current_sim_date(db) + timedelta(days=lead_time_days)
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
                    "baseline_total_amount": baseline_total_amount,
                    "cost_disruptions": [d.title for d in impact["disruptions"]],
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
    decisions: dict[int, dict] = {}
    if needs_approval:
        resume_value = interrupt(
            {
                "action_type": "review_purchase_orders",
                "drafts": [
                    {
                        "vendor_id": d["vendor_id"],
                        "vendor_name": d["vendor_name"],
                        "total_amount": d["total_amount"],
                        "baseline_total_amount": d["baseline_total_amount"],
                        "cost_disruptions": d["cost_disruptions"],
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
            total_qty = sum(l["qty"] for l in draft["lines"])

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
                extra={
                    "purchase_order_id": po_id, "total_amount": po_total,
                    "vendor_name": draft["vendor_name"], "total_qty": total_qty,
                },
            )

            approval_id = None
            po_extra = {"purchase_order_id": po_id, "vendor_name": draft["vendor_name"], "total_qty": total_qty}
            if draft["auto_approved"]:
                db_tools.auto_approve_po(db, po_id)
                db_tools.log_message(
                    db, run_id, "procurement",
                    f"PO {po_id} for ${po_total:.2f} is under the "
                    f"${settings.agent_auto_approve_below:.0f} auto-approval threshold — approved automatically.",
                    extra=po_extra,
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
                    extra=po_extra,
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

            # Ship on lanes that actually originate where this PO's vendor
            # is — an overseas vendor's goods move on an international
            # lane out of its region, not a US domestic truck route (and a
            # domestic vendor never ships "via Port of Shanghai"). This is
            # what brings the international route catalog — and its
            # disruption-driven rerouting — into real shipment bookings
            # instead of just the read-only Routes page.
            vendor = db.query(Vendor).get(po_action["vendor_id"]) if po_action.get("vendor_id") else None
            origin_region = (vendor.origin_region if vendor and vendor.origin_region else "North America")
            candidates = (
                db_tools.route_candidates_for_destination(db, destination, origin_region=origin_region)
                if destination else []
            )

            if not candidates:
                db_tools.log_message(
                    db, run_id, "logistics",
                    f"No candidate shipping routes on file out of {origin_region} into "
                    f"{destination or 'the destination warehouse'} for PO {po_action['purchase_order_id']} "
                    f"({po_action['vendor_name']}) — left unshipped.",
                )
                continue

            # The route that scores best on *undisrupted* baseline figures is
            # what the optimization would schedule with nothing going wrong
            # — the "as scheduled" lane. The route actually booked is chosen
            # below on *effective* (disruption-adjusted) figures instead,
            # which is how an active disruption on the scheduled lane gets
            # automatically routed around.
            scheduled = max(candidates, key=lambda c: c["baseline_composite_score"])

            top = candidates[0]
            chosen = top
            ai_chosen = False
            rationale = f"Best deterministic score on cost/transit-time/reliability ({top['composite_score']})."
            if top["active_disruptions"]:
                rationale += (
                    " Note: affected by " + ", ".join(d.title for d in top["active_disruptions"]) + "."
                )

            def _describe(c):
                disruption_note = ""
                if c["active_disruptions"]:
                    names = ", ".join(f"{d.category.value}: {d.title}" for d in c["active_disruptions"])
                    disruption_note = f"; AFFECTED BY: {names}"
                origin_label = f"{c['origin']}, {c['origin_country']}" if c.get("origin_country") else c["origin"]
                return (
                    f"- id {c['route_id']}: {c['carrier']} ({c['mode']}) via {origin_label}, "
                    f"baseline ${c['cost']:.2f}/{c['avg_transit_days']}d → "
                    f"effective ${c['effective_cost']:.2f}/{c['effective_transit_days']}d, "
                    f"{int(c['effective_reliability_score'] * 100)}% on-time{disruption_note}"
                )

            options_text = "\n".join(_describe(c) for c in candidates)
            logistics_subject = f"PO {po_action['purchase_order_id']} ({po_action['vendor_name']}) -> {destination}"

            if len(candidates) > 1:
                result = decide(
                    system_prompt=(
                        "You are the logistics agent in a supply-chain AI pipeline. Choose the best "
                        "shipping route for this purchase order, weighing cost, transit time, and "
                        "carrier reliability together. Each option's 'effective' cost/transit/reliability "
                        "already accounts for any active real-world disruptions on that lane (tariffs, "
                        "strikes, canal restrictions, congestion, weather, etc.) — judge options on those "
                        "effective figures, not the baseline ones, and prefer avoiding lanes with active "
                        "disruptions when a comparable undisrupted option exists. If you pick a route other "
                        "than the one marked SCHEDULED below, your rationale MUST say why — name the "
                        "disruption that made the scheduled lane worse and the cost/time this alternate saves. "
                        'Respond with ONLY JSON: {"choice_id": "<id>", "rationale": "<one sentence>"}'
                    ),
                    user_prompt=(
                        f"Purchase order total: ${po_action['total_amount']:.2f}\n"
                        f"Destination: {destination}\n"
                        f"SCHEDULED (best lane with zero disruptions): id {scheduled['route_id']}\n"
                        f"Route options:\n{options_text}"
                    ),
                    valid_ids={c["route_id"] for c in candidates},
                    id_key="choice_id",
                    log_meta={"node": "logistics", "run_id": run_id, "subject": logistics_subject},
                )
                if result:
                    chosen = next(c for c in candidates if c["route_id"] == result["choice_id"])
                    rationale = result["rationale"]
                    ai_chosen = True

            reasoning_log.log_final_decision(
                node="logistics",
                run_id=run_id,
                subject=logistics_subject,
                candidates=options_text,
                chosen=f"{chosen['carrier']} via {chosen['origin']}",
                rationale=rationale,
                ai_chosen=ai_chosen,
            )

            rerouted = chosen["route_id"] != scheduled["route_id"]
            reroute_reason = None
            if rerouted:
                disruption_names = (
                    ", ".join(d.title for d in scheduled["active_disruptions"])
                    or "active disruptions on that lane"
                )
                reroute_reason = (
                    f"Scheduled lane was {scheduled['carrier']} via "
                    f"{scheduled['origin']}{', ' + scheduled['origin_country'] if scheduled.get('origin_country') else ''}"
                    f"{_ocean_note(scheduled)} (normally ${scheduled['cost']:.2f}, "
                    f"total transit time of {scheduled['avg_transit_days']:.0f}d), but {disruption_names} "
                    f"pushed its effective cost to ${scheduled['effective_cost']:.2f} with a total transit time of "
                    f"{scheduled['effective_transit_days']:.0f}d — rerouted to {chosen['carrier']} via "
                    f"{chosen['origin']}{', ' + chosen['origin_country'] if chosen.get('origin_country') else ''}"
                    f"{_ocean_note(chosen)} instead (${chosen['effective_cost']:.2f}, total transit time of "
                    f"{chosen['effective_transit_days']:.0f}d)."
                )
                if ai_chosen:
                    reroute_reason += f" Agent's reasoning: {rationale}"

            shipment = db_tools.create_shipment_for_po(
                db, po_action["purchase_order_id"], chosen,
                scheduled_route=scheduled, reroute_reason=reroute_reason,
            )
            disruption_summary = (
                f" Active disruptions on this lane: "
                + ", ".join(d.title for d in chosen["active_disruptions"]) + "."
                if chosen["active_disruptions"] else ""
            )
            log_text = (
                f"PO {po_action['purchase_order_id']} shipped via {chosen['carrier']} "
                f"(${chosen['effective_cost']:.2f}, ~{chosen['effective_transit_days']}-day transit) — "
                f"{'AI-selected' if ai_chosen else 'best deterministic score'}. {rationale}{disruption_summary}"
            )
            if reroute_reason:
                log_text += f" REROUTED FROM SCHEDULED LANE: {reroute_reason}"
            db_tools.log_message(
                db, run_id, "logistics", log_text,
                extra={
                    "shipment_id": shipment.id,
                    "route_id": chosen["route_id"],
                    "purchase_order_id": po_action["purchase_order_id"],
                    "scheduled_route_id": scheduled["route_id"],
                    "rerouted": rerouted,
                    # Lets the UI offer a "Map" button only for a route that
                    # actually leaves North America, where a map earns its
                    # keep — a domestic truck lane has nothing worth mapping.
                    "mode": chosen["mode"],
                    "origin_region": chosen["origin_region"],
                    "origin_country": chosen.get("origin_country"),
                    "destination": destination,
                },
            )
            shipment_actions.append({
                "purchase_order_id": po_action["purchase_order_id"],
                "shipment_id": shipment.id,
                "route_id": chosen["route_id"],
                "scheduled_route_id": scheduled["route_id"],
                "rerouted": rerouted,
                "reroute_reason": reroute_reason,
                "carrier": chosen["carrier"],
                "origin": chosen["origin"],
                "distance_km": chosen["distance_km"],
                "cost": chosen["effective_cost"],
                "avg_transit_days": chosen["effective_transit_days"],
                "eta": shipment.eta.isoformat() if shipment.eta else None,
                "disrupted": bool(chosen["active_disruptions"]),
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


def _ocean_note(route: dict) -> str:
    """For a route candidate with a real computed ocean leg, a short
    parenthetical naming the ocean-specific distance and the slice of the
    lane's cost that distance actually drives — this is what explains *why*
    an international lane's cost/time moved, beyond just the final number."""
    if not route.get("ocean_distance_nm"):
        return ""
    return f" ({route['ocean_distance_nm']:,.0f} nm ocean leg, ${route['ocean_cost']:.2f} of that cost)"


def _po_is_approved(db, po_id: int) -> bool:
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
        rerouted = [s for s in shipment_actions if s.get("rerouted")]

        summary_prompt = (
            f"Low-stock items found: {len(low_stock)}\n"
            f"Demand forecasts computed: {len(forecasts)} ({len(ai_forecasts)} AI-adjusted)\n"
            f"Purchase orders auto-approved: {len(approved)} (total "
            f"${sum(p['total_amount'] for p in approved):.2f})\n"
            f"Purchase orders awaiting/decided by human approval: {len(awaiting)}\n"
            f"Shipments booked this run: {len(shipment_actions)} ({len(ai_routes)} AI-selected route)\n"
            f"Shipments rerouted off their scheduled lane due to disruptions: {len(rerouted)}"
            + (": " + "; ".join(s["reroute_reason"] for s in rerouted if s.get("reroute_reason")) if rerouted else "")
            + "\n"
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
