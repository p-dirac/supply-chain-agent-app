"""Unit tests for app/agents/db_tools.py — the deterministic data-access and
scoring helpers the agent nodes build on. These are pure logic against a real
(SQLite) database, no LLM/network involved.
"""
from datetime import date, timedelta

import pytest

from app.agents import db_tools
from app.models import (
    POStatus, ShipmentStatus, DisruptionStatus, DisruptionCategory,
    ApprovalStatus, SimulationClock,
)

from tests.conftest import (
    make_vendor, make_product, make_warehouse, make_inventory_item,
    make_vendor_product, make_demand_records, make_route, make_disruption,
    make_purchase_order, make_shipment, make_agent_run,
)


# ---------------------------------------------------------------------------
# current_sim_date
# ---------------------------------------------------------------------------

class TestCurrentSimDate:
    def test_defaults_to_today_when_no_clock(self, db_session):
        assert db_tools.current_sim_date(db_session) == date.today()

    def test_reads_clock_year_month_day_fixed_at_1(self, db_session):
        clock = SimulationClock(id="singleton", year=2030, month=6, time_span_months=12)
        db_session.add(clock)
        db_session.commit()
        assert db_tools.current_sim_date(db_session) == date(2030, 6, 1)


# ---------------------------------------------------------------------------
# find_low_stock_items
# ---------------------------------------------------------------------------

class TestFindLowStockItems:
    def test_finds_items_at_or_below_reorder_point(self, db_session):
        wh = make_warehouse(db_session)
        p_low = make_product(db_session, name="Low")
        p_ok = make_product(db_session, name="OK")
        make_inventory_item(db_session, p_low, wh, qty_on_hand=5, qty_reserved=0, reorder_point=20)
        make_inventory_item(db_session, p_ok, wh, qty_on_hand=500, qty_reserved=0, reorder_point=20)

        low = db_tools.find_low_stock_items(db_session)
        skus = {item["sku"] for item in low}
        assert p_low.sku in skus
        assert p_ok.sku not in skus

    def test_available_floored_at_zero_not_negative(self, db_session):
        wh = make_warehouse(db_session)
        p = make_product(db_session)
        make_inventory_item(db_session, p, wh, qty_on_hand=5, qty_reserved=50, reorder_point=20)

        [item] = db_tools.find_low_stock_items(db_session)
        assert item["qty_available"] == 0

    def test_filters_by_product_id(self, db_session):
        wh = make_warehouse(db_session)
        p1 = make_product(db_session)
        p2 = make_product(db_session)
        make_inventory_item(db_session, p1, wh, qty_on_hand=1, reorder_point=20)
        make_inventory_item(db_session, p2, wh, qty_on_hand=1, reorder_point=20)

        result = db_tools.find_low_stock_items(db_session, product_id=p1.id)
        assert len(result) == 1
        assert result[0]["product_id"] == p1.id

    def test_exactly_at_reorder_point_counts_as_low(self, db_session):
        wh = make_warehouse(db_session)
        p = make_product(db_session)
        make_inventory_item(db_session, p, wh, qty_on_hand=20, qty_reserved=0, reorder_point=20)
        assert len(db_tools.find_low_stock_items(db_session)) == 1


# ---------------------------------------------------------------------------
# demand_stats_for_product / baseline_forecast_from_stats
# ---------------------------------------------------------------------------

class TestDemandStats:
    def test_no_history_returns_defaults(self, db_session):
        p = make_product(db_session)
        stats = db_tools.demand_stats_for_product(db_session, p.id)
        assert stats["has_history"] is False
        assert stats["sample_count"] == 0

    def test_computes_recent_vs_older_average_and_trend(self, db_session):
        wh = make_warehouse(db_session)
        p = make_product(db_session)
        # 40 days of older demand at 5/day, then 30 days of recent demand at 10/day (upward trend)
        make_demand_records(
            db_session, p, wh,
            qtys=[5] * 40 + [10] * 30,
            start=date.today() - timedelta(days=70),
        )
        stats = db_tools.demand_stats_for_product(db_session, p.id, days=90)
        assert stats["has_history"] is True
        assert stats["sample_count"] == 70
        assert stats["recent_avg"] == 10.0
        assert stats["older_avg"] == 5.0
        assert stats["trend_pct"] == 100.0  # (10-5)/5 = 100%

    def test_excludes_records_outside_days_window(self, db_session):
        wh = make_warehouse(db_session)
        p = make_product(db_session)
        make_demand_records(db_session, p, wh, qtys=[99], start=date.today() - timedelta(days=200))
        stats = db_tools.demand_stats_for_product(db_session, p.id, days=90)
        assert stats["has_history"] is False


