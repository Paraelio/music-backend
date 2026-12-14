"""Tracked validation must cover both supported source platforms."""

from __future__ import annotations

from pathlib import Path

WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml"


def test_validation_matrix_covers_supported_python_and_platforms():
    text = WORKFLOW.read_text(encoding="utf-8")

    assert "ubuntu-24.04" in text
    assert "windows-2022" in text
    for version in ('"3.11"', '"3.12"', '"3.13"', '"3.14"'):
        assert version in text
    assert "python scripts/build_binary.py" in text
    assert "tests/test_packaging" in text
    assert "tests/test_integration/test_backend_process.py" in text


def test_validation_does_not_hide_required_failures():
    text = WORKFLOW.read_text(encoding="utf-8")

    assert "permissions:\n  contents: read" in text
    assert "pull_request_target" not in text
    assert "continue-on-error" not in text
    assert "|| true" not in text
    assert "no job publishes" in text.lower()
