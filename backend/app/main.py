from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import get_settings
from app.core.db import Base, engine
from app.models import entities  # noqa: F401 — ensures models are registered before create_all
from app.api.routes import inventory, forecasting, procurement, shipments, agents, dashboard, disruptions, simulation, trends

settings = get_settings()

app = FastAPI(title="Supply Chain Agent Workflow API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def on_startup():
    Base.metadata.create_all(bind=engine)


@app.get("/api/health")
def health():
    return {"status": "ok", "model": settings.ollama_model}


app.include_router(dashboard.router)
app.include_router(inventory.router)
app.include_router(forecasting.router)
app.include_router(procurement.router)
app.include_router(shipments.router)
app.include_router(disruptions.router)
app.include_router(agents.router)
app.include_router(simulation.router)
app.include_router(trends.router)