class TestBaselineForecast:
    def test_no_history_uses_minimal_fallback(self):
        stats = {"has_history": False}
        result = db_tools.baseline_forecast_from_stats(stats, horizon_days=30)
        assert result["predicted_qty"] == 30.0  # 1.0/day * 30
        assert result["confidence"] == 0.3

    def test_trend_clamped_to_plus_50_pct(self):
        stats = {"has_history": True, "recent_avg": 10.0, "trend_pct": 500.0, "sample_count": 10}
        result = db_tools.baseline_forecast_from_stats(stats, horizon_days=30)
        # clamped trend of +50% -> daily = 10 * 1.5 = 15 -> 450 over 30 days
        assert result["predicted_qty"] == 450.0

    def test_trend_clamped_to_minus_50_pct_never_negative(self):
        stats = {"has_history": True, "recent_avg": 10.0, "trend_pct": -500.0, "sample_count": 10}
        result = db_tools.baseline_forecast_from_stats(stats, horizon_days=30)
        assert result["predicted_qty"] == 150.0  # 10 * 0.5 * 30
        assert result["predicted_qty"] >= 0

    def test_confidence_increases_with_sample_count_capped_at_095(self):
        stats = {"has_history": True, "recent_avg": 5.0, "trend_pct": 0.0, "sample_count": 1000}
        result = db_tools.baseline_forecast_from_stats(stats)
        assert result["confidence"] == 0.95


class TestRecommendedOrderQty:
    def test_no_forecast_uses_base_reorder_qty(self):
        item = {"reorder_qty": 100, "qty_available": 5}
        assert db_tools.recommended_order_qty(item, None) == 100

    def test_forecast_covers_horizon_above_base(self):
        item = {"reorder_qty": 100, "qty_available": 5}
        forecast = {"predicted_qty": 300.0}
        # needed = 300 - 5 = 295 > base(100)
        assert db_tools.recommended_order_qty(item, forecast) == 295

    def test_forecast_below_base_still_uses_base(self):
        item = {"reorder_qty": 100, "qty_available": 50}
        forecast = {"predicted_qty": 60.0}
        # needed = 60-50=10, max(100,10) = 100
        assert db_tools.recommended_order_qty(item, forecast) == 100


# ---------------------------------------------------------------------------
# vendor_candidates_for_product
# ---------------------------------------------------------------------------

class TestVendorCandidates:
    def test_no_sourcing_options_returns_empty(self, db_session):
        p = make_product(db_session)
        assert db_tools.vendor_candidates_for_product(db_session, p.id) == []

    def test_sorted_best_first_by_composite_score(self, db_session):
        p = make_product(db_session)
        cheap_fast_reliable = make_vendor(db_session, name="Best", reliability_score=0.99)
        expensive_slow = make_vendor(db_session, name="Worst", reliability_score=0.5)
        make_vendor_product(db_session, cheap_fast_reliable, p, unit_cost=5.0, lead_time_days=2)
        make_vendor_product(db_session, expensive_slow, p, unit_cost=50.0, lead_time_days=30)

        candidates = db_tools.vendor_candidates_for_product(db_session, p.id)
        assert len(candidates) == 2
        assert candidates[0]["vendor_name"] == "Best"
        assert candidates[0]["composite_score"] > candidates[1]["composite_score"]

    def test_single_candidate_scores_1_0_on_every_normalized_axis(self, db_session):
        p = make_product(db_session)
        v = make_vendor(db_session, reliability_score=0.8)
        make_vendor_product(db_session, v, p, unit_cost=10.0, lead_time_days=5)

        [only] = db_tools.vendor_candidates_for_product(db_session, p.id)
        # cost_score=1.0, lead_score=1.0 (no spread), reliability=0.8
        # composite = 0.4*1 + 0.3*1 + 0.3*0.8 = 0.94
        assert only["composite_score"] == pytest.approx(0.94, abs=1e-6)


