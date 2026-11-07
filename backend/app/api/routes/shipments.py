from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, joinedload

from app.models import Shipment, ShipmentStatus, ShippingRoute
from app.core.db import get_db
from app.schemas.schemas import (
    ShipmentOut, ShipmentCreate, ShipmentStatusUpdate,
    ShippingRouteOut, ShippingRouteCreate, RouteCandidateOut,
)
from app.agents import db_tools

router = APIRouter(prefix="/api/shipments", tags=["shipments"])


@router.get("", response_model=list[ShipmentOut])
def list_shipments(status: str | None = None, db: Session = Depends(get_db)):
    q = (
        db.query(Shipment)
        .options(
            joinedload(Shipment.shipping_route).joinedload(ShippingRoute.legs),
            joinedload(Shipment.scheduled_route).joinedload(ShippingRoute.legs),
        )
        .order_by(Shipment.created_at.desc())
    )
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
def update_shipment_status(shipment_id: int, body: ShipmentStatusUpdate, db: Session = Depends(get_db)):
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


# ---------- Shipping routes (end-to-end candidate lanes + logistics-agent scoring) ----------
#
# NOTE: `/routes/scored` must stay declared before `/routes/{route_id}` —
# FastAPI matches path operations in declaration order, and "scored" would
# otherwise be swallowed by the `{route_id}` path param.

@router.get("/routes", response_model=list[ShippingRouteOut])
def list_routes(
    destination: str | None = None,
    origin_region: str | None = None,
    db: Session = Depends(get_db),
):
    q = db.query(ShippingRoute).options(joinedload(ShippingRoute.legs))
    if destination:
        q = q.filter(ShippingRoute.destination == destination)
    if origin_region:
        q = q.filter(ShippingRoute.origin_region == origin_region)
    return q.order_by(ShippingRoute.origin_region, ShippingRoute.origin_country, ShippingRoute.destination).all()


@router.post("/routes", response_model=ShippingRouteOut)
def create_route(body: ShippingRouteCreate, db: Session = Depends(get_db)):
    route = ShippingRoute(**body.model_dump())
    db.add(route)
    db.commit()
    db.refresh(route)
    return route


@router.get("/routes/scored", response_model=list[RouteCandidateOut])
def scored_routes(destination: str, db: Session = Depends(get_db)):
    """The same cost/transit-time/reliability-scored route candidate list
    the logistics agent hands the LLM — including every currently-active
    disruption's effect on cost, transit time, and reliability — sorted
    best-first. Lets the UI show the trade-off a run would weigh without
    having to trigger one.
    """
    return db_tools.route_candidates_for_destination(db, destination)


@router.get("/routes/{route_id}", response_model=ShippingRouteOut)
def get_route(route_id: int, db: Session = Depends(get_db)):
    route = db.query(ShippingRoute).options(joinedload(ShippingRoute.legs)).get(route_id)
    if not route:
        raise HTTPException(404, "Route not found")
    return route
