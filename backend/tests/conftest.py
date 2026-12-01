"""Shared pytest fixtures for the whole backend test suite.

Test database: a file-based SQLite database (NOT the production
PostgreSQL target). SQLite is chosen for speed and zero external
dependencies; the one thing it can't validate is Postgres-specific SQL,
but none of this app's queries use Postgres-only features, so this is a
safe trade-off for unit/integration-style tests.

IMPORTANT: the environment variables below must be set *before* anything
under ``app`` is imported, because ``app.core.config.get_settings()`` is
``@lru_cache``-d and ``app.core.db`` builds its SQLAlchemy ``engine`` at
import time from ``settings.database_url``. Pytest guarantees this
``conftest.py`` module executes before any test module in this directory
(or its subdirectories) is imported, so setting them here at module level
is early enough.

LLM calls: per project convention, every test mocks the Ollama/qwen2.5:7b
calls (``app.agents.llm.decide`` / ``narrate`` / ``decide_forecast_adjustment``
/ ``get_llm``) rather than hitting a real Ollama instance. Nothing in this
suite requires Ollama to be running.
"""
import os
from pathlib import Path

_TEST_DIR = Path(__file__).resolve().parent
_DB_PATH = _TEST_DIR / "_test_data" / "test.db"
_LOG_DIR = _TEST_DIR / "_test_data" / "logs"
_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
_LOG_DIR.mkdir(parents=True, exist_ok=True)

os.environ["DATABASE_URL"] = f"sqlite:///{_DB_PATH}"
os.environ["AGENT_REASONING_LOG_PATH"] = str(_LOG_DIR / "agent_reasoning.log")
os.environ["FRONTEND_ERROR_LOG_PATH"] = str(_LOG_DIR / "frontend_errors.log")
os.environ.setdefault("OLLAMA_BASE_URL", "http://localhost:11434")
os.environ.setdefault("OLLAMA_MODEL", "qwen2.5:7b")
os.environ.setdefault("CORS_ORIGINS", "http://localhost:5173")
os.environ.setdefault("AGENT_AUTO_APPROVE_BELOW", "5000")

import pytest  # noqa: E402

from app.core.db import Base, engine, SessionLocal  # noqa: E402


@pytest.fixture(autouse=True)
def _fresh_schema():
    """Give every test a clean, empty schema. Function-scoped so tests
    never see leftover rows from a previous test, and cheap enough on
    SQLite that doing it per-test is not a problem.
    """
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def db_session():
    """A real SQLAlchemy session bound to the test SQLite database — the
    same ``SessionLocal`` the app itself uses, since ``DATABASE_URL`` was
    pointed at the test DB before import. Used both for direct unit tests
    of db_tools/nodes and for arranging/asserting fixture data around API
    calls made through the ``client`` fixture (a different connection to
    the same on-disk file, which SQLite handles fine across threads).
    """
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def client():
    """A FastAPI TestClient for the real app. No dependency override is
    needed: ``app.core.db.get_db`` already opens sessions via the same
    ``SessionLocal`` bound to the test database.
    """
    from fastapi.testclient import TestClient
    from app.main import app

    with TestClient(app) as c:
        yield c


# ---------------------------------------------------------------------------
# Fixture-data factories
# ---------------------------------------------------------------------------
# Small, explicit helpers (not a framework) for building the rows each test
# needs. Each one commits and returns the ORM object with its id populated.

from datetime import date, datetime, timedelta  # noqa: E402

from app.models import (  # noqa: E402
    Vendor, Product, VendorProduct, Warehouse, InventoryItem, DemandRecord,
    DemandForecast, PurchaseOrder, PurchaseOrderLine, ShippingRoute, RouteLeg,
    RouteLegType, DisruptionEvent, DisruptionCategory, DisruptionStatus,
    RouteDisruption, Shipment, ShipmentStatus, POStatus, AgentRun,
    AgentRunStatus, AgentMessage, ApprovalRequest, ApprovalStatus,
    SimulationClock,
)


def make_vendor(db, **kw) -> Vendor:
    defaults = dict(name="Test Vendor", lead_time_days=7, reliability_score=0.9)
    defaults.update(kw)
    v = Vendor(**defaults)
    db.add(v)
    db.commit()
    db.refresh(v)
    return v


def make_warehouse(db, **kw) -> Warehouse:
    defaults = dict(name="Main DC", location="Columbus, OH", latitude=39.96, longitude=-82.99)
    defaults.update(kw)
    w = Warehouse(**defaults)
    db.add(w)
    db.commit()
    db.refresh(w)
    return w


