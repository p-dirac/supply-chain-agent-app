"""Unit tests for app/agents/nodes.py — the LangGraph pipeline nodes.

LLM calls are mocked at the point nodes.py imports them
(app.agents.nodes.narrate / decide / decide_forecast_adjustment) rather than
hitting a real Ollama instance, per project convention. Each node opens its
own `SessionLocal()` internally; since conftest.py points `DATABASE_URL` at
the test SQLite file before import, that's the same database the `db_session`
fixture talks to, so no monkeypatching of the session factory is needed.
"""
from datetime import date, timedelta

import pytest

from app.agents import nodes
from app.models import (
    POStatus, ShipmentStatus, AgentMessage, PurchaseOrder, Shipment,
    ApprovalRequest, AgentRun,
)

from tests.conftest import (
    make_vendor, make_product, make_warehouse, make_inventory_item,
    make_vendor_product, make_demand_records, make_route, make_disruption,
    make_agent_run,
)


@pytest.fixture(autouse=True)
def _silence_reasoning_log(monkeypatch):
    """The reasoning-trail file logger is incidental to these tests —
    patch it out so tests don't depend on filesystem logging behavior."""
    monkeypatch.setattr("app.agents.reasoning_log.log_final_decision", lambda **kw: None)
    monkeypatch.setattr("app.agents.reasoning_log.log_ai_attempt", lambda **kw: None)


@pytest.fixture
def no_ai(monkeypatch):
    """Force every AI-assist path to behave as if the model were
    unreachable (decide()/decide_forecast_adjustment() return None), so
    nodes fall back to deterministic behavior. narrate() still returns a
    canned string (it never returns None)."""
    monkeypatch.setattr(nodes, "decide", lambda **kw: None)
    monkeypatch.setattr(nodes, "decide_forecast_adjustment", lambda **kw: None)
    monkeypatch.setattr(nodes, "narrate", lambda **kw: "canned narration")


def _messages_for(db, run_id, agent_name=None):
    q = db.query(AgentMessage).filter(AgentMessage.run_id == run_id)
    if agent_name:
        q = q.filter(AgentMessage.agent_name == agent_name)
    return q.all()


# ---------------------------------------------------------------------------
# forecasting_node
# ---------------------------------------------------------------------------

class TestForecastingNode:
    def test_no_low_stock_items_short_circuits(self, db_session, no_ai):
        run = make_agent_run(db_session)
        wh = make_warehouse(db_session)
        p = make_product(db_session)
        make_inventory_item(db_session, p, wh, qty_on_hand=1000, reorder_point=20)

        result = nodes.forecasting_node({"run_id": run.id})
        assert result["low_stock_items"] == []
        assert result["forecasts"] == []
        msgs = _messages_for(db_session, run.id, "forecasting")
        assert any("No items are currently low on stock" in m.content for m in msgs)

    def test_item_with_no_demand_history_uses_deterministic_fallback(self, db_session, no_ai):
        run = make_agent_run(db_session)
        wh = make_warehouse(db_session)
        p = make_product(db_session)
        make_inventory_item(db_session, p, wh, qty_on_hand=5, reorder_point=20)

        result = nodes.forecasting_node({"run_id": run.id})
        assert len(result["forecasts"]) == 1
        f = result["forecasts"][0]
        assert f["ai_adjusted"] is False
        assert f["method"] == "weighted_moving_average_90d"

    def test_item_with_history_tries_ai_adjustment_and_falls_back_when_unavailable(self, db_session, no_ai):
        run = make_agent_run(db_session)
        wh = make_warehouse(db_session)
        p = make_product(db_session)
        make_inventory_item(db_session, p, wh, qty_on_hand=5, reorder_point=20)
        make_demand_records(db_session, p, wh, qtys=[5] * 40, start=date.today() - timedelta(days=40))

        result = nodes.forecasting_node({"run_id": run.id})
        [f] = result["forecasts"]
        assert f["ai_adjusted"] is False  # decide_forecast_adjustment mocked to None

    def test_ai_adjustment_used_when_available(self, db_session, monkeypatch):
        monkeypatch.setattr(nodes, "narrate", lambda **kw: "narration")
        monkeypatch.setattr(
            nodes, "decide_forecast_adjustment",
            lambda **kw: {"predicted_qty": 123.4, "confidence": 0.77, "rationale": "trending up"},
        )
        run = make_agent_run(db_session)
        wh = make_warehouse(db_session)
        p = make_product(db_session)
        make_inventory_item(db_session, p, wh, qty_on_hand=5, reorder_point=20)
        make_demand_records(db_session, p, wh, qtys=[5] * 40, start=date.today() - timedelta(days=40))

        result = nodes.forecasting_node({"run_id": run.id})
        [f] = result["forecasts"]
        assert f["ai_adjusted"] is True
        assert f["predicted_qty"] == 123.4
        assert f["method"] == "llm_adjusted_weighted_moving_average_90d"

    def test_scoped_to_target_product_id(self, db_session, no_ai):
        run = make_agent_run(db_session)
        wh = make_warehouse(db_session)
        p1 = make_product(db_session)
        p2 = make_product(db_session)
        make_inventory_item(db_session, p1, wh, qty_on_hand=1, reorder_point=20)
        make_inventory_item(db_session, p2, wh, qty_on_hand=1, reorder_point=20)

        result = nodes.forecasting_node({"run_id": run.id, "target_product_id": p1.id})
        assert len(result["low_stock_items"]) == 1
        assert result["low_stock_items"][0]["product_id"] == p1.id


