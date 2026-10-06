from pathlib import Path
import sys

from fastapi.testclient import TestClient


SOURCE_DIR = Path(__file__).resolve().parents[2] / "parking-bot"
sys.path.insert(0, str(SOURCE_DIR))

from app import create_app


class InMemoryCalendarService:
    def _load_parking_config(self):
        return {"spots": [{"id": "A1"}]}


def test_fastapi_application_exposes_existing_routes_without_starting_external_services():
    app = create_app(calendar_service=InMemoryCalendarService())
    client = TestClient(app)

    response = client.get("/api/spots")

    assert response.status_code == 200
    assert response.json() == [{"id": "A1"}]


def test_fastapi_application_uses_the_original_oauth_route():
    app = create_app(auth_service=type("AuthService", (), {"start_auth": lambda self, user_id, channel_id: "https://example.test/consent"})())
    client = TestClient(app)

    response = client.get("/auth", follow_redirects=False)

    assert response.status_code == 302
    assert response.headers["location"] == "https://example.test/consent"
