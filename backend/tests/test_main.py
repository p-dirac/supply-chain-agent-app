class TestMainApp:
    def test_health_endpoint(self, client):
        resp = client.get("/api/health")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"

    def test_every_response_has_no_store_cache_header(self, client):
        """Regression test for the 2026-11-27 stale-browser-cache saga:
        every API response must carry Cache-Control: no-store so the
        frontend never silently replays a cached non-JSON response."""
        resp = client.get("/api/health")
        assert resp.headers["cache-control"] == "no-store"

    def test_cors_allows_configured_frontend_origin(self, client):
        resp = client.options(
            "/api/health",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "GET",
            },
        )
        assert resp.status_code in (200, 204)
        assert resp.headers.get("access-control-allow-origin") == "http://localhost:5173"