# ---------------------------------------------------------------------------
# supplier_scoring_node
# ---------------------------------------------------------------------------

class TestSupplierScoringNode:
    def test_no_low_stock_items_returns_empty_assignments(self, db_session, no_ai):
        result = nodes.supplier_scoring_node({"run_id": 1, "low_stock_items": []})
        assert result == {"vendor_assignments": {}}

    def test_single_candidate_skips_ai_call_uses_deterministic(self, db_session, monkeypatch):
        decide_calls = []
        monkeypatch.setattr(nodes, "decide", lambda **kw: decide_calls.append(kw) or None)
        monkeypatch.setattr(nodes, "narrate", lambda **kw: "summary")

        run = make_agent_run(db_session)
        wh = make_warehouse(db_session)
        p = make_product(db_session)
        v = make_vendor(db_session)
        make_vendor_product(db_session, v, p, unit_cost=10.0, lead_time_days=5)
        low_stock = [{
            "inventory_item_id": 1, "product_id": p.id, "sku": p.sku, "product_name": p.name,
            "warehouse_id": wh.id, "qty_available": 1, "reorder_point": 20, "reorder_qty": 100,
            "preferred_vendor_id": None, "unit_cost": 10.0,
        }]
        result = nodes.supplier_scoring_node({"run_id": run.id, "low_stock_items": low_stock})
        assert decide_calls == []  # len(candidates) == 1 -> never asks the model
        assignment = result["vendor_assignments"][p.id]
        assert assignment["vendor_id"] == v.id
        assert assignment["ai_chosen"] is False

    def test_multiple_candidates_ai_chooses_non_default_vendor(self, db_session, monkeypatch):
        run = make_agent_run(db_session)
        wh = make_warehouse(db_session)
        p = make_product(db_session)
        cheap = make_vendor(db_session, name="Cheap", reliability_score=0.7)
        premium = make_vendor(db_session, name="Premium", reliability_score=0.99)
        make_vendor_product(db_session, cheap, p, unit_cost=5.0, lead_time_days=10)
        vp_premium = make_vendor_product(db_session, premium, p, unit_cost=50.0, lead_time_days=2)

        monkeypatch.setattr(nodes, "narrate", lambda **kw: "summary")
        monkeypatch.setattr(
            nodes, "decide",
            lambda **kw: {"choice_id": vp_premium.id, "rationale": "reliability matters more here"},
        )

        low_stock = [{
            "inventory_item_id": 1, "product_id": p.id, "sku": p.sku, "product_name": p.name,
            "warehouse_id": wh.id, "qty_available": 1, "reorder_point": 20, "reorder_qty": 100,
            "preferred_vendor_id": None, "unit_cost": 10.0,
        }]
        result = nodes.supplier_scoring_node({"run_id": run.id, "low_stock_items": low_stock})
        assignment = result["vendor_assignments"][p.id]
        assert assignment["vendor_id"] == premium.id
        assert assignment["ai_chosen"] is True
        assert assignment["rationale"] == "reliability matters more here"

    def test_unsourced_items_are_skipped_and_noted_in_summary(self, db_session, no_ai):
        run = make_agent_run(db_session)
        wh = make_warehouse(db_session)
        p = make_product(db_session)  # no VendorProduct at all
        low_stock = [{
            "inventory_item_id": 1, "product_id": p.id, "sku": p.sku, "product_name": p.name,
            "warehouse_id": wh.id, "qty_available": 1, "reorder_point": 20, "reorder_qty": 100,
            "preferred_vendor_id": None, "unit_cost": 10.0,
        }]
        result = nodes.supplier_scoring_node({"run_id": run.id, "low_stock_items": low_stock})
        assert result["vendor_assignments"] == {}
        msgs = _messages_for(db_session, run.id, "supplier_scoring")
        assert any(p.sku in m.content for m in msgs)

    def test_single_assignment_caches_vendor_name_on_run(self, db_session, no_ai):
        run = make_agent_run(db_session)
        wh = make_warehouse(db_session)
        p = make_product(db_session)
        v = make_vendor(db_session, name="OnlyVendor")
        make_vendor_product(db_session, v, p)
        low_stock = [{
            "inventory_item_id": 1, "product_id": p.id, "sku": p.sku, "product_name": p.name,
            "warehouse_id": wh.id, "qty_available": 1, "reorder_point": 20, "reorder_qty": 100,
            "preferred_vendor_id": None, "unit_cost": 10.0,
        }]
        nodes.supplier_scoring_node({"run_id": run.id, "low_stock_items": low_stock})
        db_session.refresh(run)
        assert run.vendor_name == "OnlyVendor"


