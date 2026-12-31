"""Shared pytest helpers.

HA-dependent modules cannot be imported here (homeassistant is not
installed in this venv), so pure modules are loaded by file path.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INTEGRATION_DIR = ROOT / "custom_components" / "zlinky_live"
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def load_module(module_name: str, path: Path):
    """Load a python module by file path, bypassing its package __init__."""
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    # Register before exec so dataclasses can resolve annotations.
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def teleinfo():
    return load_module("zlinky_live_teleinfo", INTEGRATION_DIR / "teleinfo.py")


@pytest.fixture(scope="session")
def const():
    return load_module("zlinky_live_const", INTEGRATION_DIR / "const.py")


@pytest.fixture(scope="session")
def log_parser():
    return load_module("zlinky_live_log_parser", ROOT / "scripts" / "parse_zha_log.py")


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES_DIR / name).read_text())


@pytest.fixture(scope="session")
def historique_fixture():
    return load_fixture("historique_tempo_example.json")


@pytest.fixture(scope="session")
def standard_fixture():
    return load_fixture("standard_tempo_example.json")


@pytest.fixture(scope="session")
def base_fixture():
    return load_fixture("base_historique_example.json")
