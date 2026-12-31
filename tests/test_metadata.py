"""Tests for repo metadata: manifest, hacs.json, strings, JSON validity."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INTEGRATION_DIR = ROOT / "custom_components" / "zlinky_live"


def _load(path: Path) -> dict:
    return json.loads(path.read_text())


def _key_set(obj, prefix: str = "") -> set[str]:
    keys: set[str] = set()
    if isinstance(obj, dict):
        for key, value in obj.items():
            keys.add(f"{prefix}{key}")
            keys |= _key_set(value, f"{prefix}{key}.")
    return keys


def test_manifest_is_valid():
    manifest = _load(INTEGRATION_DIR / "manifest.json")
    assert manifest["domain"] == "zlinky_live"
    assert manifest["domain"] == INTEGRATION_DIR.name
    assert re.fullmatch(r"\d+\.\d+\.\d+", manifest["version"])
    assert manifest["config_flow"] is True
    # Soft ordering only: the integration must degrade gracefully when ZHA
    # is absent or not yet set up (no hard dependency setup at flow time).
    assert manifest["after_dependencies"] == ["zha"]
    assert "dependencies" not in manifest
    assert isinstance(manifest["requirements"], list)
    assert manifest["name"] == "ZLinky Live"
    assert manifest["documentation"].startswith("https://")


def test_const_matches_manifest(const):
    manifest = _load(INTEGRATION_DIR / "manifest.json")
    assert manifest["domain"] == const.DOMAIN
    assert const.MANUFACTURER_CLUSTER_ID == 0xFF66
    assert const.LIXEE_MANUFACTURER == "LiXee"
    assert const.ZLINKY_MODEL == "ZLinky_TIC"


def test_zlinky_model_matching(const):
    assert const.is_zlinky_model("ZLinky_TIC")  # v1 and v2 report this
    assert const.is_zlinky_model("ZLinky_TICv2")  # future revisions
    assert not const.is_zlinky_model("TICMeter")
    assert not const.is_zlinky_model(None)
    assert not const.is_zlinky_model("")


def test_hacs_json():
    hacs = _load(ROOT / "hacs.json")
    assert hacs["name"] == "ZLinky Live"
    assert hacs["content_in_root"] is False


def test_strings_match_translations():
    strings = _load(INTEGRATION_DIR / "strings.json")
    en = _load(INTEGRATION_DIR / "translations" / "en.json")
    assert _key_set(strings) == _key_set(en)
    assert "config.step.user" in _key_set(strings)


def test_all_json_files_in_repo_parse():
    skipped = 0
    checked = 0
    for path in ROOT.rglob("*.json"):
        if any(part.startswith(".") or part == "node_modules" for part in path.parts):
            skipped += 1
            continue
        json.loads(path.read_text())
        checked += 1
    assert checked >= 6, "expected at least the scaffold JSON files to be checked"
