"""Automated verification for captions.design.md integration across Showcase (/) and Live Check (/live-check)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app


@pytest.fixture()
def temp_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_file = tmp_path / "test_ui_design.db"
    monkeypatch.setenv("LIVENESS_DB_PATH", str(db_file))
    db.init_db(db_file)
    return db_file


def test_showcase_and_live_check_preserve_tokens_and_ids(temp_db: Path) -> None:
    with TestClient(app) as client:
        home_html = client.get("/").text
        live_html = client.get("/live-check").text
        css = client.get("/static/styles.css").text
        hero3d_resp = client.get("/static/hero3d.js")
        showcase_resp = client.get("/static/showcase.js")

    # Showcase homepage + Three.js 3D hero + Self-Service preview checks
    assert "Newsreader" in home_html
    assert "Inter" in home_html
    assert "Verid" in home_html
    assert "/live-check" in home_html
    assert "/meeting" in home_html
    assert 'id="hero3dCanvas"' in home_html
    assert 'id="selfServicePreview"' in home_html
    assert 'id="meetingPreview"' in home_html
    assert "three@0.186.0" in home_html
    assert hero3d_resp.status_code == 200
    assert showcase_resp.status_code == 200
    assert "100vh" in css

    # Live check page checks
    assert "Newsreader" in live_html
    assert "Verid" in live_html
    for forbidden in ("zoommate", "workvivo", "captions", "ai-pill", "info-ribbon"):
        assert forbidden not in home_html.lower()
        assert forbidden not in live_html.lower()

    required_ids = (
        'id="webcam"',
        'id="overlay"',
        'id="startBtn"',
        'id="timerBadge"',
        'id="statusBanner"',
        'id="sessionIdLabel"',
        'id="challengeList"',
        'id="verdictBadge"',
        'id="resultSummary"',
        'id="confidenceWrap"',
        'id="audioHud"',
        'id="attemptTableBody"',
        'id="refreshLogBtn"',
    )
    for dom_id in required_ids:
        assert dom_id in live_html, f"Missing {dom_id}"

    for token in ("#1d1f20", "#dfe5e7", "#eef4f6", "#f5f9fa", "30px", "Newsreader"):
        assert token in css, f"Missing design token {token}"
