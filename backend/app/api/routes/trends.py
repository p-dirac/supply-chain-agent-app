"""Aggregated time-series data for the Trends page: line plots of inbound vs.
outbound order volume per warehouse, actual-vs-forecast sales volume, and bar
charts of top-selling SKUs and transportation cost by carrier.

Domain-model note: every product is stocked at exactly one warehouse in this
app's current data model (one InventoryItem per product), so "which
warehouse does this product's activity belong to" is answered by a simple
product_id -> warehouse_id lookup via InventoryItem, used throughout this
file. If a product ever gets stocked at more than one warehouse, that
mapping would need to change (today it arbitrarily picks one).

- "Inbound order volume" = quantity ordered FROM vendors INTO a warehouse:
  PurchaseOrderLine.qty, bucketed by the month the purchase order was
  created, attributed to the warehouse that stocks the ordered product.
- "Outbound order volume" = quantity sold OUT of a warehouse to customers:
  DemandRecord.qty_sold (the same actual-sales history the forecasting
  agent trains on), bucketed by month, attributed the same way.
"""
from datetime import date

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.models import (
    Warehouse, Product, InventoryItem, PurchaseOrder, PurchaseOrderLine,
    DemandRecord, DemandForecast, Shipment,
)
from app.schemas.schemas import (
    WarehouseOrderVolumeOut, SalesForecastPointOut, SalesForecastOut,
    TopSkuOut, CarrierCostOut,
)

router = APIRouter(prefix="/api/trends", tags=["trends"])


def _month_buckets(months: int) -> list[tuple[int, int]]:
    """Last `months` (year, month) pairs ending with the current month, oldest first."""
    today = date.today()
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


def _window_start(months: int) -> date:
    buckets = _month_buckets(months)
    y, m = buckets[0]
    return date(y, m, 1)


def _product_warehouse_map(db: Session) -> dict[int, int]:
    """product_id -> warehouse_id, via each product's (first) inventory item."""
    mapping: dict[int, int] = {}
    for item in db.query(InventoryItem.product_id, InventoryItem.warehouse_id).all():
        mapping.setdefault(item.product_id, item.warehouse_id)
    return mapping


@router.get("/order-volume", response_model=list[WarehouseOrderVolumeOut])
def order_volume(months: int = Query(12, ge=1, le=60), db: Session = Depends(get_db)):
    """Inbound (ordered from vendors) vs. outbound (sold to customers) unit
    volume per warehouse, bucketed by month, for the last `months` months.
    """
    buckets = _month_buckets(months)
    labels = [_month_label(y, m) for y, m in buckets]
    index_of = {(y, m): i for i, (y, m) in enumerate(buckets)}
    start = _window_start(months)
    prod_wh = _product_warehouse_map(db)

    warehouses = db.query(Warehouse).order_by(Warehouse.id).all()
    inbound = {w.id: [0] * len(buckets) for w in warehouses}
    outbound = {w.id: [0] * len(buckets) for w in warehouses}

    po_rows = (
        db.query(PurchaseOrderLine.product_id, PurchaseOrderLine.qty, PurchaseOrder.created_at)
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.purchase_order_id)
        .filter(PurchaseOrder.created_at >= start)
        .all()
    )
    for product_id, qty, created_at in po_rows:
        wh_id = prod_wh.get(product_id)
        key = (created_at.year, created_at.month)
        if wh_id in inbound and key in index_of:
            inbound[wh_id][index_of[key]] += qty or 0

    demand_rows = (
        db.query(DemandRecord.product_id, DemandRecord.qty_sold, DemandRecord.record_date)
        .filter(DemandRecord.record_date >= start)
        .all()
    )
    for product_id, qty_sold, record_date in demand_rows:
        wh_id = prod_wh.get(product_id)
        key = (record_date.year, record_date.month)
        if wh_id in outbound and key in index_of:
            outbound[wh_id][index_of[key]] += qty_sold or 0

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
    buckets = _month_buckets(months)
    labels = [_month_label(y, m) for y, m in buckets]
    index_of = {(y, m): i for i, (y, m) in enumerate(buckets)}
    start = _window_start(months)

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
    start = _window_start(months)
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
    created date for shipments not yet dispatched).
    """
    start = _window_start(months)
    totals: dict[str, float] = {}
    rows = (
        db.query(Shipment.carrier, Shipment.cost, Shipment.ship_date, PurchaseOrder.created_at)
        .outerjoin(PurchaseOrder, PurchaseOrder.id == Shipment.purchase_order_id)
        .all()
    )
    for carrier, cost, ship_date, po_created_at in rows:
        effective_date = ship_date or (po_created_at.date() if po_created_at else None)
        if effective_date is None or effective_date < start:
            continue
        name = carrier or "Unknown"
        totals[name] = totals.get(name, 0.0) + (cost or 0.0)

    ranked = sorted(totals.items(), key=lambda kv: kv[1], reverse=True)
    return [CarrierCostOut(carrier=name, total_cost=round(cost, 2)) for name, cost in ranked]