# ---------------------------------------------------------------------------
# procurement_node
# ---------------------------------------------------------------------------
# These exercise procurement_node through the compiled LangGraph so the
# interrupt()/Command(resume=...) machinery works exactly as runner.py drives
# it in production, rather than calling procurement_node directly (interrupt()
# requires an active graph execution context).

class TestProcurementNodeViaGraph:
    def _run_graph(self, monkeypatch, run_id, initial_state):
        import app.agents.graph as graph_mod
        graph_mod.get_graph.cache_clear()
        graph = graph_mod.get_graph()
        config = {"configurable": {"thread_id": str(run_id)}}
        result = graph.invoke(initial_state, config=config)
        return graph, config, result

    def test_auto_approved_po_commits_without_interrupt(self, db_session, no_ai, monkeypatch):
        run = make_agent_run(db_session)
        wh = make_warehouse(db_session)
        p = make_product(db_session)
        v = make_vendor(db_session, lead_time_days=5)
        make_vendor_product(db_session, v, p, unit_cost=10.0, lead_time_days=5)
        make_inventory_item(db_session, p, wh, qty_on_hand=5, reorder_point=20, reorder_qty=50)
        make_route(db_session, destination=wh.name, origin_region=None)

        graph, config, result = self._run_graph(
            monkeypatch, run.id,
            {"run_id": run.id, "goal": "g", "trigger": "manual", "target_product_id": None},
        )
        state = graph.get_state(config)
        assert state.next == ()  # pipeline ran to completion, no pending interrupt

        po = db_session.query(PurchaseOrder).filter(PurchaseOrder.vendor_id == v.id).one()
        assert po.status == POStatus.approved
        assert po.total_amount <= 5000  # under default auto_approve_below

    def test_over_threshold_po_pauses_with_interrupt(self, db_session, no_ai, monkeypatch):
        run = make_agent_run(db_session)
        wh = make_warehouse(db_session)
        p = make_product(db_session)
        v = make_vendor(db_session, lead_time_days=5)
        # Expensive unit cost * large reorder qty -> total well above the
        # $5000 default auto-approve threshold.
        make_vendor_product(db_session, v, p, unit_cost=500.0, lead_time_days=5)
        make_inventory_item(db_session, p, wh, qty_on_hand=5, reorder_point=20, reorder_qty=100)

        graph, config, result = self._run_graph(
            monkeypatch, run.id,
            {"run_id": run.id, "goal": "g", "trigger": "manual", "target_product_id": None},
        )
        state = graph.get_state(config)
        assert state.next != ()  # paused, waiting on human approval

        pending = [i for task in state.tasks for i in task.interrupts]
        assert len(pending) == 1
        payload = pending[0].value
        assert payload["action_type"] == "review_purchase_orders"
        assert len(payload["drafts"]) == 1
        assert payload["drafts"][0]["vendor_id"] == v.id

        # No PO should exist yet — commit only happens once decisions are known.
        assert db_session.query(PurchaseOrder).count() == 0

    def test_resume_with_approval_commits_po_as_approved(self, db_session, no_ai, monkeypatch):
        from langgraph.types import Command

        run = make_agent_run(db_session)
        wh = make_warehouse(db_session)
        p = make_product(db_session)
        v = make_vendor(db_session, lead_time_days=5)
        make_vendor_product(db_session, v, p, unit_cost=500.0, lead_time_days=5)
        make_inventory_item(db_session, p, wh, qty_on_hand=5, reorder_point=20, reorder_qty=100)
        make_route(db_session, destination=wh.name, origin_region=None)

        graph, config, _ = self._run_graph(
            monkeypatch, run.id,
            {"run_id": run.id, "goal": "g", "trigger": "manual", "target_product_id": None},
        )
        graph.invoke(
            Command(resume={"decisions": {v.id: True}, "decided_by": "ron", "approval_id": None}),
            config=config,
        )
        po = db_session.query(PurchaseOrder).filter(PurchaseOrder.vendor_id == v.id).one()
        assert po.status == POStatus.approved

    def test_resume_with_rejection_commits_po_as_rejected(self, db_session, no_ai, monkeypatch):
        from langgraph.types import Command

        run = make_agent_run(db_session)
        wh = make_warehouse(db_session)
        p = make_product(db_session)
        v = make_vendor(db_session, lead_time_days=5)
        make_vendor_product(db_session, v, p, unit_cost=500.0, lead_time_days=5)
        make_inventory_item(db_session, p, wh, qty_on_hand=5, reorder_point=20, reorder_qty=100)

        graph, config, _ = self._run_graph(
            monkeypatch, run.id,
            {"run_id": run.id, "goal": "g", "trigger": "manual", "target_product_id": None},
        )
        graph.invoke(
            Command(resume={"decisions": {v.id: False}, "decided_by": "ron", "approval_id": None}),
            config=config,
        )
        po = db_session.query(PurchaseOrder).filter(PurchaseOrder.vendor_id == v.id).one()
        assert po.status == POStatus.rejected

    def test_no_low_stock_items_logs_and_skips(self, db_session, no_ai, monkeypatch):
        run = make_agent_run(db_session)
        graph, config, result = self._run_graph(
            monkeypatch, run.id,
            {"run_id": run.id, "goal": "g", "trigger": "manual", "target_product_id": None},
        )
        msgs = _messages_for(db_session, run.id, "procurement")
        assert any("Nothing to reorder" in m.content for m in msgs)
        assert db_session.query(PurchaseOrder).count() == 0


