"""Deterministic data-access helpers the agent nodes use to read/write
supply-chain state in PostgreSQL. Keeping these separate from the graph
nodes makes the decision logic easy to unit test without standing up
LangGraph or Ollama.

Functions named `*_candidates` compute a bounded, pre-scored option set
(vendors for a product, shipping routes for a destination); functions
named `score_*` give those candidates a deterministic composite score.
Nodes pass these candidate sets to the LLM to choose from (see
`app.agents.llm.decide`) and fall back to the top-scored candidate — i.e.
`candidates[0]` — whenever the model is unavailable or returns something
unusable. The scoring itself never comes from the model: it's plain
normalized arithmetic, kept deterministic and auditable on purpose.
"""
from datetime import date, datetime, timedelta
from statistics import mean, pstdev

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import (
    InventoryItem,
    Product,
    Vendor,
    VendorProduct,
    DemandRecord,
    DemandForecast,
    PurchaseOrder,
    PurchaseOrderLine,
    ShippingRoute,
    RouteDisruption,
    DisruptionEvent,
    DisruptionStatus,
    DisruptionCategory,
    Shipment,
    ShipmentStatus,
    POStatus,
    AgentMessage,
    ApprovalRequest,
    ApprovalStatus,
    SimulationClock,
)


def current_sim_date(db: Session) -> date:
    """The current *simulated* calendar date — the time evolver's Year/Month
    (day fixed at 1; only month-level granularity is tracked), not real
    wall-clock time. Used for business dates that should move with "Next
    Month" (a PO's order/expected date, a shipment's ship date, a
    forecast's forecast date) so the Trends page's monthly buckets stay
    meaningful even when several simulated months are advanced within one
    real sitting — without that, every order placed in the same real
    session would land in the same real-world month regardless of which
    simulated month it was actually placed in.

    This intentionally does NOT touch `created_at`/`updated_at` columns
    anywhere — those stay real wall-clock timestamps, which is what a real
    production app's audit trail should record (when the row was actually
    written), as distinct from the simulated business calendar this
    function reads.

    Read-only: if the clock hasn't been started yet, this matches
    `simulation.start_simulation`'s own default (today's real date) without
    creating a row, so behavior is identical to today's until "Next Month"
    is first advanced.
    """
    clock = db.get(SimulationClock, "singleton")
    if clock is None:
        return date.today()
    return date(clock.year, clock.month, 1)

settings = get_settings()


def log_message(db: Session, run_id: int, agent_name: str, content: str, role: str = "agent", extra: dict | None = None):
    msg = AgentMessage(run_id=run_id, agent_name=agent_name, role=role, content=content, extra_data=extra)
    db.add(msg)
    db.commit()
    return msg


def find_low_stock_items(db: Session, product_id: int | None = None) -> list[dict]:
    query = db.query(InventoryItem)
    if product_id:
        query = query.filter(InventoryItem.product_id == product_id)
    items = query.all()
    low = []
    for it in items:
        # Floor at zero: once on-hand is zero there is nothing sellable, no
        # matter how many units are on paper "reserved" — a negative
        # available quantity would be confusing to show a human reviewer and
        # doesn't correspond to anything a buyer could actually order.
        available = max(0, (it.qty_on_hand or 0) - (it.qty_reserved or 0))
        if available <= it.reorder_point:
            product: Product = it.product
            low.append(
                {
                    "inventory_item_id": it.id,
                    "product_id": product.id,
                    "sku": product.sku,
                    "product_name": product.name,
                    "warehouse_id": it.warehouse_id,
                    "qty_available": available,
                    "reorder_point": it.reorder_point,
                    "reorder_qty": it.reorder_qty,
                    "preferred_vendor_id": product.preferred_vendor_id,
                    "unit_cost": product.unit_cost,
                }
            )
    return low


# ---------------------------------------------------------------------------
# Demand forecasting
# ---------------------------------------------------------------------------

