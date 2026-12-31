"""Tests validating every fixture file in tests/fixtures/."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"

FIXTURE_FILES = sorted(p.name for p in FIXTURES_DIR.glob("*.json"))


def test_fixture_files_exist():
    assert FIXTURE_FILES, "no fixture files found"


@pytest.mark.parametrize("filename", FIXTURE_FILES)
def test_fixture_structure(teleinfo, filename):
    data = json.loads((FIXTURES_DIR / filename).read_text())

    metadata = data["metadata"]
    assert metadata["tic_mode"] in {"historique", "standard"}
    assert metadata["device"] == "LiXee ZLinky_TIC"

    attributes = data["attributes"]
    assert attributes, "fixture has no attributes"
    for key in attributes:
        assert isinstance(key, str) and key.startswith("0x"), f"bad key {key!r}"
        int(key, 16)  # must parse as hex

    # Roundtrip through the parser: detected mode must match the metadata.
    frame = teleinfo.normalize(teleinfo.attributes_from_json(attributes))
    assert frame.mode.value == metadata["tic_mode"]
