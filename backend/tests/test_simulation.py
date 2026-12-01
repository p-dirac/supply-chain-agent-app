"""Unit tests for app/agents/simulation.py — the time evolver ("Next Month").

LLM calls (extract_affected_routes, used to link a generated disruption to
routes) are mocked rather than hitting real Ollama, per project convention.
"""
import random
from datetime import date, timedelta

import pytest

from app.agents import simulation
from app.models import (
    SimulationClock, ShipmentStatus, POStatus, DisruptionStatus, DisruptionEvent,
    InventoryItem, DemandRecord,
)

from tests.conftest import (
    make_vendor, make_product, make_warehouse, make_inventory_item,
    make_route, make_purchase_order, make_shipment, make_disruption,
)


# ---------------------------------------------------------------------------
# Clock
# ---------------------------------------------------------------------------

class TestClock:
    def test_start_simulation_creates_clock_at_today(self, db_session):
        clock = simulation.start_simulation(db_session, time_span_years=2)
        today = date.today()
        assert clock.year == today.year
        assert clock.month == today.month
        assert clock.time_span_months == 24
        assert clock.elapsed_months == 0

    def test_start_simulation_resets_existing_clock(self, db_session):
        simulation.start_simulation(db_session, time_span_years=1)
        simulation.run_next_month(db_session)
        clock = db_session.get(SimulationClock, "singleton")
        assert clock.elapsed_months == 1

        simulation.start_simulation(db_session, time_span_years=3)
        clock = db_session.get(SimulationClock, "singleton")
        assert clock.elapsed_months == 0
        assert clock.time_span_months == 36

    def test_get_or_create_clock_creates_default_when_missing(self, db_session):
        assert db_session.get(SimulationClock, "singleton") is None
        clock = simulation.get_or_create_clock(db_session)
        assert clock is not None
        assert clock.time_span_months == 12

    def test_clock_state_reports_finished_when_elapsed_reaches_span(self, db_session):
        simulation.start_simulation(db_session, time_span_years=1)
        state = simulation.clock_state(db_session)
        assert state["finished"] is False
        clock = db_session.get(SimulationClock, "singleton")
        clock.elapsed_months = 12
        db_session.commit()
        state = simulation.clock_state(db_session)
        assert state["finished"] is True

    def test_advance_clock_rolls_december_into_january(self, db_session):
        clock = SimulationClock(id="singleton", year=2025, month=12, time_span_months=12, elapsed_months=0)
        db_session.add(clock)
        db_session.commit()
        simulation._advance_clock(clock)
        assert clock.year == 2026
        assert clock.month == 1
        assert clock.elapsed_months == 1

    def test_advance_clock_normal_month_increment(self, db_session):
        clock = SimulationClock(id="singleton", year=2025, month=5, time_span_months=12, elapsed_months=2)
        db_session.add(clock)
        db_session.commit()
        simulation._advance_clock(clock)
        assert clock.year == 2025
        assert clock.month == 6
        assert clock.elapsed_months == 3


# ---------------------------------------------------------------------------
# simulate_monthly_sales
# ---------------------------------------------------------------------------

class TestSimulateMonthlySales:
    def test_reduces_qty_within_configured_pct_range_and_logs_demand(self, db_session, monkeypatch):
        monkeypatch.setattr(random, "uniform", lambda lo, hi: 0.5)  # deterministic 50%
        wh = make_warehouse(db_session)
        p = make_product(db_session)
        item = make_inventory_item(db_session, p, wh, qty_on_hand=100, reorder_point=20)

        sim_date = date.today()
        results = simulation.simulate_monthly_sales(db_session, sim_date)

        db_session.refresh(item)
        assert item.qty_on_hand == 50
        assert len(results) == 1
        assert results[0]["reduced_qty"] == 50
        assert results[0]["reduced_pct"] == 50.0

        demand = db_session.query(DemandRecord).filter(DemandRecord.product_id == p.id).one()
        assert demand.qty_sold == 50
        assert demand.record_date == sim_date

    def test_zero_qty_on_hand_items_are_skipped(self, db_session):
        wh = make_warehouse(db_session)
        p = make_product(db_session)
        make_inventory_item(db_session, p, wh, qty_on_hand=0, reorder_point=20)
        results = simulation.simulate_monthly_sales(db_session, date.today())
        assert results == []

    def test_qty_never_goes_negative(self, db_session, monkeypatch):
        monkeypatch.setattr(random, "uniform", lambda lo, hi: hi)  # max reduction pct
        wh = make_warehouse(db_session)
        p = make_product(db_session)
        item = make_inventory_item(db_session, p, wh, qty_on_hand=10, reorder_point=20)
        simulation.simulate_monthly_sales(db_session, date.today())
        db_session.refresh(item)
        assert item.qty_on_hand >= 0