def demand_stats_for_product(db: Session, product_id: int, days: int = 90) -> dict:
    """Summary statistics over recent demand history: recent/older averages,
    trend, and volatility. This is the deterministic baseline both the plain
    forecast and the LLM-adjusted forecast are built from.
    """
    cutoff = date.today() - timedelta(days=days)
    records = (
        db.query(DemandRecord)
        .filter(DemandRecord.product_id == product_id, DemandRecord.record_date >= cutoff)
        .order_by(DemandRecord.record_date)
        .all()
    )

    if not records:
        return {
            "has_history": False,
            "recent_avg": 1.0,
            "older_avg": 1.0,
            "trend_pct": 0.0,
            "volatility": 0.0,
            "sample_count": 0,
        }

    qtys = [r.qty_sold for r in records]
    recent = qtys[-30:] if len(qtys) >= 30 else qtys
    older = qtys[:-30] if len(qtys) > 30 else []
    recent_avg = mean(recent) if recent else mean(qtys)
    older_avg = mean(older) if older else recent_avg
    trend = (recent_avg - older_avg) / max(older_avg, 1)
    volatility = pstdev(qtys) if len(qtys) > 1 else 0.0

    return {
        "has_history": True,
        "recent_avg": round(recent_avg, 2),
        "older_avg": round(older_avg, 2),
        "trend_pct": round(trend * 100, 1),
        "volatility": round(volatility, 2),
        "sample_count": len(qtys),
    }


def baseline_forecast_from_stats(stats: dict, horizon_days: int = 30) -> dict:
    """Weighted moving average over recent demand, with a trend adjustment
    clamped to +/-50%. Explainable, cheap, and used as both the forecast
    shown when the LLM is skipped/unavailable and the bounding reference
    an LLM-adjusted forecast is clamped around.
    """
    if not stats["has_history"]:
        predicted_daily = 1.0
        confidence = 0.3
    else:
        trend = stats["trend_pct"] / 100
        predicted_daily = max(stats["recent_avg"] * (1 + max(min(trend, 0.5), -0.5)), 0)
        confidence = min(0.95, 0.5 + stats["sample_count"] / 200)

    return {
        "predicted_qty": round(predicted_daily * horizon_days, 1),
        "confidence": round(confidence, 2),
        "method": "weighted_moving_average_90d",
    }


def save_forecast(
    db: Session,
    product_id: int,
    run_id: int,
    predicted_qty: float,
    confidence: float,
    method: str,
    horizon_days: int = 30,
    rationale: str | None = None,
) -> DemandForecast:
    forecast = DemandForecast(
        product_id=product_id,
        forecast_date=current_sim_date(db),
        horizon_days=horizon_days,
        predicted_qty=predicted_qty,
        confidence=confidence,
        method=method,
        rationale=rationale,
        agent_run_id=run_id,
    )
    db.add(forecast)
    db.commit()
    db.refresh(forecast)
    return forecast


def set_forecast_rationale(db: Session, forecast_id: int, rationale: str):
    f = db.query(DemandForecast).get(forecast_id)
    if f:
        f.rationale = rationale
        db.commit()


def recommended_order_qty(low_stock_item: dict, forecast: dict | None) -> int:
    base = low_stock_item["reorder_qty"]
    if forecast:
        # Cover the forecast horizon on top of the base reorder quantity,
        # minus what's already available.
        needed = max(forecast["predicted_qty"] - low_stock_item["qty_available"], 0)
        return int(max(base, round(needed)))
    return base


# ---------------------------------------------------------------------------
# Supplier scoring
# ---------------------------------------------------------------------------

def _normalize(value: float, lo: float, hi: float, higher_is_better: bool) -> float:
    """Scale `value` to 0-1 given the range [lo, hi] in the candidate set.
    Returns 1.0 for every candidate when the set has no spread (nothing to
    discriminate on), rather than dividing by zero.
    """
    if hi <= lo:
        return 1.0
    frac = (value - lo) / (hi - lo)
    return frac if higher_is_better else 1 - frac


