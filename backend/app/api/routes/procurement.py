from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, joinedload

from app.core.db import get_db
from app.models import PurchaseOrder, PurchaseOrderLine, POStatus
from app.schemas.schemas import PurchaseOrderOut, PurchaseOrderCreate, POStatusUpdate

router = APIRouter(prefix="/api/procurement", tags=["procurement"])


@router.get("/purchase-orders", response_model=list[PurchaseOrderOut])
def list_purchase_orders(status: str | None = None, db: Session = Depends(get_db)):
    q = db.query(PurchaseOrder).options(
        joinedload(PurchaseOrder.vendor), joinedload(PurchaseOrder.lines).joinedload(PurchaseOrderLine.product)
    ).order_by(PurchaseOrder.created_at.desc())
    if status:
        q = q.filter(PurchaseOrder.status == status)
    return q.all()


@router.post("/purchase-orders", response_model=PurchaseOrderOut)
def create_purchase_order(body: PurchaseOrderCreate, db: Session = Depends(get_db)):
    from app.models import Product

    total = 0.0
    po = PurchaseOrder(
        vendor_id=body.vendor_id,
        status=POStatus.draft,
        expected_date=body.expected_date,
        notes=body.notes,
        created_by="user",
        total_amount=0,
    )
    db.add(po)
    db.flush()
    for line in body.lines:
        product = db.query(Product).get(line.product_id)
        unit_cost = line.unit_cost if line.unit_cost is not None else (product.unit_cost if product else 0)
        total += unit_cost * line.qty
        db.add(PurchaseOrderLine(purchase_order_id=po.id, product_id=line.product_id, qty=line.qty, unit_cost=unit_cost))
    po.total_amount = total
    db.commit()
    db.refresh(po)
    return po


@router.patch("/purchase-orders/{po_id}/status", response_model=PurchaseOrderOut)
def update_po_status(po_id: int, body: POStatusUpdate, db: Session = Depends(get_db)):
    po = db.query(PurchaseOrder).get(po_id)
    if not po:
        raise HTTPException(404, "Purchase order not found")
    try:
        po.status = POStatus(body.status)
    except ValueError:
        raise HTTPException(400, f"Invalid status '{body.status}'")
    db.commit()
    db.refresh(po)
    return po
