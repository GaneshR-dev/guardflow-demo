import os
import sys
from pathlib import Path

os.environ["DATABASE_URL"] = "sqlite:///:memory:"
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

import demo_app
from demo_app import app
from fastapi.testclient import TestClient

client = TestClient(app)


def test_legacy_serves_the_old_app():
    response = client.get("/legacy")
    assert response.status_code == 200
    assert "/attendance-app.js?v=" in response.text


def test_app_serves_the_old_app_without_a_build(monkeypatch, tmp_path):
    monkeypatch.setattr(demo_app, "NEXT_DIST", tmp_path / "missing")
    response = client.get("/app")
    assert response.status_code == 200
    assert "/attendance-app.js?v=" in response.text


def test_app_serves_the_react_build(monkeypatch, tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<html>react</html>", encoding="utf-8")
    (tmp_path / "assets" / "a.js").write_text("1", encoding="utf-8")
    monkeypatch.setattr(demo_app, "NEXT_DIST", Path(tmp_path))
    assert "react" in client.get("/app").text
    assert "react" in client.get("/app/sites").text
    assert client.get("/app/assets/a.js").text == "1"
    assert "react" in client.get("/next").text
    assert client.get("/", follow_redirects=False).headers["location"] == "/app"
