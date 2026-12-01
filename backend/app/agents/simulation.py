"""The time-evolver: lets the app progress over a user-chosen span (1-5
years) one simulated month at a time, via the "Next Month" button on the
Agent Workflow page.

Each Next Month press (`run_next_month`), in order:

1. Advances the SimulationClock by one month (Dec -> Jan rolls the year).
2. Checks every shipment whose ETA has now passed and "delivers" it,
   restocking the destination inventory by a random 120-200% (configurable)
   of the item's reorder point — the shipment-arrival rule.
3. Simulates a month of sales: every inventory item's qty_on_hand drops by
   a random 10-60% (configurable) of its current quantity, logged as a
   DemandRecord so the forecasting agent's history keeps moving too.
4. Resolves any existing DisruptionEvent whose `resolved_at` target has now
   been reached (flips it to `status=resolved`, same transition
   `set_disruption_status` makes from the Routes page).
5. Generates one new simulated news-feed DisruptionEvent for the month
   (started_at = the new month, resolved_at = 1-30 weeks later,
   configurable) using this app's *real* disruption model — a category,
   severity, and cost/delay/reliability impact, not a toy one — grounded in
   one real shipping route so there's always something concrete to link.
6. Hands that story's description to the LLM
   (`app.agents.llm.extract_affected_routes`) to decide which route(s) it
   affects, and links them via RouteDisruption rows. Falls back to the
   grounding route alone if the model is unreachable.

From here on, the existing disruption machinery just works: `db_tools.
route_candidates_for_destination` already factors every non-resolved
RouteDisruption into a lane's effective cost/transit/reliability, the
logistics agent already reroutes around a disrupted scheduled lane, and the
Routes page already shows it — none of that needed to change.

The user still triggers the agent pipeline manually per low-stock item (or
as a full sweep); this module only advances time and the world state
around that.
"""
import random
from datetime import date, datetime, timedelta

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.time import utcnow
from app.agents import llm as agent_llm
from app.models import (
    SimulationClock,
    InventoryItem,
    Product,
    Warehouse,
    Shipment,
    ShipmentStatus,
    PurchaseOrder,
    PurchaseOrderLine,
    POStatus,
    DemandRecord,
    ShippingRoute,
    DisruptionEvent,
    DisruptionStatus,
    DisruptionCategory,
    RouteDisruption,
)
from app.agents import db_tools

settings = get_settings()


# ---------------------------------------------------------------------------
# Clock
# ---------------------------------------------------------------------------

def start_simulation(db: Session, time_span_years: int) -> SimulationClock:
    """(Re)start the time evolver: Year/Month resets to today's real
    calendar date, and the clock gets `time_span_years` (1-5, per the Time
    Span dropdown) of simulated months to run before `finished` is true.
    Calling this again at any point resets elapsed progress.
    """
    today = date.today()
    clock = db.get(SimulationClock, "singleton")
    if clock is None:
        clock = SimulationClock(id="singleton", year=today.year, month=today.month)
        db.add(clock)
    clock.year = today.year
    clock.month = today.month
    clock.time_span_months = max(1, time_span_years) * 12
    clock.elapsed_months = 0
    clock.started_at = utcnow()
    db.commit()
    db.refresh(clock)
    return clock


def get_or_create_clock(db: Session) -> SimulationClock:
    clock = db.get(SimulationClock, "singleton")
    if clock is None:
        clock = start_simulation(db, time_span_years=1)
    return clock


def clock_state(db: Session) -> dict:
    clock = get_or_create_clock(db)
    return {
        "year": clock.year,
        "month": clock.month,
        "elapsed_months": clock.elapsed_months,
        "time_span_months": clock.time_span_months,
        "finished": clock.elapsed_months >= clock.time_span_months,
    }


def _advance_clock(clock: SimulationClock) -> None:
    if clock.month == 12:
        clock.month = 1
        clock.year += 1
    else:
        clock.month += 1
    clock.elapsed_months += 1


# ---------------------------------------------------------------------------
# Monthly sales simulation
# ---------------------------------------------------------------------------

