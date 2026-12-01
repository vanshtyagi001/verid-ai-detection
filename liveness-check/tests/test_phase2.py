"""Phase 2 automated tests: static frontend serving."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app


@pytest.fixture()
def temp_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_file = tmp_path / "test_phase2.db"
    monkeypatch.setenv("LIVENESS_DB_PATH", str(db_file))
    db.init_db(db_file)
    return db_file


def test_index_and_static_assets_served(temp_db: Path) -> None:
    with TestClient(app) as client:
        index_resp = client.get("/")
        live_check_resp = client.get("/live-check")
        css_resp = client.get("/static/styles.css")
        liveness_resp = client.get("/static/liveness.js")
        app_resp = client.get("/static/app.js")

    assert index_resp.status_code == 200
    assert "text/html" in index_resp.headers["content-type"]
    assert "Verid" in index_resp.text
    assert "/live-check" in index_resp.text

    assert live_check_resp.status_code == 200
    assert "text/html" in live_check_resp.headers["content-type"]
    assert "Verid" in live_check_resp.text

    assert css_resp.status_code == 200
    assert liveness_resp.status_code == 200
    assert app_resp.status_code == 200