# ---------------------------------------------------------------------------
# vendor_cost_disruption_impact
# ---------------------------------------------------------------------------

class TestVendorCostDisruptionImpact:
    def test_no_disruption_multiplier_is_1(self, db_session):
        v = make_vendor(db_session)
        result = db_tools.vendor_cost_disruption_impact(db_session, v)
        assert result["multiplier"] == 1.0
        assert result["disruptions"] == []

    def test_domestic_vendor_matched_against_united_states_routes(self, db_session):
        v = make_vendor(db_session, origin_country=None)  # domestic
        route = make_route(db_session, origin_country="United States")
        make_disruption(
            db_session, route=route, category=DisruptionCategory.tariff, cost_impact_pct=0.2,
        )
        result = db_tools.vendor_cost_disruption_impact(db_session, v)
        assert result["multiplier"] == pytest.approx(1.2)
        assert len(result["disruptions"]) == 1

    def test_overseas_vendor_matched_by_origin_country(self, db_session):
        v = make_vendor(db_session, origin_country="China", origin_region="Asia")
        route = make_route(db_session, origin_country="China", origin_region="Asia")
        make_disruption(db_session, route=route, category=DisruptionCategory.trade_war, cost_impact_pct=0.15)
        result = db_tools.vendor_cost_disruption_impact(db_session, v)
        assert result["multiplier"] == pytest.approx(1.15)

    def test_freight_only_category_ignored(self, db_session):
        v = make_vendor(db_session, origin_country=None)
        route = make_route(db_session, origin_country="United States")
        make_disruption(db_session, route=route, category=DisruptionCategory.port_congestion, cost_impact_pct=0.5)
        result = db_tools.vendor_cost_disruption_impact(db_session, v)
        assert result["multiplier"] == 1.0

    def test_resolved_disruption_ignored(self, db_session):
        v = make_vendor(db_session, origin_country=None)
        route = make_route(db_session, origin_country="United States")
        make_disruption(
            db_session, route=route, category=DisruptionCategory.tariff,
            cost_impact_pct=0.3, status=DisruptionStatus.resolved,
        )
        result = db_tools.vendor_cost_disruption_impact(db_session, v)
        assert result["multiplier"] == 1.0

    def test_multiple_concurrent_disruptions_stack_additively(self, db_session):
        v = make_vendor(db_session, origin_country=None)
        route = make_route(db_session, origin_country="United States")
        make_disruption(db_session, route=route, category=DisruptionCategory.tariff, cost_impact_pct=0.1)
        make_disruption(db_session, route=route, category=DisruptionCategory.customs_fee, cost_impact_pct=0.05)
        result = db_tools.vendor_cost_disruption_impact(db_session, v)
        assert result["multiplier"] == pytest.approx(1.15)


# ---------------------------------------------------------------------------
# Procurement helpers
# ---------------------------------------------------------------------------