def simulate_monthly_sales(db: Session, sim_date: date) -> list[dict]:
    """Reduce every inventory item's qty_on_hand by a random percentage
    (SIM_SALES_REDUCTION_MIN_PCT-SIM_SALES_REDUCTION_MAX_PCT) of its current
    quantity, and log the reduction as a DemandRecord so the forecasting
    agent's demand history keeps extending as sim time moves forward.
    """
    lo, hi = settings.sim_sales_reduction_min_pct / 100, settings.sim_sales_reduction_max_pct / 100
    items = db.query(InventoryItem).all()
    products_by_id = {p.id: p for p in db.query(Product).all()}

    results = []
    for item in items:
        qty_before = item.qty_on_hand or 0
        if qty_before <= 0:
            continue
        pct = random.uniform(lo, hi)
        reduced_qty = round(qty_before * pct)
        if reduced_qty <= 0:
            continue
        item.qty_on_hand = max(0, qty_before - reduced_qty)
        db.add(DemandRecord(
            product_id=item.product_id, warehouse_id=item.warehouse_id,
            record_date=sim_date, qty_sold=reduced_qty,
        ))

        product = products_by_id.get(item.product_id)
        results.append(
            {
                "inventory_item_id": item.id,
                "product_id": item.product_id,
                "sku": product.sku if product else item.product_id,
                "warehouse_id": item.warehouse_id,
                "qty_before": qty_before,
                "qty_after": item.qty_on_hand,
                "reduced_qty": reduced_qty,
                "reduced_pct": round(pct * 100, 1),
            }
        )
    db.commit()
    return results


# ---------------------------------------------------------------------------
# Shipment arrival / restock
# ---------------------------------------------------------------------------

def process_shipment_arrivals(db: Session, sim_date: date) -> list[dict]:
    """"Deliver" every open shipment whose ETA is on or before `sim_date`,
    and restock the destination inventory for each of its PO lines by a
    random SIM_RESTOCK_MIN_PCT-SIM_RESTOCK_MAX_PCT of the item's reorder
    point, on top of what's already on hand — comfortably clearing the
    low-stock threshold, per the brief.
    """
    lo, hi = settings.sim_restock_min_pct / 100, settings.sim_restock_max_pct / 100
    warehouses_by_name = {w.name: w for w in db.query(Warehouse).all()}

    due = (
        db.query(Shipment)
        .filter(
            Shipment.status.in_([ShipmentStatus.pending, ShipmentStatus.in_transit, ShipmentStatus.delayed]),
            Shipment.eta.isnot(None),
            Shipment.eta <= sim_date,
        )
        .all()
    )

    results = []
    for shipment in due:
        shipment.status = ShipmentStatus.delivered
        shipment.delivered_date = sim_date

        po = db.get(PurchaseOrder, shipment.purchase_order_id) if shipment.purchase_order_id else None
        warehouse = warehouses_by_name.get(shipment.destination)
        restocked = []

        if po:
            po.status = POStatus.received
            lines = db.query(PurchaseOrderLine).filter(PurchaseOrderLine.purchase_order_id == po.id).all()
            for line in lines:
                if not warehouse:
                    continue
                item = (
                    db.query(InventoryItem)
                    .filter(InventoryItem.product_id == line.product_id, InventoryItem.warehouse_id == warehouse.id)
                    .first()
                )
                if not item:
                    item = InventoryItem(
                        product_id=line.product_id, warehouse_id=warehouse.id,
                        qty_on_hand=0, qty_reserved=0, reorder_point=20, reorder_qty=100,
                    )
                    db.add(item)
                    db.flush()

                qty_before = item.qty_on_hand or 0
                restock_amount = round(item.reorder_point * random.uniform(lo, hi))
                item.qty_on_hand = qty_before + restock_amount

                product = db.get(Product, line.product_id)
                restocked.append(
                    {
                        "inventory_item_id": item.id,
                        "product_id": line.product_id,
                        "sku": product.sku if product else line.product_id,
                        "warehouse_id": warehouse.id,
                        "qty_before": qty_before,
                        "qty_after": item.qty_on_hand,
                        "restocked_qty": restock_amount,
                    }
                )

        results.append(
            {
                "shipment_id": shipment.id,
                "purchase_order_id": shipment.purchase_order_id,
                "destination": shipment.destination,
                "restocked_items": restocked,
            }
        )
    db.commit()
    return results


# ---------------------------------------------------------------------------
# Simulated news feed -> real DisruptionEvent + LLM-linked RouteDisruption
# ---------------------------------------------------------------------------

