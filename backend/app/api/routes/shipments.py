from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.models import Shipment, ShipmentStatus
from app.core.db import get_db
from app.schemas.schemas import ShipmentOut, ShipmentCreate, ShipmentStatusUpdate

router = APIRouter(prefix="/api/shipments", tags=["shipments"])


@router.get("", response_model=list[ShipmentOut])
def list_shipments(status: str | None = None, db: Session = Depends(get_db)):
    q = db.query(Shipment).order_by(Shipment.created_at.desc())
    if status:
        q = q.filter(Shipment.status == status)
    return q.all()


@router.post("", response_model=ShipmentOut)
def create_shipment(body: ShipmentCreate, db: Session = Depends(get_db)):
    shipment = Shipment(**body.model_dump(), status=ShipmentStatus.pending)
    db.add(shipment)
    db.commit()
    db.refresh(shipment)
    return shipment


@router.patch("/{shipment_id}/status", response_model=ShipmentOut)
def update_shipment_status(shipment_id: str, body: ShipmentStatusUpdate, db: Session = Depends(get_db)):
    shipment = db.query(Shipment).get(shipment_id)
    if not shipment:
        raise HTTPException(404, "Shipment not found")
    try:
        shipment.status = ShipmentStatus(body.status)
    except ValueError:
        raise HTTPException(400, f"Invalid status '{body.status}'")
    if body.delivered_date:
        shipment.delivered_date = body.delivered_date
    db.commit()
    db.refresh(shipment)
    return shipment
