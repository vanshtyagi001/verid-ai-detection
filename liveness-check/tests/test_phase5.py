"""Phase 5 verification tests: packaging completeness and documentation."""

from __future__ import annotations

from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent


def test_requirements_contains_all_runtime_and_test_packages() -> None:
    reqs = (ROOT_DIR / "requirements.txt").read_text(encoding="utf-8").lower()
    for pkg in ("fastapi", "uvicorn", "pydantic", "numpy", "scipy", "pytest", "httpx"):
        assert pkg in reqs, f"Missing {pkg} in requirements.txt"


def test_readme_documents_endpoints_and_quickstart() -> None:
    readme = (ROOT_DIR / "README.md").read_text(encoding="utf-8")
    for route in (
        "/health",
        "/api/liveness/start",
        "/api/liveness/analyze-voice",
        "/api/liveness/verify",
        "/api/attempts",
    ):
        assert route in readme, f"Missing {route} in README.md"