# ---------------------------------------------------------------------------
# process_shipment_arrivals
# ---------------------------------------------------------------------------

class TestProcessShipmentArrivals:
    def test_delivers_due_shipment_and_restocks_destination(self, db_session, monkeypatch):
        monkeypatch.setattr(random, "uniform", lambda lo, hi: 1.5)  # 150% restock
        wh = make_warehouse(db_session, name="DC1")
        p = make_product(db_session)
        v = make_vendor(db_session)
        po = make_purchase_order(db_session, v, status=POStatus.sent)
        from app.models import PurchaseOrderLine
        db_session.add(PurchaseOrderLine(purchase_order_id=po.id, product_id=p.id, qty=10, unit_cost=5.0))
        db_session.commit()

        item = make_inventory_item(db_session, p, wh, qty_on_hand=5, reorder_point=20)
        shipment = make_shipment(
            db_session, purchase_order=po, status=ShipmentStatus.in_transit,
            destination="DC1", eta=date.today() - timedelta(days=1),
        )

        sim_date = date.today()
        results = simulation.process_shipment_arrivals(db_session, sim_date)

        db_session.refresh(shipment)
        db_session.refresh(po)
        db_session.refresh(item)
        assert shipment.status == ShipmentStatus.delivered
        assert shipment.delivered_date == sim_date
        assert po.status == POStatus.received
        # restock = reorder_point(20) * 1.5 = 30, on top of existing 5
        assert item.qty_on_hand == 35
        assert len(results) == 1
        assert results[0]["restocked_items"][0]["restocked_qty"] == 30

    def test_creates_inventory_item_if_destination_has_none_yet(self, db_session, monkeypatch):
        monkeypatch.setattr(random, "uniform", lambda lo, hi: 1.5)
        wh = make_warehouse(db_session, name="NewDC")
        p = make_product(db_session)
        v = make_vendor(db_session)
        po = make_purchase_order(db_session, v, status=POStatus.sent)
        from app.models import PurchaseOrderLine
        db_session.add(PurchaseOrderLine(purchase_order_id=po.id, product_id=p.id, qty=10, unit_cost=5.0))
        db_session.commit()
        make_shipment(
            db_session, purchase_order=po, status=ShipmentStatus.pending,
            destination="NewDC", eta=date.today() - timedelta(days=1),
        )

        results = simulation.process_shipment_arrivals(db_session, date.today())
        item = db_session.query(InventoryItem).filter(
            InventoryItem.product_id == p.id, InventoryItem.warehouse_id == wh.id
        ).one()
        assert item.qty_on_hand > 0

    def test_ignores_shipments_not_yet_due(self, db_session):
        wh = make_warehouse(db_session)
        v = make_vendor(db_session)
        po = make_purchase_order(db_session, v, status=POStatus.sent)
        make_shipment(
            db_session, purchase_order=po, status=ShipmentStatus.in_transit,
            destination=wh.name, eta=date.today() + timedelta(days=10),
        )
        results = simulation.process_shipment_arrivals(db_session, date.today())
        assert results == []

    def test_ignores_already_delivered_shipments(self, db_session):
        wh = make_warehouse(db_session)
        v = make_vendor(db_session)
        po = make_purchase_order(db_session, v, status=POStatus.received)
        make_shipment(
            db_session, purchase_order=po, status=ShipmentStatus.delivered,
            destination=wh.name, eta=date.today() - timedelta(days=30),
        )
        results = simulation.process_shipment_arrivals(db_session, date.today())
        assert results == []


# ---------------------------------------------------------------------------
# Disruption generation / resolution
# ---------------------------------------------------------------------------