def vendor_candidates_for_product(db: Session, product_id: int) -> list[dict]:
    """Every vendor able to supply this product (its `VendorProduct` sourcing
    options), each with a deterministic composite score weighing cost, lead
    time, and the vendor's overall reliability. Sorted best-first, so
    `candidates[0]` is always the safe deterministic fallback choice.
    """
    rows = (
        db.query(VendorProduct)
        .filter(VendorProduct.product_id == product_id)
        .all()
    )
    if not rows:
        return []

    costs = [r.unit_cost for r in rows]
    leads = [r.lead_time_days for r in rows]
    cost_lo, cost_hi = min(costs), max(costs)
    lead_lo, lead_hi = min(leads), max(leads)

    candidates = []
    for r in rows:
        vendor: Vendor = r.vendor
        cost_score = _normalize(r.unit_cost, cost_lo, cost_hi, higher_is_better=False)
        lead_score = _normalize(r.lead_time_days, lead_lo, lead_hi, higher_is_better=False)
        reliability_score = vendor.reliability_score or 0.0
        composite = round(0.4 * cost_score + 0.3 * lead_score + 0.3 * reliability_score, 4)
        candidates.append(
            {
                "vendor_product_id": r.id,
                "vendor_id": vendor.id,
                "vendor_name": vendor.name,
                "unit_cost": r.unit_cost,
                "lead_time_days": r.lead_time_days,
                "min_order_qty": r.min_order_qty,
                "reliability_score": reliability_score,
                "composite_score": composite,
            }
        )
    candidates.sort(key=lambda c: c["composite_score"], reverse=True)
    return candidates


# Disruption categories that raise the *cost of the goods themselves*
# (what a vendor actually charges), as opposed to freight/transit-only
# categories like port congestion or a canal slowdown, which only affect
# ShippingRoute's own effective_cost (see `_apply_disruptions` above) and
# are irrelevant to procurement since logistics hasn't even booked a route
# yet at PO-draft time.
PROCUREMENT_COST_CATEGORIES = {
    DisruptionCategory.tariff,
    DisruptionCategory.trade_war,
    DisruptionCategory.factory_strike,
    DisruptionCategory.trucker_strike,
    DisruptionCategory.currency_fluctuation,
    DisruptionCategory.customs_fee,
    DisruptionCategory.container_shortage,
}


def vendor_cost_disruption_impact(db: Session, vendor: Vendor) -> dict:
    """Active disruptions affecting what this vendor actually charges, found
    by following the same ShippingRoute->RouteDisruption links the logistics
    agent already uses — just filtered to routes originating where this
    vendor does, and to disruption categories that plausibly raise the cost
    of the goods themselves (tariffs, a trade war, a factory/trucker strike,
    currency swings, customs fees, a container shortage) rather than
    freight-only categories like port congestion. A domestic vendor
    (origin_region/origin_country unset) is matched against domestic
    ("United States") routes instead.

    Returns {"multiplier": float, "disruptions": [DisruptionEvent, ...]} —
    multiplier is 1.0 (no active cost-relevant disruption found) or higher;
    impacts stack additively across concurrent events, same as route cost.
    """
    origin_country = vendor.origin_country or "United States"
    disruptions = (
        db.query(DisruptionEvent)
        .join(RouteDisruption, RouteDisruption.disruption_id == DisruptionEvent.id)
        .join(ShippingRoute, ShippingRoute.id == RouteDisruption.route_id)
        .filter(
            ShippingRoute.origin_country == origin_country,
            DisruptionEvent.status != DisruptionStatus.resolved,
            DisruptionEvent.category.in_(PROCUREMENT_COST_CATEGORIES),
        )
        .distinct()
        .order_by(DisruptionEvent.severity.desc())
        .all()
    )
    cost_pct = sum(d.cost_impact_pct or 0.0 for d in disruptions)
    return {"multiplier": round(1 + cost_pct, 4), "disruptions": disruptions}


