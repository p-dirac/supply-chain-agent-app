from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.models import InventoryItem, Product, PurchaseOrder, POStatus, ApprovalRequest, ApprovalStatus, Shipment, ShipmentStatus
from app.schemas.schemas import DashboardKPIs

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("/kpis", response_model=DashboardKPIs)
def kpis(db: Session = Depends(get_db)):
    items = db.query(InventoryItem).all()
    low_stock = [i for i in items if (i.qty_on_hand - i.qty_reserved) <= i.reorder_point]

    products_by_id = {p.id: p for p in db.query(Product).all()}
    inventory_value = sum((products_by_id.get(i.product_id).unit_cost if products_by_id.get(i.product_id) else 0) * i.qty_on_hand for i in items)

    open_po_statuses = [POStatus.draft, POStatus.pending_approval, POStatus.approved, POStatus.sent]
    open_pos = db.query(PurchaseOrder).filter(PurchaseOrder.status.in_(open_po_statuses)).count()

    pending_approvals = db.query(ApprovalRequest).filter(ApprovalRequest.status == ApprovalStatus.pending).count()

    in_transit = db.query(Shipment).filter(Shipment.status == ShipmentStatus.in_transit).count()
    delayed = db.query(Shipment).filter(Shipment.status == ShipmentStatus.delayed).count()

    return DashboardKPIs(
        total_skus=db.query(Product).count(),
        low_stock_count=len(low_stock),
        open_purchase_orders=open_pos,
        pending_approvals=pending_approvals,
        shipments_in_transit=in_transit,
        shipments_delayed=delayed,
        inventory_value=round(inventory_value, 2),
    )
