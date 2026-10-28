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
    Shipment,
    ShipmentStatus,
    POStatus,
    AgentMessage,
    ApprovalRequest,
    ApprovalStatus,
)

settings = get_settings()


def log_message(db: Session, run_id: str, agent_name: str, content: str, role: str = "agent", extra: dict | None = None):
    msg = AgentMessage(run_id=run_id, agent_name=agent_name, role=role, content=content, extra_data=extra)
    db.add(msg)
    db.commit()
    return msg


def find_low_stock_items(db: Session) -> list[dict]:
    items = db.query(InventoryItem).all()
    low = []
    for it in items:
        available = (it.qty_on_hand or 0) - (it.qty_reserved or 0)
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

def demand_stats_for_product(db: Session, product_id: str, days: int = 90) -> dict:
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
    product_id: str,
    run_id: str,
    predicted_qty: float,
    confidence: float,
    method: str,
    horizon_days: int = 30,
    rationale: str | None = None,
) -> DemandForecast:
    forecast = DemandForecast(
        product_id=product_id,
        forecast_date=date.today(),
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


def set_forecast_rationale(db: Session, forecast_id: str, rationale: str):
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


def vendor_candidates_for_product(db: Session, product_id: str) -> list[dict]:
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


# ---------------------------------------------------------------------------
# Procurement
# ---------------------------------------------------------------------------

def create_draft_purchase_order(db: Session, run_id: str, vendor_id: str, lines: list[dict], expected_date: date) -> PurchaseOrder:
    total = sum(l["qty"] * l["unit_cost"] for l in lines)
    po = PurchaseOrder(
        vendor_id=vendor_id,
        status=POStatus.pending_approval,
        total_amount=total,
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


def auto_approve_po(db: Session, po_id: str):
    po = db.query(PurchaseOrder).get(po_id)
    po.status = POStatus.approved
    db.commit()


def set_po_status(db: Session, po_id: str, status: POStatus):
    po = db.query(PurchaseOrder).get(po_id)
    po.status = status
    db.commit()


def create_approval_request(db: Session, run_id: str, agent_name: str, action_type: str, description: str, payload: dict) -> ApprovalRequest:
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


def resolve_approval(db: Session, approval_id: str, approved: bool, decided_by: str) -> ApprovalRequest:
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


def attach_po_to_approval(db: Session, approval_id: str, po_id: str):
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

def route_candidates_for_destination(db: Session, destination: str) -> list[dict]:
    """Every candidate shipping lane into `destination`, each with a
    deterministic composite score weighing cost, transit speed, and the
    lane's reliability. Sorted best-first; `candidates[0]` is the safe
    deterministic fallback.
    """
    rows = db.query(ShippingRoute).filter(ShippingRoute.destination == destination).all()
    if not rows:
        return []

    costs = [r.cost for r in rows]
    transits = [r.avg_transit_days for r in rows]
    cost_lo, cost_hi = min(costs), max(costs)
    transit_lo, transit_hi = min(transits), max(transits)

    candidates = []
    for r in rows:
        cost_score = _normalize(r.cost, cost_lo, cost_hi, higher_is_better=False)
        transit_score = _normalize(r.avg_transit_days, transit_lo, transit_hi, higher_is_better=False)
        reliability_score = r.reliability_score or 0.0
        composite = round(0.35 * cost_score + 0.35 * transit_score + 0.3 * reliability_score, 4)
        candidates.append(
            {
                "route_id": r.id,
                "origin": r.origin,
                "destination": r.destination,
                "carrier": r.carrier,
                "distance_km": r.distance_km,
                "cost": r.cost,
                "avg_transit_days": r.avg_transit_days,
                "reliability_score": reliability_score,
                "composite_score": composite,
            }
        )
    candidates.sort(key=lambda c: c["composite_score"], reverse=True)
    return candidates


def create_shipment_for_po(
    db: Session,
    purchase_order_id: str,
    route: dict,
    ship_date: date | None = None,
) -> Shipment:
    """Create a shipment for a PO that's ready to go out, on the chosen
    route, and mark the PO as sent.
    """
    ship_date = ship_date or date.today()
    eta = ship_date + timedelta(days=round(route["avg_transit_days"]))
    shipment = Shipment(
        purchase_order_id=purchase_order_id,
        shipping_route_id=route["route_id"],
        carrier=route["carrier"],
        origin=route["origin"],
        destination=route["destination"],
        distance_km=route["distance_km"],
        cost=route["cost"],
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
