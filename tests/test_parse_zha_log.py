"""Tests for scripts/parse_zha_log.py."""
from __future__ import annotations

import json

SAMPLE_LOG = """
2026-01-01 10:00:00.000 DEBUG (MainThread) [zigpy.zcl] [0xFF66:1] Attribute report: 0x0300=1
2026-01-01 10:00:01.000 DEBUG (MainThread) [zigpy.zcl] 0xFF66/0x0001 = ROUG
2026-01-01 10:00:02.000 DEBUG (MainThread) [zigpy.zcl] cluster 0xFF66 attr 0x0217 value 0000000B
2026-01-01 10:00:03.000 DEBUG (MainThread) [zigpy.zcl] 0x0B04/0x0505 = 230
2026-01-01 10:00:04.000 DEBUG (MainThread) [zigpy.zcl] 0xFF66/0x0200 = "HP ROUGE"
2026-01-01 10:00:05.000 DEBUG (MainThread) [zigpy.zcl] some unrelated log line
"""


def test_parse_log_extracts_cluster_attributes(log_parser):
    attributes = log_parser.parse_log(SAMPLE_LOG)
    assert attributes == {
        0x0300: 1,
        0x0001: "ROUG",
        0x0217: 11,          # "0000000B" read as hex (contains a hex letter)
        0x0200: "HP ROUGE",  # quotes stripped
    }


def test_parse_log_ignores_other_clusters(log_parser):
    attributes = log_parser.parse_log(SAMPLE_LOG, cluster_id=0x0B04)
    assert attributes == {0x0505: 230}


def test_parse_log_no_match(log_parser):
    assert log_parser.parse_log("nothing relevant here\n") == {}


def test_parse_value(log_parser):
    assert log_parser._parse_value("1") == 1
    assert log_parser._parse_value("230") == 230
    assert log_parser._parse_value("0x0300") == 0x0300
    assert log_parser._parse_value("0000000B") == 11
    assert log_parser._parse_value("ROUG") == "ROUG"
    assert log_parser._parse_value('"HP ROUGE"') == "HP ROUGE"
    assert log_parser._parse_value("  ") == ""


def test_build_fixture_structure(log_parser):
    fixture = log_parser.build_fixture({0x0300: 1}, source="test.log")
    assert fixture["metadata"]["device"] == "LiXee ZLinky_TIC"
    assert fixture["metadata"]["cluster"] == "0xff66"
    assert fixture["attributes"] == {"0x300": 1}


def test_main_end_to_end(log_parser, tmp_path):
    log = tmp_path / "home-assistant.log"
    out = tmp_path / "fixture.json"
    log.write_text(SAMPLE_LOG)

    assert log_parser.main([str(log), "--out", str(out)]) == 0
    data = json.loads(out.read_text())
    assert data["attributes"]["0x300"] == 1
    assert data["attributes"]["0x1"] == "ROUG"
    assert data["metadata"]["tic_mode"] == "unknown"


def test_main_returns_1_when_nothing_found(log_parser, tmp_path):
    log = tmp_path / "empty.log"
    out = tmp_path / "fixture.json"
    log.write_text("no attribute reports\n")
    assert log_parser.main([str(log), "--out", str(out)]) == 1
    assert not out.exists()
