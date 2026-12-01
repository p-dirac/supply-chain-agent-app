"""API-level tests for /api/agents — triggering a full pipeline run and
deciding on a paused approval, end to end through the real LangGraph graph.
As elsewhere, the Ollama/qwen2.5:7b calls are mocked (app.agents.nodes.decide
/narrate/decide_forecast_adjustment) rather than hitting a real model.
"""
import pytest

from app.agents import nodes
from app.models import POStatus, PurchaseOrder

from tests.conftest import (
    make_vendor, make_product, make_warehouse, make_inventory_item,
    make_vendor_product, make_route,
)


@pytest.fixture(autouse=True)
def _mock_llm_and_reasoning_log(monkeypatch):
    monkeypatch.setattr(nodes, "decide", lambda **kw: None)
    monkeypatch.setattr(nodes, "decide_forecast_adjustment", lambda **kw: None)
    monkeypatch.setattr(nodes, "narrate", lambda **kw: "canned narration")
    monkeypatch.setattr("app.agents.reasoning_log.log_final_decision", lambda **kw: None)
    monkeypatch.setattr("app.agents.reasoning_log.log_ai_attempt", lambda **kw: None)


class TestAgentRuns:
    def test_trigger_run_with_no_low_stock_completes_immediately(self, client, db_session):
        wh = make_warehouse(db_session)
        p = make_product(db_session)
        make_inventory_item(db_session, p, wh, qty_on_hand=1000, reorder_point=20)

        resp = client.post("/api/agents/runs", json={"trigger": "manual"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "completed"
        assert body["summary"] == "canned narration"

    def test_trigger_run_below_threshold_auto_completes(self, client, db_session):
        wh = make_warehouse(db_session)
        p = make_product(db_session)
        v = make_vendor(db_session, lead_time_days=5)
        make_vendor_product(db_session, v, p, unit_cost=10.0, lead_time_days=5)
        make_inventory_item(db_session, p, wh, qty_on_hand=5, reorder_point=20, reorder_qty=50)
        make_route(db_session, destination=wh.name, origin_region="North America")

        resp = client.post("/api/agents/runs", json={"trigger": "manual"})
        body = resp.json()
        assert body["status"] == "completed"

    def test_trigger_run_above_threshold_waits_for_approval(self, client, db_session):
        wh = make_warehouse(db_session)
        p = make_product(db_session)
        v = make_vendor(db_session, lead_time_days=5)
        make_vendor_product(db_session, v, p, unit_cost=500.0, lead_time_days=5)
        make_inventory_item(db_session, p, wh, qty_on_hand=5, reorder_point=20, reorder_qty=100)

        resp = client.post("/api/agents/runs", json={"trigger": "manual"})
        body = resp.json()
        assert body["status"] == "waiting_approval"
        assert len(body["approvals"]) == 1
        assert body["approvals"][0]["status"] == "pending"

    def test_trigger_run_scoped_to_product_sets_target_fields(self, client, db_session):
        wh = make_warehouse(db_session)
        p = make_product(db_session, name="Widget X")
        make_inventory_item(db_session, p, wh, qty_on_hand=1, reorder_point=20)

        resp = client.post("/api/agents/runs", json={"trigger": "manual", "product_id": p.id})
        body = resp.json()
        assert body["target_product_id"] == p.id
        assert body["target_product_name"] == "Widget X"

    def test_trigger_run_missing_product_404(self, client):
        resp = client.post("/api/agents/runs", json={"trigger": "manual", "product_id": 999999})
        assert resp.status_code == 404

    def test_list_and_get_run(self, client, db_session):
        wh = make_warehouse(db_session)
        p = make_product(db_session)
        make_inventory_item(db_session, p, wh, qty_on_hand=1000, reorder_point=20)
        created = client.post("/api/agents/runs", json={"trigger": "manual"}).json()

        resp = client.get("/api/agents/runs")
        assert resp.status_code == 200
        assert len(resp.json()) == 1

        resp = client.get(f"/api/agents/runs/{created['id']}")
        assert resp.status_code == 200
        assert resp.json()["id"] == created["id"]

    def test_get_run_404(self, client):
        resp = client.get("/api/agents/runs/99999")
        assert resp.status_code == 404

    def test_approve_pending_po_resumes_and_books_shipment(self, client, db_session):
        wh = make_warehouse(db_session)
        p = make_product(db_session)
        v = make_vendor(db_session, lead_time_days=5)
        make_vendor_product(db_session, v, p, unit_cost=500.0, lead_time_days=5)
        make_inventory_item(db_session, p, wh, qty_on_hand=5, reorder_point=20, reorder_qty=100)
        make_route(db_session, destination=wh.name, origin_region="North America")

        run = client.post("/api/agents/runs", json={"trigger": "manual"}).json()
        [approval] = run["approvals"]
        assert approval["status"] == "pending"

        resp = client.post(
            f"/api/agents/approvals/{approval['id']}/decision",
            json={"approve": True, "decided_by": "ron"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "completed"

        po = db_session.query(PurchaseOrder).filter_by(vendor_id=v.id).one()
        assert po.status == POStatus.sent  # moved from approved -> sent once shipped

    def test_reject_pending_po_completes_without_shipment(self, client, db_session):
        wh = make_warehouse(db_session)
        p = make_product(db_session)
        v = make_vendor(db_session, lead_time_days=5)
        make_vendor_product(db_session, v, p, unit_cost=500.0, lead_time_days=5)
        make_inventory_item(db_session, p, wh, qty_on_hand=5, reorder_point=20, reorder_qty=100)

        run = client.post("/api/agents/runs", json={"trigger": "manual"}).json()
        [approval] = run["approvals"]

        resp = client.post(
            f"/api/agents/approvals/{approval['id']}/decision",
            json={"approve": False, "decided_by": "ron"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "completed"

        from app.models import PurchaseOrder
        po = db_session.query(PurchaseOrder).filter_by(vendor_id=v.id).one()
        assert po.status == POStatus.rejected

    def test_decide_approval_404_for_missing_approval(self, client):
        resp = client.post("/api/agents/approvals/99999/decision", json={"approve": True})
        assert resp.status_code == 404

    def test_decide_approval_already_decided_400(self, client, db_session):
        wh = make_warehouse(db_session)
        p = make_product(db_session)
        v = make_vendor(db_session, lead_time_days=5)
        make_vendor_product(db_session, v, p, unit_cost=500.0, lead_time_days=5)
        make_inventory_item(db_session, p, wh, qty_on_hand=5, reorder_point=20, reorder_qty=100)

        run = client.post("/api/agents/runs", json={"trigger": "manual"}).json()
        [approval] = run["approvals"]
        client.post(f"/api/agents/approvals/{approval['id']}/decision", json={"approve": True})

        resp = client.post(f"/api/agents/approvals/{approval['id']}/decision", json={"approve": True})
        assert resp.status_code == 400

    def test_pending_approvals_listing(self, client, db_session):
        wh = make_warehouse(db_session)
        p = make_product(db_session)
        v = make_vendor(db_session, lead_time_days=5)
        make_vendor_product(db_session, v, p, unit_cost=500.0, lead_time_days=5)
        make_inventory_item(db_session, p, wh, qty_on_hand=5, reorder_point=20, reorder_qty=100)

        client.post("/api/agents/runs", json={"trigger": "manual"})
        resp = client.get("/api/agents/approvals/pending")
        assert resp.status_code == 200
        assert len(resp.json()) == 1
