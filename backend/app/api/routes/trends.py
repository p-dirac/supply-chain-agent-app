"""Aggregated time-series data for the Trends page: line plots of inbound vs.
outbound order volume per warehouse, actual-vs-forecast sales volume, and bar
charts of top-selling SKUs and transportation cost by carrier.

Domain-model note: a product can be stocked at more than one warehouse (one
InventoryItem row per product/warehouse pair), so "which warehouse does this
activity belong to" is answered per-record, not per-product:

- "Inbound order volume" = quantity ordered FROM vendors INTO a warehouse:
  PurchaseOrderLine.qty for a PO's (single) Shipment, attributed to the
  warehouse that shipment actually went to (Shipment.destination), bucketed
  by the month it shipped (falling back to the PO's order_date for a
  shipment with no ship_date set yet). A PO that hasn't been booked onto a
  shipment yet has no destination recorded anywhere, so it isn't counted —
  "inbound volume" here means freight actually moving toward a warehouse.
- "Outbound order volume" = quantity sold OUT of a warehouse to customers:
  DemandRecord.qty_sold (the same actual-sales history the forecasting
  agent trains on), bucketed by month, using DemandRecord.warehouse_id
  directly (set at the point of sale, so this is exact even for a product
  stocked at multiple warehouses).

Business dates vs. audit timestamps: every date bucketed here (ship_date,
order_date, forecast_date, record_date) is a *business* date that tracks the
app's simulated calendar (the time evolver's Year/Month, advanced via "Next
Month"), not necessarily today's real date. PurchaseOrder.created_at is
deliberately NOT used for bucketing — it's a real wall-clock audit timestamp
(when the row was actually written), which is what a production app's audit
trail should record, and it stays constant regardless of which simulated
month an order conceptually belongs to. PurchaseOrder.order_date is the
business-date counterpart that moves with the simulation.
"""
from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.agents import db_tools
from app.models import (
    Warehouse, Product, PurchaseOrder, PurchaseOrderLine,
    DemandRecord, DemandForecast, Shipment,
)
from app.schemas.schemas import (
    WarehouseOrderVolumeOut, SalesForecastPointOut, SalesForecastOut,
    TopSkuOut, CarrierCostOut,
)

router = APIRouter(prefix="/api/trends", tags=["trends"])


def _month_buckets(months: int, db: Session) -> list[tuple[int, int]]:
    """Last `months` (year, month) pairs ending with the current *simulated*
    month, oldest first. Anchored to the sim clock (not real today) so the
    window lines up with the business dates everything below is bucketed by
    — otherwise orders dated in a simulated month far from real "today"
    would fall outside the window and simply vanish from the chart.
    """
    today = db_tools.current_sim_date(db)
    buckets = []
    y, m = today.year, today.month
    for _ in range(months):
        buckets.append((y, m))
        m -= 1
        if m == 0:
            m = 12
            y -= 1
    return list(reversed(buckets))


def _month_label(y: int, m: int) -> str:
    return date(y, m, 1).strftime("%b %Y")


def _window_start(months: int, db: Session) -> date:
    buckets = _month_buckets(months, db)
    y, m = buckets[0]
    return date(y, m, 1)


@router.get("/order-volume", response_model=list[WarehouseOrderVolumeOut])
def order_volume(months: int = Query(12, ge=1, le=60), db: Session = Depends(get_db)):
    """Inbound (ordered from vendors) vs. outbound (sold to customers) unit
    volume per warehouse, bucketed by month, for the last `months` months.
    """
    buckets = _month_buckets(months, db)
    labels = [_month_label(y, m) for y, m in buckets]
    index_of = {(y, m): i for i, (y, m) in enumerate(buckets)}
    start = _window_start(months, db)

    warehouses = db.query(Warehouse).order_by(Warehouse.id).all()
    wh_id_by_name = {w.name: w.id for w in warehouses}
    inbound = {w.id: [0] * len(buckets) for w in warehouses}
    outbound = {w.id: [0] * len(buckets) for w in warehouses}

    # Inbound: each PO's (single) shipment carries the real destination
    # warehouse, which correctly handles a product stocked at more than one
    # location — unlike guessing from the product alone.
    shipment_rows = (
        db.query(Shipment.destination, Shipment.ship_date, PurchaseOrder.order_date, PurchaseOrderLine.qty)
        .join(PurchaseOrder, PurchaseOrder.id == Shipment.purchase_order_id)
        .join(PurchaseOrderLine, PurchaseOrderLine.purchase_order_id == PurchaseOrder.id)
        .all()
    )
    for destination, ship_date, po_order_date, qty in shipment_rows:
        effective_date = ship_date or po_order_date
        if effective_date is None or effective_date < start:
            continue
        wh_id = wh_id_by_name.get(destination)
        key = (effective_date.year, effective_date.month)
        if wh_id in inbound and key in index_of:
            inbound[wh_id][index_of[key]] += qty or 0

    # Outbound: DemandRecord.warehouse_id is set at the point of sale, so no
    # guessing needed even for a multi-warehouse product.
    demand_rows = (
        db.query(DemandRecord.warehouse_id, DemandRecord.qty_sold, DemandRecord.record_date)
        .filter(DemandRecord.record_date >= start)
        .all()
    )
    for warehouse_id, qty_sold, record_date in demand_rows:
        key = (record_date.year, record_date.month)
        if warehouse_id in outbound and key in index_of:
            outbound[warehouse_id][index_of[key]] += qty_sold or 0

    return [
        WarehouseOrderVolumeOut(
            warehouse_id=w.id,
            warehouse_name=w.name,
            months=labels,
            inbound_volume=inbound[w.id],
            outbound_volume=outbound[w.id],
        )
        for w in warehouses
    ]