class TestProcurementHelpers:
    def test_create_draft_purchase_order_computes_total_and_status(self, db_session):
        vendor = make_vendor(db_session)
        p = make_product(db_session)
        run = make_agent_run(db_session)
        lines = [{"product_id": p.id, "qty": 10, "unit_cost": 5.0}]
        po = db_tools.create_draft_purchase_order(
            db_session, run.id, vendor.id, lines, date.today() + timedelta(days=7)
        )
        assert po.status == POStatus.pending_approval
        assert po.total_amount == 50.0
        assert len(po.lines) == 1

    def test_auto_approve_po_sets_approved(self, db_session):
        vendor = make_vendor(db_session)
        po = make_purchase_order(db_session, vendor, status=POStatus.pending_approval)
        db_tools.auto_approve_po(db_session, po.id)
        db_session.refresh(po)
        assert po.status == POStatus.approved

    def test_set_po_status(self, db_session):
        vendor = make_vendor(db_session)
        po = make_purchase_order(db_session, vendor, status=POStatus.draft)
        db_tools.set_po_status(db_session, po.id, POStatus.rejected)
        db_session.refresh(po)
        assert po.status == POStatus.rejected

    def test_create_and_resolve_approval_request(self, db_session):
        run = make_agent_run(db_session)
        req = db_tools.create_approval_request(
            db_session, run.id, "procurement", "review_purchase_orders", "desc", {"drafts": []}
        )
        assert req.status == ApprovalStatus.pending

        resolved = db_tools.resolve_approval(db_session, req.id, approved=True, decided_by="ron")
        assert resolved.status == ApprovalStatus.approved
        assert resolved.decided_by == "ron"
        assert resolved.decided_at is not None

    def test_resolve_approval_rejected(self, db_session):
        run = make_agent_run(db_session)
        req = db_tools.create_approval_request(db_session, run.id, "procurement", "x", "d", {})
        resolved = db_tools.resolve_approval(db_session, req.id, approved=False, decided_by="ron")
        assert resolved.status == ApprovalStatus.rejected

    def test_attach_po_to_approval_merges_into_payload(self, db_session):
        run = make_agent_run(db_session)
        req = db_tools.create_approval_request(db_session, run.id, "procurement", "x", "d", {"drafts": []})
        db_tools.attach_po_to_approval(db_session, req.id, po_id=42)
        db_session.refresh(req)
        assert req.payload["purchase_order_id"] == 42
        assert req.payload["drafts"] == []  # original keys preserved

    def test_attach_po_to_approval_missing_request_is_noop(self, db_session):
        db_tools.attach_po_to_approval(db_session, approval_id=99999, po_id=1)  # should not raise


# ---------------------------------------------------------------------------
# Disruptions
# ---------------------------------------------------------------------------

class TestDisruptions:
    def test_active_disruptions_for_route_excludes_resolved(self, db_session):
        route = make_route(db_session)
        make_disruption(db_session, route=route, status=DisruptionStatus.active, title="A")
        make_disruption(db_session, route=route, status=DisruptionStatus.resolved, title="B")
        make_disruption(db_session, route=route, status=DisruptionStatus.monitoring, title="C")

        active = db_tools.active_disruptions_for_route(db_session, route.id)
        titles = {d.title for d in active}
        assert titles == {"A", "C"}

    def test_list_disruptions_active_only_filter(self, db_session):
        make_disruption(db_session, status=DisruptionStatus.active)
        make_disruption(db_session, status=DisruptionStatus.resolved)
        assert len(db_tools.list_disruptions(db_session, active_only=False)) == 2
        assert len(db_tools.list_disruptions(db_session, active_only=True)) == 1

    def test_list_disruptions_category_filter(self, db_session):
        make_disruption(db_session, category=DisruptionCategory.tariff)
        make_disruption(db_session, category=DisruptionCategory.war_conflict)
        result = db_tools.list_disruptions(db_session, category=DisruptionCategory.tariff.value)
        assert len(result) == 1
        assert result[0].category == DisruptionCategory.tariff

    def test_create_disruption_links_routes(self, db_session):
        r1 = make_route(db_session)
        r2 = make_route(db_session)
        event = db_tools.create_disruption(
            db_session,
            {"category": DisruptionCategory.severe_weather, "title": "Storm", "severity": 0.6,
             "cost_impact_pct": 0.1, "delay_impact_days": 2.0, "reliability_impact": 0.02},
            route_ids=[r1.id, r2.id],
        )
        assert set(event.affected_route_ids) == {r1.id, r2.id}

    def test_set_disruption_status_resolved_sets_resolved_at(self, db_session):
        event = make_disruption(db_session, status=DisruptionStatus.active)
        assert event.resolved_at is None
        updated = db_tools.set_disruption_status(db_session, event.id, DisruptionStatus.resolved)
        assert updated.status == DisruptionStatus.resolved
        assert updated.resolved_at is not None

    def test_set_disruption_status_missing_returns_none(self, db_session):
        assert db_tools.set_disruption_status(db_session, 999999, DisruptionStatus.resolved) is None


