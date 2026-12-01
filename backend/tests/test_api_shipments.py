from datetime import date, timedelta

from app.models import ShipmentStatus

from tests.conftest import make_vendor, make_purchase_order, make_shipment, make_route, make_disruption


class TestShipmentRoutes:
    def test_list_shipments(self, client, db_session):
        v = make_vendor(db_session)
        po = make_purchase_order(db_session, v)
        make_shipment(db_session, purchase_order=po)
        resp = client.get("/api/shipments")
        assert resp.status_code == 200
        assert len(resp.json()) == 1

    def test_list_shipments_filters_by_status(self, client, db_session):
        v = make_vendor(db_session)
        po = make_purchase_order(db_session, v)
        make_shipment(db_session, purchase_order=po, status=ShipmentStatus.delivered)
        make_shipment(db_session, purchase_order=po, status=ShipmentStatus.pending)
        resp = client.get("/api/shipments", params={"status": "delivered"})
        assert len(resp.json()) == 1

    def test_create_shipment(self, client):
        resp = client.post(
            "/api/shipments",
            json={"carrier": "FastFreight", "origin": "A", "destination": "B"},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "pending"

    def test_update_shipment_status_and_delivered_date(self, client, db_session):
        v = make_vendor(db_session)
        po = make_purchase_order(db_session, v)
        shipment = make_shipment(db_session, purchase_order=po)
        resp = client.patch(
            f"/api/shipments/{shipment.id}/status",
            json={"status": "delivered", "delivered_date": str(date.today())},
        )
        assert resp.status_code == 200
        assert resp.json()["status"] == "delivered"
        assert resp.json()["delivered_date"] == str(date.today())

    def test_update_shipment_status_404(self, client):
        resp = client.patch("/api/shipments/99999/status", json={"status": "delivered"})
        assert resp.status_code == 404

    def test_list_and_create_routes(self, client):
        resp = client.post(
            "/api/shipments/routes",
            json={
                "origin": "Shanghai", "origin_country": "China", "origin_region": "Asia",
                "destination": "West Coast Hub", "carrier": "Pacific Line", "mode": "ocean",
                "distance_km": 10000.0, "cost": 2000.0, "avg_transit_days": 20.0,
            },
        )
        assert resp.status_code == 200

        resp = client.get("/api/shipments/routes", params={"destination": "West Coast Hub"})
        assert len(resp.json()) == 1

        resp = client.get("/api/shipments/routes", params={"origin_region": "Asia"})
        assert len(resp.json()) == 1

    def test_get_route_404(self, client):
        resp = client.get("/api/shipments/routes/99999")
        assert resp.status_code == 404

    def test_scored_routes_endpoint_route_declared_before_id_route(self, client, db_session):
        """Regression check for the FastAPI path-declaration-order footgun
        called out in shipments.py: /routes/scored must not be swallowed by
        /routes/{route_id}."""
        make_route(db_session, destination="DC")
        resp = client.get("/api/shipments/routes/scored", params={"destination": "DC"})
        assert resp.status_code == 200
        assert isinstance(resp.json(), list)
        assert len(resp.json()) == 1

    def test_scored_routes_reflects_active_disruption(self, client, db_session):
        route = make_route(db_session, destination="DC", cost=100.0)
        make_disruption(db_session, route=route, cost_impact_pct=0.5)
        resp = client.get("/api/shipments/routes/scored", params={"destination": "DC"})
        [candidate] = resp.json()
        assert candidate["effective_cost"] == 150.0
        assert len(candidate["active_disruptions"]) == 1
