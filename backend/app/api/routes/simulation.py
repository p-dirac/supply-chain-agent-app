from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.agents import simulation
from app.schemas.schemas import SimulationStateOut, SimulationStartIn, NextMonthResult

router = APIRouter(prefix="/api/simulation", tags=["simulation"])


@router.get("/state", response_model=SimulationStateOut)
def get_state(db: Session = Depends(get_db)):
    return simulation.clock_state(db)


@router.post("/start", response_model=SimulationStateOut)
def start(body: SimulationStartIn, db: Session = Depends(get_db)):
    simulation.start_simulation(db, body.time_span_years)
    return simulation.clock_state(db)


@router.post("/next-month", response_model=NextMonthResult)
def next_month(db: Session = Depends(get_db)):
    return simulation.run_next_month(db)