# ---------------------------------------------------------------------------
# route_candidates_for_destination — the richest scoring logic in the app
# ---------------------------------------------------------------------------

class TestRouteCandidates:
    def test_no_routes_returns_empty(self, db_session):
        assert db_tools.route_candidates_for_destination(db_session, "Nowhere") == []

    def test_filters_by_destination(self, db_session):
        make_route(db_session, destination="Warehouse A")
        make_route(db_session, destination="Warehouse B")
        result = db_tools.route_candidates_for_destination(db_session, "Warehouse A")
        assert len(result) == 1
        assert result[0]["destination"] == "Warehouse A"

    def test_filters_by_origin_region(self, db_session):
        make_route(db_session, destination="DC", origin_region="Asia", origin="Shanghai")
        make_route(db_session, destination="DC", origin_region=None, origin="Columbus")
        result = db_tools.route_candidates_for_destination(db_session, "DC", origin_region="Asia")
        assert len(result) == 1
        assert result[0]["origin"] == "Shanghai"

    def test_sorted_best_first(self, db_session):
        make_route(db_session, destination="DC", carrier="Cheap&Fast", cost=50.0, avg_transit_days=1.0, reliability_score=0.99)
        make_route(db_session, destination="DC", carrier="Slow&Pricey", cost=500.0, avg_transit_days=20.0, reliability_score=0.5)
        candidates = db_tools.route_candidates_for_destination(db_session, "DC")
        assert candidates[0]["carrier"] == "Cheap&Fast"
        assert candidates[0]["composite_score"] >= candidates[1]["composite_score"]

    def test_disruption_raises_effective_cost_and_transit_lowers_reliability(self, db_session):
        route = make_route(
            db_session, destination="DC", cost=100.0, avg_transit_days=5.0, reliability_score=0.9
        )
        make_disruption(
            db_session, route=route, cost_impact_pct=0.2, delay_impact_days=3.0, reliability_impact=0.1,
        )
        [candidate] = db_tools.route_candidates_for_destination(db_session, "DC")
        assert candidate["effective_cost"] == pytest.approx(120.0)
        assert candidate["effective_transit_days"] == pytest.approx(8.0)
        assert candidate["effective_reliability_score"] == pytest.approx(0.8)
        assert len(candidate["active_disruptions"]) == 1

    def test_reliability_floored_at_zero(self, db_session):
        route = make_route(db_session, destination="DC", reliability_score=0.05)
        make_disruption(db_session, route=route, reliability_impact=0.5)
        [candidate] = db_tools.route_candidates_for_destination(db_session, "DC")
        assert candidate["effective_reliability_score"] == 0.0

    def test_baseline_composite_ignores_disruptions_effective_composite_reflects_them(self, db_session):
        # Two routes, identical baseline; disrupt the one that would
        # otherwise win so the "scheduled" (baseline-best) pick differs
        # from the disruption-aware (effective-best) pick.
        good = make_route(
            db_session, destination="DC", carrier="Normally-Best",
            cost=100.0, avg_transit_days=5.0, reliability_score=0.9,
        )
        alt = make_route(
            db_session, destination="DC", carrier="Alternate",
            cost=110.0, avg_transit_days=6.0, reliability_score=0.85,
        )
        make_disruption(db_session, route=good, cost_impact_pct=1.0, delay_impact_days=10.0, reliability_impact=0.5)

        candidates = db_tools.route_candidates_for_destination(db_session, "DC")
        scheduled = max(candidates, key=lambda c: c["baseline_composite_score"])
        best_effective = candidates[0]
        assert scheduled["carrier"] == "Normally-Best"
        assert best_effective["carrier"] == "Alternate"
        assert scheduled["route_id"] != best_effective["route_id"]

    def test_no_spread_in_candidate_set_scores_full_marks(self, db_session):
        # Identical cost/transit across all candidates -> _normalize returns
        # 1.0 for everyone rather than dividing by zero.
        make_route(db_session, destination="DC", cost=100.0, avg_transit_days=5.0, reliability_score=0.9)
        make_route(db_session, destination="DC", cost=100.0, avg_transit_days=5.0, reliability_score=0.9)
        candidates = db_tools.route_candidates_for_destination(db_session, "DC")
        assert candidates[0]["composite_score"] == candidates[1]["composite_score"]


