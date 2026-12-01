from app.models import DisruptionStatus, DisruptionCategory

from tests.conftest import make_route, make_disruption


class TestDisruptionRoutes:
    def test_list_disruptions(self, client, db_session):
        make_disruption(db_session)
        resp = client.get("/api/disruptions")
        assert resp.status_code == 200
        assert len(resp.json()) == 1

    def test_list_active_only(self, client, db_session):
        make_disruption(db_session, status=DisruptionStatus.active)
        make_disruption(db_session, status=DisruptionStatus.resolved)
        resp = client.get("/api/disruptions", params={"active_only": True})
        assert len(resp.json()) == 1

    def test_get_disruption_404(self, client):
        resp = client.get("/api/disruptions/99999")
        assert resp.status_code == 404

    def test_get_disruption(self, client, db_session):
        d = make_disruption(db_session, title="Named One")
        resp = client.get(f"/api/disruptions/{d.id}")
        assert resp.status_code == 200
        assert resp.json()["title"] == "Named One"

    def test_create_disruption_with_route_links(self, client, db_session):
        route = make_route(db_session)
        resp = client.post(
            "/api/disruptions",
            json={
                "category": "tariff", "title": "New Tariff", "severity": 0.6,
                "cost_impact_pct": 0.1, "delay_impact_days": 0, "reliability_impact": 0,
                "route_ids": [route.id],
            },
        )
        assert resp.status_code == 200
        assert resp.json()["affected_route_ids"] == [route.id]

    def test_create_disruption_invalid_category(self, client):
        resp = client.post("/api/disruptions", json={"category": "not_a_category", "title": "X"})
        assert resp.status_code == 400

    def test_update_disruption_status(self, client, db_session):
        d = make_disruption(db_session, status=DisruptionStatus.active)
        resp = client.patch(f"/api/disruptions/{d.id}/status", json={"status": "resolved"})
        assert resp.status_code == 200
        assert resp.json()["status"] == "resolved"
        assert resp.json()["resolved_at"] is not None

    def test_update_disruption_status_invalid(self, client, db_session):
        d = make_disruption(db_session)
        resp = client.patch(f"/api/disruptions/{d.id}/status", json={"status": "bogus"})
        assert resp.status_code == 400

    def test_update_disruption_status_404(self, client):
        resp = client.patch("/api/disruptions/99999/status", json={"status": "resolved"})
        assert resp.status_code == 404