# One template per category actually suited to a recurring monthly "news
# event" (the standing-condition categories like tariff/trade_war/
# customs_fee/currency_fluctuation are left to be authored by hand via
# POST /api/disruptions, same as the seeded ones). (title_tpl, body_tpl,
# severity_range, cost_impact_pct_range, delay_impact_days_range,
# reliability_impact_range) — ranges match the realism of the hand-authored
# seed data in app/db/seed.py.
_CATEGORY_PROFILES: dict[DisruptionCategory, dict] = {
    DisruptionCategory.port_strike: dict(
        title="{origin_label} Dockworkers Strike",
        body=(
            "Dockworkers at {origin_label} have walked off the job in a wage dispute, halting vessel "
            "loading and unloading for carriers including {carrier}."
        ),
        severity=(0.5, 0.75), cost=(0.02, 0.06), delay=(3, 8), reliability=(0.05, 0.12),
    ),
    DisruptionCategory.factory_strike: dict(
        title="Factory Strike Near {origin_label}",
        body=(
            "A walkout at contract manufacturers near {origin_label} is delaying outbound "
            "consolidation and factory pickup for shipments including {carrier}'s."
        ),
        severity=(0.4, 0.6), cost=(0.0, 0.03), delay=(3, 7), reliability=(0.03, 0.08),
    ),
    DisruptionCategory.trucker_strike: dict(
        title="Trucker Strike Slows {origin_label} Corridor",
        body=(
            "Independent truckers near {origin_label} are blockading highways in a fuel-cost "
            "protest, slowing inland drayage ahead of {carrier} pickups."
        ),
        severity=(0.3, 0.5), cost=(0.02, 0.05), delay=(1, 4), reliability=(0.02, 0.06),
    ),
    DisruptionCategory.container_shortage: dict(
        title="Container Shortage at {origin_label}",
        body=(
            "Empty container repositioning hasn't kept pace with export demand at {origin_label}, "
            "pushing {carrier} to ration space on upcoming sailings."
        ),
        severity=(0.3, 0.6), cost=(0.05, 0.12), delay=(1, 4), reliability=(0.02, 0.06),
    ),
    DisruptionCategory.port_congestion: dict(
        title="Port Congestion at {origin_label}",
        body=(
            "Vessel queuing and yard congestion at {origin_label} are adding unloading delays for "
            "carriers including {carrier}."
        ),
        severity=(0.3, 0.6), cost=(0.0, 0.03), delay=(2, 6), reliability=(0.03, 0.08),
    ),
    DisruptionCategory.severe_weather: dict(
        title="Severe Weather Disrupts {origin_label}",
        body=(
            "A major storm system near {origin_label} has closed terminal gates and highways, "
            "forcing {carrier} to hold or reroute shipments until conditions clear."
        ),
        severity=(0.3, 0.6), cost=(0.0, 0.03), delay=(1, 5), reliability=(0.03, 0.10),
    ),
    DisruptionCategory.suez_canal: dict(
        title="Suez Canal Transit Delays",
        body=(
            "Reduced convoy frequency through the Suez Canal is adding transit time and war-risk "
            "surcharges to lanes including {carrier}'s out of {origin_label}."
        ),
        severity=(0.5, 0.8), cost=(0.05, 0.15), delay=(3, 8), reliability=(0.03, 0.10),
    ),
    DisruptionCategory.panama_canal: dict(
        title="Panama Canal Draft Restrictions Tighten",
        body=(
            "Below-average reservoir levels are capping daily transit slots at the Panama Canal, "
            "with surcharge auctions for priority booking affecting {carrier}."
        ),
        severity=(0.4, 0.7), cost=(0.05, 0.12), delay=(2, 6), reliability=(0.04, 0.10),
    ),
    DisruptionCategory.oil_price_spike: dict(
        title="Bunker Fuel Surcharge Increase",
        body=(
            "A run-up in crude oil prices has pushed {carrier} to raise bunker fuel surcharges on "
            "lanes out of {origin_label}."
        ),
        severity=(0.3, 0.6), cost=(0.03, 0.10), delay=(0, 0), reliability=(0.0, 0.0),
    ),
    DisruptionCategory.war_conflict: dict(
        title="Regional Conflict Disrupts Shipping Near {origin_label}",
        body=(
            "Escalating regional conflict near {origin_label} has pushed carriers including "
            "{carrier} to accept war-risk premiums or detour entirely."
        ),
        severity=(0.7, 0.95), cost=(0.10, 0.20), delay=(5, 12), reliability=(0.08, 0.15),
    ),
}


def _origin_label(route: ShippingRoute) -> str:
    return f"{route.origin}, {route.origin_country}" if route.origin_country else route.origin


