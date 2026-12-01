from pathlib import Path

from app.core.config import get_settings


class TestClientErrorsRoute:
    def test_post_client_error_returns_204_and_appends_to_log(self, client):
        resp = client.post(
            "/api/client-errors",
            json={"message": "JSON.parse failed", "url": "http://localhost:5173/dashboard", "stack": "at foo()"},
        )
        assert resp.status_code == 204

        log_path = Path(get_settings().frontend_error_log_path)
        assert log_path.exists()
        assert "JSON.parse failed" in log_path.read_text()

    def test_post_client_error_missing_message_422(self, client):
        resp = client.post("/api/client-errors", json={"url": "http://x"})
        assert resp.status_code == 422
