from datetime import date, timedelta

from app.models import POStatus

from tests.conftest import make_vendor, make_product, make_purchase_order


class TestProcurementRoutes:
    def test_list_purchase_orders(self, client, db_session):
        v = make_vendor(db_session)
        make_purchase_order(db_session, v)
        resp = client.get("/api/procurement/purchase-orders")
        assert resp.status_code == 200
        assert len(resp.json()) == 1

    def test_list_filters_by_status(self, client, db_session):
        v = make_vendor(db_session)
        make_purchase_order(db_session, v, status=POStatus.draft)
        make_purchase_order(db_session, v, status=POStatus.approved)
        resp = client.get("/api/procurement/purchase-orders", params={"status": "draft"})
        assert len(resp.json()) == 1
        assert resp.json()[0]["status"] == "draft"

    def test_create_purchase_order_computes_total_from_product_cost_when_unit_cost_omitted(self, client, db_session):
        v = make_vendor(db_session)
        p = make_product(db_session, unit_cost=7.5)
        resp = client.post(
            "/api/procurement/purchase-orders",
            json={"vendor_id": v.id, "lines": [{"product_id": p.id, "qty": 4}]},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["total_amount"] == 30.0
        assert body["status"] == "draft"
        assert body["created_by"] == "user"

    def test_create_purchase_order_honors_explicit_unit_cost_override(self, client, db_session):
        v = make_vendor(db_session)
        p = make_product(db_session, unit_cost=7.5)
        resp = client.post(
            "/api/procurement/purchase-orders",
            json={"vendor_id": v.id, "lines": [{"product_id": p.id, "qty": 2, "unit_cost": 100.0}]},
        )
        assert resp.json()["total_amount"] == 200.0

    def test_update_po_status(self, client, db_session):
        v = make_vendor(db_session)
        po = make_purchase_order(db_session, v, status=POStatus.draft)
        resp = client.patch(f"/api/procurement/purchase-orders/{po.id}/status", json={"status": "approved"})
        assert resp.status_code == 200
        assert resp.json()["status"] == "approved"

    def test_update_po_status_404(self, client):
        resp = client.patch("/api/procurement/purchase-orders/99999/status", json={"status": "approved"})
        assert resp.status_code == 404

    def test_update_po_status_invalid_value(self, client, db_session):
        v = make_vendor(db_session)
        po = make_purchase_order(db_session, v)
        resp = client.patch(f"/api/procurement/purchase-orders/{po.id}/status", json={"status": "not_a_status"})
        assert resp.status_code == 400