def generate_disruption_event(db: Session, sim_date: date) -> tuple[DisruptionEvent, ShippingRoute | None]:
    """Create one DisruptionEvent for the month: started_at = sim_date (the
    new month), resolved_at = sim_date + a random 1-30 weeks
    (SIM_DISRUPTION_MIN_WEEKS-SIM_DISRUPTION_MAX_WEEKS) — set as the target
    resolution date right away, same as a hand-authored one; `resolve_due_disruptions`
    flips `status` to resolved once sim time reaches it.
    """
    routes = db.query(ShippingRoute).all()
    grounding_route = random.choice(routes) if routes else None

    category = random.choice(list(_CATEGORY_PROFILES.keys()))
    profile = _CATEGORY_PROFILES[category]

    origin_label = _origin_label(grounding_route) if grounding_route else "an upstream hub"
    carrier = grounding_route.carrier if grounding_route else "a regional carrier"
    fmt = {"origin_label": origin_label, "carrier": carrier}
    title = profile["title"].format(**fmt)
    body = profile["body"].format(**fmt)

    weeks = random.randint(settings.sim_disruption_min_weeks, settings.sim_disruption_max_weeks)
    started_at = datetime.combine(sim_date, datetime.min.time())
    resolved_at = started_at + timedelta(weeks=weeks)

    event = DisruptionEvent(
        category=category,
        title=title,
        description=body,
        region=origin_label,
        status=DisruptionStatus.active,
        severity=round(random.uniform(*profile["severity"]), 2),
        cost_impact_pct=round(random.uniform(*profile["cost"]), 3),
        delay_impact_days=round(random.uniform(*profile["delay"]), 1),
        reliability_impact=round(random.uniform(*profile["reliability"]), 3),
        source_note="Simulated news feed (time evolver)",
        started_at=started_at,
        resolved_at=resolved_at,
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    return event, grounding_route


def link_affected_routes(db: Session, event: DisruptionEvent, grounding_route: ShippingRoute | None) -> DisruptionEvent:
    """Ask the LLM to read `event.description` and decide which shipping
    route(s) it affects (`app.agents.llm.extract_affected_routes`), and
    write a RouteDisruption link for each. Falls back to the one real route
    the story was grounded in if the model is unreachable or returns
    nothing usable, so a disruption story never ends up with zero effect on
    routing.
    """
    all_routes = db.query(ShippingRoute).all()
    candidates = [
        {"id": r.id, "origin": r.origin, "origin_country": r.origin_country, "destination": r.destination, "carrier": r.carrier}
        for r in all_routes
    ]

    extracted = agent_llm.extract_affected_routes(news_text=event.description or event.title, candidate_routes=candidates)
    if not extracted and grounding_route:
        extracted = [{"route_id": grounding_route.id, "reason": "Directly named in the simulated news story."}]

    for entry in extracted:
        db.add(RouteDisruption(route_id=entry["route_id"], disruption_id=event.id))
    db.commit()
    db.refresh(event)
    return event


def resolve_due_disruptions(db: Session, sim_date: date) -> list[DisruptionEvent]:
    """Flip every non-resolved DisruptionEvent whose `resolved_at` target
    has been reached by `sim_date` to `status=resolved` — the same
    transition the Routes page's manual "resolve" action makes, just
    triggered by sim time instead of a human. Once resolved, `db_tools.
    active_disruptions_for_route` stops counting it, which is what clears
    its lane back to baseline.
    """
    as_of = datetime.combine(sim_date, datetime.min.time())
    due = (
        db.query(DisruptionEvent)
        .filter(DisruptionEvent.status != DisruptionStatus.resolved, DisruptionEvent.resolved_at <= as_of)
        .all()
    )
    for event in due:
        db_tools.set_disruption_status(db, event.id, DisruptionStatus.resolved)
    return due


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

def run_next_month(db: Session) -> dict:
    clock = get_or_create_clock(db)
    _advance_clock(clock)
    db.commit()
    db.refresh(clock)

    sim_date = date(clock.year, clock.month, 1)

    shipments_arrived = process_shipment_arrivals(db, sim_date)
    sales_reductions = simulate_monthly_sales(db, sim_date)
    resolved_disruptions = resolve_due_disruptions(db, sim_date)
    event, grounding_route = generate_disruption_event(db, sim_date)
    event = link_affected_routes(db, event, grounding_route)

    return {
        "year": clock.year,
        "month": clock.month,
        "elapsed_months": clock.elapsed_months,
        "time_span_months": clock.time_span_months,
        "finished": clock.elapsed_months >= clock.time_span_months,
        "shipments_arrived": shipments_arrived,
        "sales_reductions": sales_reductions,
        "new_disruption": event,
        "resolved_disruptions": resolved_disruptions,
    }