# ---------------------------------------------------------------------------
# Procurement
# ---------------------------------------------------------------------------

def create_draft_purchase_order(db: Session, run_id: int, vendor_id: int, lines: list[dict], expected_date: date) -> PurchaseOrder:
    total = sum(l["qty"] * l["unit_cost"] for l in lines)
    po = PurchaseOrder(
        vendor_id=vendor_id,
        status=POStatus.pending_approval,
        total_amount=total,
        order_date=current_sim_date(db),
        expected_date=expected_date,
        created_by="procurement_agent",
        agent_run_id=run_id,
    )
    db.add(po)
    db.flush()
    for l in lines:
        db.add(
            PurchaseOrderLine(
                purchase_order_id=po.id,
                product_id=l["product_id"],
                qty=l["qty"],
                unit_cost=l["unit_cost"],
            )
        )
    db.commit()
    db.refresh(po)
    return po


def auto_approve_po(db: Session, po_id: int):
    po = db.query(PurchaseOrder).get(po_id)
    po.status = POStatus.approved
    db.commit()


def set_po_status(db: Session, po_id: int, status: POStatus):
    po = db.query(PurchaseOrder).get(po_id)
    po.status = status
    db.commit()


def create_approval_request(db: Session, run_id: int, agent_name: str, action_type: str, description: str, payload: dict) -> ApprovalRequest:
    req = ApprovalRequest(
        run_id=run_id,
        agent_name=agent_name,
        action_type=action_type,
        description=description,
        payload=payload,
    )
    db.add(req)
    db.commit()
    db.refresh(req)
    return req


def resolve_approval(db: Session, approval_id: int, approved: bool, decided_by: str) -> ApprovalRequest:
    """Record the human decision on an approval row. This does NOT touch any
    purchase order — the PO for a pending approval doesn't exist yet (it is
    only created once the pipeline resumes and commits), so the node itself
    is responsible for setting the PO's status once it's created, and for
    attaching the PO id back onto this approval record via
    `attach_po_to_approval`.
    """
    req = db.query(ApprovalRequest).get(approval_id)
    req.status = ApprovalStatus.approved if approved else ApprovalStatus.rejected
    req.decided_by = decided_by
    req.decided_at = datetime.utcnow()
    db.commit()
    return req


def attach_po_to_approval(db: Session, approval_id: int, po_id: int):
    req = db.query(ApprovalRequest).get(approval_id)
    if not req:
        return
    payload = dict(req.payload or {})
    payload["purchase_order_id"] = po_id
    req.payload = payload
    db.commit()


# ---------------------------------------------------------------------------
# Shipping route scoring + shipment creation
# ---------------------------------------------------------------------------

def active_disruptions_for_route(db: Session, route_id: int) -> list[DisruptionEvent]:
    """Every disruption currently linked to this route that hasn't been
    marked resolved (active or monitoring both still carry an impact —
    "monitoring" just means it's easing).
    """
    return (
        db.query(DisruptionEvent)
        .join(RouteDisruption, RouteDisruption.disruption_id == DisruptionEvent.id)
        .filter(
            RouteDisruption.route_id == route_id,
            DisruptionEvent.status != DisruptionStatus.resolved,
        )
        .order_by(DisruptionEvent.severity.desc())
        .all()
    )


def _apply_disruptions(route: ShippingRoute, disruptions: list[DisruptionEvent]) -> dict:
    """Combine a route's baseline cost/transit/reliability with every active
    disruption affecting it. Cost and delay impacts stack additively across
    events (several concurrent problems really do compound); reliability is
    floored at 0 rather than going negative.
    """
    cost_pct = sum(d.cost_impact_pct or 0.0 for d in disruptions)
    delay_days = sum(d.delay_impact_days or 0.0 for d in disruptions)
    reliability_hit = sum(d.reliability_impact or 0.0 for d in disruptions)
    return {
        "effective_cost": round(route.cost * (1 + cost_pct), 2),
        "effective_transit_days": round(route.avg_transit_days + delay_days, 1),
        "effective_reliability_score": round(max(0.0, (route.reliability_score or 0.0) - reliability_hit), 4),
    }


