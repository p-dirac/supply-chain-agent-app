from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, joinedload

from app.core.db import get_db
from app.models import DisruptionEvent, DisruptionStatus, DisruptionCategory
from app.schemas.schemas import DisruptionEventOut, DisruptionEventCreate, DisruptionStatusUpdate
from app.agents import db_tools

router = APIRouter(prefix="/api/disruptions", tags=["disruptions"])


@router.get("", response_model=list[DisruptionEventOut])
def list_disruptions(
    active_only: bool = False,
    category: str | None = None,
    db: Session = Depends(get_db),
):
    """Every real-world-style event (tariffs, strikes, canal restrictions,
    weather, trade wars, fuel-cost spikes, ...) that can affect a shipping
    lane's cost, transit time, or reliability. `active_only=true` hides
    anything already marked resolved.
    """
    return db_tools.list_disruptions(db, active_only=active_only, category=category)


@router.get("/{disruption_id}", response_model=DisruptionEventOut)
def get_disruption(disruption_id: int, db: Session = Depends(get_db)):
    event = (
        db.query(DisruptionEvent)
        .options(joinedload(DisruptionEvent.route_links))
        .get(disruption_id)
    )
    if not event:
        raise HTTPException(404, "Disruption not found")
    return event


@router.post("", response_model=DisruptionEventOut)
def create_disruption(body: DisruptionEventCreate, db: Session = Depends(get_db)):
    try:
        category = DisruptionCategory(body.category)
    except ValueError:
        raise HTTPException(400, f"Invalid category '{body.category}'")
    data = body.model_dump(exclude={"route_ids", "category"})
    data["category"] = category
    return db_tools.create_disruption(db, data, body.route_ids)


@router.patch("/{disruption_id}/status", response_model=DisruptionEventOut)
def update_disruption_status(disruption_id: int, body: DisruptionStatusUpdate, db: Session = Depends(get_db)):
    try:
        status = DisruptionStatus(body.status)
    except ValueError:
        raise HTTPException(400, f"Invalid status '{body.status}'")
    event = db_tools.set_disruption_status(db, disruption_id, status)
    if not event:
        raise HTTPException(404, "Disruption not found")
    return event