# ---------------------------------------------------------------------------
# create_shipment_for_po / find_delayed_shipments
# ---------------------------------------------------------------------------

class TestShipmentCreation:
    def test_create_shipment_marks_po_sent_and_uses_effective_figures(self, db_session):
        vendor = make_vendor(db_session)
        po = make_purchase_order(db_session, vendor, status=POStatus.approved)
        route_dict = {
            "route_id": 1, "carrier": "X", "origin": "A", "destination": "B",
            "distance_km": 10.0, "cost": 100.0, "avg_transit_days": 4.0,
            "effective_cost": 120.0, "effective_transit_days": 6.0,
        }
        shipment = db_tools.create_shipment_for_po(db_session, po.id, route_dict)
        db_session.refresh(po)
        assert po.status == POStatus.sent
        assert shipment.cost == 120.0
        assert shipment.eta == shipment.ship_date + timedelta(days=6)
        assert shipment.scheduled_route_id == 1  # defaults to the booked route when no scheduled given

    def test_create_shipment_records_distinct_scheduled_route_on_reroute(self, db_session):
        vendor = make_vendor(db_session)
        po = make_purchase_order(db_session, vendor, status=POStatus.approved)
        chosen = {
            "route_id": 2, "carrier": "Alt", "origin": "A", "destination": "B",
            "distance_km": 10.0, "cost": 150.0, "avg_transit_days": 5.0,
            "effective_cost": 150.0, "effective_transit_days": 5.0,
        }
        scheduled = {"route_id": 1}
        shipment = db_tools.create_shipment_for_po(
            db_session, po.id, chosen, scheduled_route=scheduled, reroute_reason="disruption"
        )
        assert shipment.shipping_route_id == 2
        assert shipment.scheduled_route_id == 1
        assert shipment.rerouted is True
        assert shipment.reroute_reason == "disruption"

    def test_find_delayed_shipments_flags_past_eta_and_updates_status(self, db_session):
        vendor = make_vendor(db_session)
        po = make_purchase_order(db_session, vendor)
        make_shipment(
            db_session, purchase_order=po, status=ShipmentStatus.in_transit,
            eta=date.today() - timedelta(days=5), tracking_number="TRACK1",
        )
        make_shipment(
            db_session, purchase_order=po, status=ShipmentStatus.in_transit,
            eta=date.today() + timedelta(days=5), tracking_number="TRACK2",
        )
        issues = db_tools.find_delayed_shipments(db_session)
        assert len(issues) == 1
        assert issues[0]["tracking_number"] == "TRACK1"
        assert issues[0]["days_late"] == 5

        # status actually persisted as delayed
        delayed_ids = {i["shipment_id"] for i in issues}
        from app.models import Shipment
        delayed_shipment = db_session.get(Shipment, next(iter(delayed_ids)))
        assert delayed_shipment.status == ShipmentStatus.delayed

    def test_find_delayed_shipments_ignores_delivered(self, db_session):
        vendor = make_vendor(db_session)
        po = make_purchase_order(db_session, vendor)
        make_shipment(
            db_session, purchase_order=po, status=ShipmentStatus.delivered,
            eta=date.today() - timedelta(days=30),
        )
        assert db_tools.find_delayed_shipments(db_session) == []
