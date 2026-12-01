from app.agents import simulation as simulation_mod
from tests.conftest import make_route


class TestSimulationRoutes:
    def test_get_state_bootstraps_clock(self, client):
        resp = client.get("/api/simulation/state")
        assert resp.status_code == 200
        body = resp.json()
        assert body["finished"] is False
        assert body["time_span_months"] == 12

    def test_start_resets_span(self, client):
        resp = client.post("/api/simulation/start", json={"time_span_years": 3})
        assert resp.status_code == 200
        assert resp.json()["time_span_months"] == 36

    def test_next_month_advances_and_returns_new_disruption(self, client, db_session, monkeypatch):
        monkeypatch.setattr(simulation_mod.agent_llm, "extract_affected_routes", lambda **kw: [])
        make_route(db_session)
        client.post("/api/simulation/start", json={"time_span_years": 1})

        resp = client.post("/api/simulation/next-month")
        assert resp.status_code == 200
        body = resp.json()
        assert body["elapsed_months"] == 1
        assert body["new_disruption"] is not None