_sku_counter = iter(range(1, 1_000_000))


def make_product(db, **kw) -> Product:
    defaults = dict(
        sku=f"SKU-{next(_sku_counter):06d}", name="Widget", category="Hardware",
        unit_cost=10.0, unit_price=20.0,
    )
    defaults.update(kw)
    p = Product(**defaults)
    db.add(p)
    db.commit()
    db.refresh(p)
    return p


def make_inventory_item(db, product, warehouse, **kw) -> InventoryItem:
    defaults = dict(
        product_id=product.id, warehouse_id=warehouse.id,
        qty_on_hand=5, qty_reserved=0, reorder_point=20, reorder_qty=100,
    )
    defaults.update(kw)
    it = InventoryItem(**defaults)
    db.add(it)
    db.commit()
    db.refresh(it)
    return it


def make_vendor_product(db, vendor, product, **kw) -> VendorProduct:
    defaults = dict(vendor_id=vendor.id, product_id=product.id, unit_cost=10.0, lead_time_days=7, min_order_qty=1)
    defaults.update(kw)
    vp = VendorProduct(**defaults)
    db.add(vp)
    db.commit()
    db.refresh(vp)
    return vp


def make_demand_records(db, product, warehouse, qtys: list[int], start: date | None = None) -> list[DemandRecord]:
    start = start or (date.today() - timedelta(days=len(qtys)))
    rows = []
    for i, qty in enumerate(qtys):
        r = DemandRecord(
            product_id=product.id, warehouse_id=warehouse.id,
            record_date=start + timedelta(days=i), qty_sold=qty,
        )
        db.add(r)
        rows.append(r)
    db.commit()
    for r in rows:
        db.refresh(r)
    return rows


def make_route(db, **kw) -> ShippingRoute:
    defaults = dict(
        origin="Columbus, OH", origin_country=None, origin_region=None,
        destination="Main DC", carrier="Regional Freight",
        mode="truck", distance_km=500.0, cost=200.0, avg_transit_days=3.0,
        reliability_score=0.95,
    )
    defaults.update(kw)
    r = ShippingRoute(**defaults)
    db.add(r)
    db.commit()
    db.refresh(r)
    return r


def make_disruption(db, route: ShippingRoute | None = None, **kw) -> DisruptionEvent:
    defaults = dict(
        category=DisruptionCategory.port_strike, title="Test Disruption",
        description="A test disruption.", region="Test Region",
        status=DisruptionStatus.active, severity=0.5,
        cost_impact_pct=0.1, delay_impact_days=2.0, reliability_impact=0.05,
    )
    defaults.update(kw)
    d = DisruptionEvent(**defaults)
    db.add(d)
    db.flush()
    if route is not None:
        db.add(RouteDisruption(route_id=route.id, disruption_id=d.id))
    db.commit()
    db.refresh(d)
    return d


def make_purchase_order(db, vendor, **kw) -> PurchaseOrder:
    defaults = dict(
        vendor_id=vendor.id, status=POStatus.approved, total_amount=100.0,
        order_date=date.today(), expected_date=date.today() + timedelta(days=7),
        created_by="test",
    )
    defaults.update(kw)
    po = PurchaseOrder(**defaults)
    db.add(po)
    db.commit()
    db.refresh(po)
    return po


def make_shipment(db, purchase_order=None, route=None, **kw) -> Shipment:
    defaults = dict(
        purchase_order_id=purchase_order.id if purchase_order else None,
        shipping_route_id=route.id if route else None,
        scheduled_route_id=route.id if route else None,
        carrier=route.carrier if route else "Carrier",
        origin=route.origin if route else "Origin",
        destination=route.destination if route else "Destination",
        distance_km=route.distance_km if route else 100.0,
        cost=route.cost if route else 50.0,
        status=ShipmentStatus.pending,
        ship_date=date.today(),
        eta=date.today() + timedelta(days=3),
    )
    defaults.update(kw)
    s = Shipment(**defaults)
    db.add(s)
    db.commit()
    db.refresh(s)
    return s


def make_agent_run(db, **kw) -> AgentRun:
    defaults = dict(trigger="manual", goal="Test run", status=AgentRunStatus.running, sim_date=date.today())
    defaults.update(kw)
    run = AgentRun(**defaults)
    db.add(run)
    db.commit()
    db.refresh(run)
    return run