def route_candidates_for_destination(
    db: Session, destination: str, origin_region: str | None = None
) -> list[dict]:
    """Every candidate shipping lane into `destination`, each with a
    deterministic composite score weighing cost, transit speed, and
    reliability — computed on the *effective* numbers after factoring in
    every active disruption on that lane (tariffs, strikes, canal issues,
    weather, etc.), not the undisturbed baseline. Sorted best-first;
    `candidates[0]` is the safe deterministic fallback.

    `origin_region` scopes candidates to lanes actually usable for a given
    PO — e.g. a vendor based in Asia ships on an Asia-origin lane, not a US
    domestic truck route (and vice versa for a domestic vendor). Omit it
    (as the read-only `/routes/scored` endpoint does, for browsing) to see
    every candidate regardless of origin.
    """
    q = db.query(ShippingRoute).filter(ShippingRoute.destination == destination)
    if origin_region:
        q = q.filter(ShippingRoute.origin_region == origin_region)
    rows = q.all()
    if not rows:
        return []

    per_route_disruptions = {r.id: active_disruptions_for_route(db, r.id) for r in rows}
    effective = {r.id: _apply_disruptions(r, per_route_disruptions[r.id]) for r in rows}

    costs = [effective[r.id]["effective_cost"] for r in rows]
    transits = [effective[r.id]["effective_transit_days"] for r in rows]
    cost_lo, cost_hi = min(costs), max(costs)
    transit_lo, transit_hi = min(transits), max(transits)

    # Baseline (undisrupted) scoring, on the exact same candidate set and
    # normalization, so "what would the agent have picked with nothing
    # going wrong" is directly comparable to the disruption-aware pick
    # below — that's what identifies a reroute and lets the logistics
    # agent explain *why* it chose an alternate over the scheduled lane.
    base_costs = [r.cost for r in rows]
    base_transits = [r.avg_transit_days for r in rows]
    base_cost_lo, base_cost_hi = min(base_costs), max(base_costs)
    base_transit_lo, base_transit_hi = min(base_transits), max(base_transits)

    candidates = []
    for r in rows:
        eff = effective[r.id]
        cost_score = _normalize(eff["effective_cost"], cost_lo, cost_hi, higher_is_better=False)
        transit_score = _normalize(eff["effective_transit_days"], transit_lo, transit_hi, higher_is_better=False)
        reliability_score = eff["effective_reliability_score"]
        composite = round(0.35 * cost_score + 0.35 * transit_score + 0.3 * reliability_score, 4)

        base_cost_score = _normalize(r.cost, base_cost_lo, base_cost_hi, higher_is_better=False)
        base_transit_score = _normalize(r.avg_transit_days, base_transit_lo, base_transit_hi, higher_is_better=False)
        baseline_composite = round(
            0.35 * base_cost_score + 0.35 * base_transit_score + 0.3 * (r.reliability_score or 0.0), 4
        )

        candidates.append(
            {
                "route_id": r.id,
                "origin": r.origin,
                "origin_country": r.origin_country,
                "origin_region": r.origin_region,
                "destination": r.destination,
                "carrier": r.carrier,
                "mode": r.mode,
                "distance_km": r.distance_km,
                "cost": r.cost,
                "avg_transit_days": r.avg_transit_days,
                "reliability_score": r.reliability_score or 0.0,
                "ocean_distance_nm": r.ocean_distance_nm,
                "ocean_cost": r.ocean_cost,
                "effective_cost": eff["effective_cost"],
                "effective_transit_days": eff["effective_transit_days"],
                "effective_reliability_score": reliability_score,
                "active_disruptions": per_route_disruptions[r.id],
                "composite_score": composite,
                "baseline_composite_score": baseline_composite,
            }
        )
    candidates.sort(key=lambda c: c["composite_score"], reverse=True)
    return candidates