class TestDisruptionGeneration:
    def test_generate_disruption_event_grounds_in_a_real_route(self, db_session):
        route = make_route(db_session, carrier="GroundedCarrier")
        event, grounding = simulation.generate_disruption_event(db_session, date.today())
        assert event.id is not None
        assert event.status == DisruptionStatus.active
        assert event.source_note == "Simulated news feed (time evolver)"
        assert grounding.id == route.id
        assert event.resolved_at > event.started_at

    def test_generate_disruption_event_with_no_routes_still_creates_event(self, db_session):
        event, grounding = simulation.generate_disruption_event(db_session, date.today())
        assert event.id is not None
        assert grounding is None
        # `region` is always set directly from origin_label (unlike title/body,
        # which only interpolate {origin_label} for some disruption categories).
        assert event.region == "an upstream hub"

    def test_link_affected_routes_falls_back_to_grounding_route_when_llm_empty(self, db_session, monkeypatch):
        monkeypatch.setattr(simulation.agent_llm, "extract_affected_routes", lambda **kw: [])
        route = make_route(db_session)
        event, grounding = simulation.generate_disruption_event(db_session, date.today())
        event = simulation.link_affected_routes(db_session, event, grounding)
        assert grounding.id in event.affected_route_ids

    def test_link_affected_routes_uses_llm_extraction_when_available(self, db_session, monkeypatch):
        r1 = make_route(db_session)
        r2 = make_route(db_session)
        monkeypatch.setattr(
            simulation.agent_llm, "extract_affected_routes",
            lambda **kw: [{"route_id": r2.id, "reason": "named directly"}],
        )
        event, grounding = simulation.generate_disruption_event(db_session, date.today())
        event = simulation.link_affected_routes(db_session, event, grounding)
        assert event.affected_route_ids == [r2.id]

    def test_resolve_due_disruptions_flips_status_when_target_reached(self, db_session):
        past_due = make_disruption(
            db_session, status=DisruptionStatus.active,
            resolved_at=None,
        )
        # resolved_at set directly since make_disruption doesn't take it by default
        past_due.resolved_at = (date.today() - timedelta(days=1))
        from datetime import datetime
        past_due.resolved_at = datetime.combine(date.today() - timedelta(days=1), datetime.min.time())
        db_session.commit()

        not_due = make_disruption(db_session, status=DisruptionStatus.active)
        from datetime import datetime as dt
        not_due.resolved_at = dt.combine(date.today() + timedelta(days=30), dt.min.time())
        db_session.commit()

        resolved = simulation.resolve_due_disruptions(db_session, date.today())
        resolved_ids = {e.id for e in resolved}
        assert past_due.id in resolved_ids
        assert not_due.id not in resolved_ids

        db_session.refresh(past_due)
        assert past_due.status == DisruptionStatus.resolved

    def test_resolve_due_disruptions_ignores_already_resolved(self, db_session):
        from datetime import datetime
        event = make_disruption(db_session, status=DisruptionStatus.resolved)
        event.resolved_at = datetime.combine(date.today() - timedelta(days=5), datetime.min.time())
        db_session.commit()
        resolved = simulation.resolve_due_disruptions(db_session, date.today())
        assert resolved == []


# ---------------------------------------------------------------------------
# run_next_month orchestration
# ---------------------------------------------------------------------------

class TestRunNextMonth:
    def test_full_month_advance_returns_combined_result(self, db_session, monkeypatch):
        monkeypatch.setattr(simulation.agent_llm, "extract_affected_routes", lambda **kw: [])
        simulation.start_simulation(db_session, time_span_years=1)
        make_route(db_session)  # grounding route for the new disruption

        result = simulation.run_next_month(db_session)

        assert result["elapsed_months"] == 1
        assert "shipments_arrived" in result
        assert "sales_reductions" in result
        assert result["new_disruption"] is not None
        assert "resolved_disruptions" in result

        clock = db_session.get(SimulationClock, "singleton")
        assert clock.elapsed_months == 1

    def test_run_next_month_without_prior_start_bootstraps_clock(self, db_session, monkeypatch):
        monkeypatch.setattr(simulation.agent_llm, "extract_affected_routes", lambda **kw: [])
        assert db_session.get(SimulationClock, "singleton") is None
        result = simulation.run_next_month(db_session)
        assert result["elapsed_months"] == 1
