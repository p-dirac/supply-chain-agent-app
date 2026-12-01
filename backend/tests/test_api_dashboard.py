from app.models import POStatus, ShipmentStatus, ApprovalStatus

from tests.conftest import (
    make_vendor, make_product, make_warehouse, make_inventory_item,
    make_vendor_product, make_purchase_order, make_shipment, make_route,
    make_agent_run,
)
from app.agents import db_tools


class TestDashboardRoutes:
    def test_catalog_stats_counts(self, client, db_session):
        v = make_vendor(db_session)
        p = make_product(db_session)
        wh = make_warehouse(db_session)
        make_vendor_product(db_session, v, p)
        make_route(db_session)

        resp = client.get("/api/dashboard/catalog-stats")
        assert resp.status_code == 200
        body = resp.json()
        assert body["vendor_count"] == 1
        assert body["product_count"] == 1
        assert body["warehouse_count"] == 1
        assert body["vendor_sourcing_option_count"] == 1
        assert body["shipping_route_count"] == 1

    def test_kpis(self, client, db_session):
        wh = make_warehouse(db_session)
        p = make_product(db_session, unit_cost=10.0)
        make_inventory_item(db_session, p, wh, qty_on_hand=5, qty_reserved=0, reorder_point=20)

        v = make_vendor(db_session)
        po_open = make_purchase_order(db_session, v, status=POStatus.approved)
        make_purchase_order(db_session, v, status=POStatus.cancelled)  # not counted as open

        make_shipment(db_session, purchase_order=po_open, status=ShipmentStatus.in_transit)
        make_shipment(db_session, purchase_order=po_open, status=ShipmentStatus.delayed)

        run = make_agent_run(db_session)
        db_tools.create_approval_request(db_session, run.id, "procurement", "x", "d", {})

        resp = client.get("/api/dashboard/kpis")
        assert resp.status_code == 200
        body = resp.json()
        assert body["total_skus"] == 1
        assert body["low_stock_count"] == 1
        assert body["open_purchase_orders"] == 1
        assert body["pending_approvals"] == 1
        assert body["shipments_in_transit"] == 1
        assert body["shipments_delayed"] == 1
        assert body["inventory_value"] == 50.0