def list_disruptions(db: Session, active_only: bool = False, category: str | None = None) -> list[DisruptionEvent]:
    q = db.query(DisruptionEvent)
    if active_only:
        q = q.filter(DisruptionEvent.status != DisruptionStatus.resolved)
    if category:
        q = q.filter(DisruptionEvent.category == category)
    return q.order_by(DisruptionEvent.severity.desc(), DisruptionEvent.started_at.desc()).all()


def create_disruption(db: Session, body: dict, route_ids: list[int]) -> DisruptionEvent:
    event = DisruptionEvent(**body)
    db.add(event)
    db.flush()
    for route_id in route_ids:
        db.add(RouteDisruption(route_id=route_id, disruption_id=event.id))
    db.commit()
    db.refresh(event)
    return event


def set_disruption_status(db: Session, disruption_id: int, status: DisruptionStatus) -> DisruptionEvent | None:
    event = db.query(DisruptionEvent).get(disruption_id)
    if not event:
        return None
    event.status = status
    if status == DisruptionStatus.resolved and not event.resolved_at:
        event.resolved_at = datetime.utcnow()
    db.commit()
    db.refresh(event)
    return event


def create_shipment_for_po(
    db: Session,
    purchase_order_id: int,
    route: dict,
    ship_date: date | None = None,
    scheduled_route: dict | None = None,
    reroute_reason: str | None = None,
) -> Shipment:
    """Create a shipment for a PO that's ready to go out, on the chosen
    route, and mark the PO as sent. Cost and ETA are taken from the route's
    *effective* figures (falling back to its baseline when not present, for
    callers that pass a plain `ShippingRoute` row rather than a scored
    candidate dict) so a shipment reflects whatever tariffs, strikes, canal
    restrictions, etc. were affecting the lane at booking time.

    `scheduled_route` is the candidate that would have been chosen with
    zero active disruptions (see `route_candidates_for_destination`'s
    `baseline_composite_score`); when it differs from `route`, this was a
    disruption-driven reroute, and `scheduled_route_id`/`reroute_reason`
    record that for the Shipments page to show both lanes and explain why.
    """
    ship_date = ship_date or current_sim_date(db)
    transit_days = route.get("effective_transit_days", route["avg_transit_days"])
    cost = route.get("effective_cost", route["cost"])
    eta = ship_date + timedelta(days=round(transit_days))
    shipment = Shipment(
        purchase_order_id=purchase_order_id,
        shipping_route_id=route["route_id"],
        scheduled_route_id=(scheduled_route or route)["route_id"],
        reroute_reason=reroute_reason,
        carrier=route["carrier"],
        origin=route["origin"],
        destination=route["destination"],
        distance_km=route["distance_km"],
        cost=cost,
        status=ShipmentStatus.pending,
        ship_date=ship_date,
        eta=eta,
    )
    db.add(shipment)
    set_po_status(db, purchase_order_id, POStatus.sent)
    db.commit()
    db.refresh(shipment)
    return shipment


def find_delayed_shipments(db: Session) -> list[dict]:
    today = date.today()
    shipments = (
        db.query(Shipment)
        .filter(Shipment.status.in_([ShipmentStatus.in_transit, ShipmentStatus.pending]))
        .all()
    )
    issues = []
    for s in shipments:
        if s.eta and s.eta < today:
            days_late = (today - s.eta).days
            s.status = ShipmentStatus.delayed
            issues.append(
                {
                    "shipment_id": s.id,
                    "tracking_number": s.tracking_number,
                    "status": s.status.value,
                    "eta": s.eta.isoformat() if s.eta else None,
                    "days_late": days_late,
                }
            )
    db.commit()
    return issues
