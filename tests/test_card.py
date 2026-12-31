"""Tests for the shipped Lovelace card asset (pure venv)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

CARD_PATH = (
    Path(__file__).resolve().parents[1]
    / "custom_components"
    / "zlinky_live"
    / "www"
    / "zlinky-live-card.js"
)


def test_card_file_exists_and_registers_element():
    assert CARD_PATH.is_file()
    text = CARD_PATH.read_text()
    assert 'customElements.define("zlinky-live-card"' in text
    assert "window.customCards" in text


def test_card_has_no_em_dashes():
    assert "—" not in CARD_PATH.read_text()


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_card_js_syntax_valid():
    result = subprocess.run(
        ["node", "--check", str(CARD_PATH)], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