# ---------------------------------------------------------------------------
# logistics_node
# ---------------------------------------------------------------------------

class TestLogisticsNode:
    def _approved_po(self, db_session, vendor):
        from tests.conftest import make_purchase_order
        return make_purchase_order(db_session, vendor, status=POStatus.approved)

    def test_no_candidate_routes_logs_and_skips(self, db_session, no_ai):
        run = make_agent_run(db_session)
        wh = make_warehouse(db_session)
        v = make_vendor(db_session)
        po = self._approved_po(db_session, v)

        po_actions = [{
            "vendor_id": v.id, "vendor_name": v.name, "lines": [],
            "total_amount": 100.0, "expected_date": date.today().isoformat(),
            "destination_warehouse_id": wh.id, "auto_approved": True,
            "purchase_order_id": po.id, "approval_id": None,
        }]
        result = nodes.logistics_node({"run_id": run.id, "po_actions": po_actions})
        assert result["shipment_actions"] == []
        msgs = _messages_for(db_session, run.id, "logistics")
        assert any("No candidate shipping routes on file" in m.content for m in msgs)

    def test_books_shipment_on_deterministic_best_route(self, db_session, no_ai):
        run = make_agent_run(db_session)
        wh = make_warehouse(db_session)
        v = make_vendor(db_session, origin_region=None)
        po = self._approved_po(db_session, v)
        make_route(db_session, destination=wh.name, origin_region="North America", carrier="Best", cost=50.0, avg_transit_days=2.0, reliability_score=0.99)
        make_route(db_session, destination=wh.name, origin_region="North America", carrier="Worse", cost=500.0, avg_transit_days=20.0, reliability_score=0.5)

        po_actions = [{
            "vendor_id": v.id, "vendor_name": v.name, "lines": [],
            "total_amount": 100.0, "expected_date": date.today().isoformat(),
            "destination_warehouse_id": wh.id, "auto_approved": True,
            "purchase_order_id": po.id, "approval_id": None,
        }]
        result = nodes.logistics_node({"run_id": run.id, "po_actions": po_actions})
        [action] = result["shipment_actions"]
        assert action["carrier"] == "Best"
        assert action["ai_chosen"] is False
        assert action["rerouted"] is False

        shipment = db_session.get(Shipment, action["shipment_id"])
        assert shipment.purchase_order_id == po.id

    def test_ai_chooses_alternate_route(self, db_session, monkeypatch):
        monkeypatch.setattr(nodes, "narrate", lambda **kw: "narration")
        run = make_agent_run(db_session)
        wh = make_warehouse(db_session)
        v = make_vendor(db_session, origin_region=None)
        po = self._approved_po(db_session, v)
        best = make_route(db_session, destination=wh.name, origin_region="North America", carrier="Best", cost=50.0, avg_transit_days=2.0, reliability_score=0.99)
        alt = make_route(db_session, destination=wh.name, origin_region="North America", carrier="Alt", cost=60.0, avg_transit_days=3.0, reliability_score=0.9)

        monkeypatch.setattr(
            nodes, "decide",
            lambda **kw: {"choice_id": alt.id, "rationale": "diversify carriers"},
        )
        po_actions = [{
            "vendor_id": v.id, "vendor_name": v.name, "lines": [],
            "total_amount": 100.0, "expected_date": date.today().isoformat(),
            "destination_warehouse_id": wh.id, "auto_approved": True,
            "purchase_order_id": po.id, "approval_id": None,
        }]
        result = nodes.logistics_node({"run_id": run.id, "po_actions": po_actions})
        [action] = result["shipment_actions"]
        assert action["carrier"] == "Alt"
        assert action["ai_chosen"] is True
        assert action["rerouted"] is True  # alt differs from the baseline-best (Best)

    def test_skips_po_whose_status_is_not_approved(self, db_session, no_ai):
        run = make_agent_run(db_session)
        wh = make_warehouse(db_session)
        v = make_vendor(db_session)
        from tests.conftest import make_purchase_order
        po = make_purchase_order(db_session, v, status=POStatus.rejected)
        make_route(db_session, destination=wh.name)

        po_actions = [{
            "vendor_id": v.id, "vendor_name": v.name, "lines": [],
            "total_amount": 100.0, "expected_date": date.today().isoformat(),
            "destination_warehouse_id": wh.id, "auto_approved": False,
            "purchase_order_id": po.id, "approval_id": 1,
        }]
        result = nodes.logistics_node({"run_id": run.id, "po_actions": po_actions})
        assert result["shipment_actions"] == []

    def test_flags_delayed_shipments(self, db_session, no_ai):
        from tests.conftest import make_purchase_order, make_shipment
        run = make_agent_run(db_session)
        v = make_vendor(db_session)
        po = make_purchase_order(db_session, v)
        make_shipment(
            db_session, purchase_order=po, status=ShipmentStatus.in_transit,
            eta=date.today() - timedelta(days=2), tracking_number="LATE1",
        )
        result = nodes.logistics_node({"run_id": run.id, "po_actions": []})
        assert len(result["shipment_issues"]) == 1
        assert result["shipment_issues"][0]["tracking_number"] == "LATE1"


# ---------------------------------------------------------------------------
# supervisor_node
# ---------------------------------------------------------------------------

class TestSupervisorNode:
    def test_writes_summary_message_and_returns_it(self, db_session, monkeypatch):
        monkeypatch.setattr(nodes, "narrate", lambda **kw: "Executive summary text.")
        run = make_agent_run(db_session)
        state = {
            "run_id": run.id,
            "low_stock_items": [1, 2],
            "po_actions": [{"auto_approved": True, "total_amount": 100.0}],
            "shipment_issues": [],
            "shipment_actions": [],
            "forecasts": [],
        }
        result = nodes.supervisor_node(state)
        assert result["summary"] == "Executive summary text."
        msgs = _messages_for(db_session, run.id, "supervisor")
        assert any(m.content == "Executive summary text." for m in msgs)
