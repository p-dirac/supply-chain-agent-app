from datetime import date, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session, joinedload

from app.core.db import get_db
from app.models import DemandForecast, DemandRecord
from app.schemas.schemas import DemandForecastOut, DemandRecordOut

router = APIRouter(prefix="/api/forecasting", tags=["forecasting"])


@router.get("/forecasts", response_model=list[DemandForecastOut])
def list_forecasts(product_id: str | None = None, db: Session = Depends(get_db)):
    q = db.query(DemandForecast).options(joinedload(DemandForecast.product)).order_by(DemandForecast.created_at.desc())
    if product_id:
        q = q.filter(DemandForecast.product_id == product_id)
    return q.limit(200).all()


@router.get("/demand-history", response_model=list[DemandRecordOut])
def demand_history(product_id: str, days: int = 90, db: Session = Depends(get_db)):
    cutoff = date.today() - timedelta(days=days)
    return (
        db.query(DemandRecord)
        .filter(DemandRecord.product_id == product_id, DemandRecord.record_date >= cutoff)
        .order_by(DemandRecord.record_date)
        .all()
    )
