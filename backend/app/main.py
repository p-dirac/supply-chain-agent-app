from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import get_settings
from app.core.db import Base, engine
from app.models import entities  # noqa: F401 — ensures models are registered before create_all
from app.api.routes import inventory, forecasting, procurement, shipments, agents, dashboard, disruptions, simulation, trends, client_errors

settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(title="Supply Chain Agent Workflow API", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def no_store_cache_headers(request: Request, call_next):
    """Every /api/* response is dynamic (live DB state, simulation state,
    agent runs) and must never be served stale from the browser's HTTP
    cache. Without an explicit Cache-Control header, a GET response with no
    other validator is still heuristically cacheable per the HTTP spec, and
    we hit exactly this: during dev, the backend going up and down between
    restarts meant a browser could cache a transient non-JSON response
    (e.g. a proxy error page) for a URL like /api/dashboard/kpis, then keep
    serving that same stale response on every later page load — without
    the request ever reaching this server again — even once the backend
    was back up and working fine. (Confirmed via backend/logs/backend.log:
    the GET requests never appeared in the log at all, while a POST fired
    moments later for the same page load did — proof the GET never left
    the browser.) `no-store` forbids caching outright, for every response,
    regardless of status code.
    """
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response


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
app.include_router(client_errors.router)
