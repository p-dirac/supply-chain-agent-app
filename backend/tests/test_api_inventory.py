from tests.conftest import make_vendor, make_product, make_warehouse, make_inventory_item, make_vendor_product


class TestInventoryRoutes:
    def test_list_warehouses(self, client, db_session):
        make_warehouse(db_session, name="DC1")
        resp = client.get("/api/inventory/warehouses")
        assert resp.status_code == 200
        assert resp.json()[0]["name"] == "DC1"

    def test_list_items_includes_nested_product(self, client, db_session):
        wh = make_warehouse(db_session)
        p = make_product(db_session, name="Bolt")
        make_inventory_item(db_session, p, wh, qty_on_hand=100)
        resp = client.get("/api/inventory/items")
        assert resp.status_code == 200
        [item] = resp.json()
        assert item["product"]["name"] == "Bolt"

    def test_list_items_low_stock_only_filter(self, client, db_session):
        wh = make_warehouse(db_session)
        p1 = make_product(db_session)
        p2 = make_product(db_session)
        make_inventory_item(db_session, p1, wh, qty_on_hand=1, reorder_point=20)
        make_inventory_item(db_session, p2, wh, qty_on_hand=1000, reorder_point=20)

        resp = client.get("/api/inventory/items", params={"low_stock_only": True})
        assert len(resp.json()) == 1
        assert resp.json()[0]["product_id"] == p1.id

    def test_list_and_create_vendors(self, client):
        resp = client.post("/api/inventory/vendors", json={"name": "New Vendor", "lead_time_days": 10})
        assert resp.status_code == 200
        body = resp.json()
        assert body["name"] == "New Vendor"
        assert body["lead_time_days"] == 10

        resp = client.get("/api/inventory/vendors")
        assert len(resp.json()) == 1

    def test_create_and_list_vendor_products(self, client, db_session):
        v = make_vendor(db_session)
        p = make_product(db_session)
        resp = client.post(
            "/api/inventory/vendor-products",
            json={"vendor_id": v.id, "product_id": p.id, "unit_cost": 12.5, "lead_time_days": 4, "min_order_qty": 2},
        )
        assert resp.status_code == 200
        assert resp.json()["unit_cost"] == 12.5

        resp = client.get("/api/inventory/vendor-products", params={"product_id": p.id})
        assert len(resp.json()) == 1

    def test_scored_vendor_options_404_for_missing_product(self, client):
        resp = client.get("/api/inventory/products/99999/vendor-options")
        assert resp.status_code == 404

    def test_scored_vendor_options_returns_ranked_candidates(self, client, db_session):
        p = make_product(db_session)
        v1 = make_vendor(db_session, name="Cheap", reliability_score=0.9)
        v2 = make_vendor(db_session, name="Pricey", reliability_score=0.9)
        make_vendor_product(db_session, v1, p, unit_cost=5.0, lead_time_days=5)
        make_vendor_product(db_session, v2, p, unit_cost=50.0, lead_time_days=5)

        resp = client.get(f"/api/inventory/products/{p.id}/vendor-options")
        assert resp.status_code == 200
        data = resp.json()
        assert data[0]["vendor_name"] == "Cheap"