@router.get("/sales-forecast", response_model=SalesForecastOut)
def sales_forecast(months: int = Query(12, ge=1, le=60), db: Session = Depends(get_db)):
    """Actual sales volume vs. forecast volume, combined across all
    warehouses/products, bucketed by month, for the last `months` months.
    """
    buckets = _month_buckets(months, db)
    labels = [_month_label(y, m) for y, m in buckets]
    index_of = {(y, m): i for i, (y, m) in enumerate(buckets)}
    start = _window_start(months, db)

    actual = [0] * len(buckets)
    for qty_sold, record_date in (
        db.query(DemandRecord.qty_sold, DemandRecord.record_date)
        .filter(DemandRecord.record_date >= start)
        .all()
    ):
        key = (record_date.year, record_date.month)
        if key in index_of:
            actual[index_of[key]] += qty_sold or 0

    forecast = [0.0] * len(buckets)
    for predicted_qty, forecast_date in (
        db.query(DemandForecast.predicted_qty, DemandForecast.forecast_date)
        .filter(DemandForecast.forecast_date >= start)
        .all()
    ):
        key = (forecast_date.year, forecast_date.month)
        if key in index_of:
            forecast[index_of[key]] += predicted_qty or 0.0

    return SalesForecastOut(
        months=labels,
        points=[
            SalesForecastPointOut(month=labels[i], actual_volume=actual[i], forecast_volume=round(forecast[i], 1))
            for i in range(len(buckets))
        ],
    )


@router.get("/top-skus", response_model=list[TopSkuOut])
def top_skus(months: int = Query(12, ge=1, le=60), limit: int = Query(5, ge=1, le=50), db: Session = Depends(get_db)):
    """Top-selling SKUs by total units sold, over the last `months` months."""
    start = _window_start(months, db)
    totals: dict[int, int] = {}
    for product_id, qty_sold in (
        db.query(DemandRecord.product_id, DemandRecord.qty_sold)
        .filter(DemandRecord.record_date >= start)
        .all()
    ):
        totals[product_id] = totals.get(product_id, 0) + (qty_sold or 0)

    products_by_id = {p.id: p for p in db.query(Product).filter(Product.id.in_(totals.keys())).all()} if totals else {}
    ranked = sorted(totals.items(), key=lambda kv: kv[1], reverse=True)[:limit]
    return [
        TopSkuOut(
            product_id=pid,
            sku=products_by_id[pid].sku if pid in products_by_id else "?",
            product_name=products_by_id[pid].name if pid in products_by_id else f"Product {pid}",
            volume=qty,
        )
        for pid, qty in ranked
    ]


@router.get("/transportation-cost", response_model=list[CarrierCostOut])
def transportation_cost(months: int = Query(12, ge=1, le=60), db: Session = Depends(get_db)):
    """Total shipping cost by carrier, over the last `months` months, based
    on each shipment's ship date (falling back to its purchase order's
    business order_date for shipments not yet dispatched).
    """
    start = _window_start(months, db)
    totals: dict[str, float] = {}
    rows = (
        db.query(Shipment.carrier, Shipment.cost, Shipment.ship_date, PurchaseOrder.order_date)
        .outerjoin(PurchaseOrder, PurchaseOrder.id == Shipment.purchase_order_id)
        .all()
    )
    for carrier, cost, ship_date, po_order_date in rows:
        effective_date = ship_date or po_order_date
        if effective_date is None or effective_date < start:
            continue
        name = carrier or "Unknown"
        totals[name] = totals.get(name, 0.0) + (cost or 0.0)

    ranked = sorted(totals.items(), key=lambda kv: kv[1], reverse=True)
    return [CarrierCostOut(carrier=name, total_cost=round(cost, 2)) for name, cost in ranked]
