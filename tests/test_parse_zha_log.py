"""Tests for scripts/parse_zha_log.py."""

from __future__ import annotations

import json

ZLINKY_IEEE = "00:11:22:33:44:55:66:77"

SAMPLE_LOG = """
2026-01-01 10:00:00.000 DEBUG (MainThread) [zigpy.zcl] [0xFF66:1] Attribute report: 0x0300=1
2026-01-01 10:00:01.000 DEBUG (MainThread) [zigpy.zcl] 0xFF66/0x0001 = ROUG
2026-01-01 10:00:02.000 DEBUG (MainThread) [zigpy.zcl] cluster 0xFF66 attr 0x0217 value 0000000B
2026-01-01 10:00:03.000 DEBUG (MainThread) [zigpy.zcl] 0x0B04/0x0505 = 230
2026-01-01 10:00:04.000 DEBUG (MainThread) [zigpy.zcl] 0xFF66/0x0200 = "HP ROUGE"
2026-01-01 10:00:05.000 DEBUG (MainThread) [zigpy.zcl] some unrelated log line
"""

# Real lines captured from the user's HA on 2026-12-31 (ZBDongle-E, bellows/ezsp).
REAL_ZLINKY_LINE = "2026-12-31 11:16:10.761+01:00 DEBUG (MainThread) [zigpy.event] Emitting event attribute_report with data AttributeReportedEvent(event_type='attribute_report', device_ieee='00:11:22:33:44:55:66:77', endpoint_id=1, cluster_type=<ClusterType.Server: 0>, cluster_id=2820, attribute_name='apparent_power', attribute_id=1295, manufacturer_code=None, raw_value=190, data_type=33, value=190) (11 listeners)"

REAL_SONOFF_LINE = "2026-12-31 11:16:06.896+01:00 DEBUG (MainThread) [zigpy.event] Emitting event attribute_read with data AttributeReadEvent(event_type='attribute_read', device_ieee='a4:11:22:33:44:55:ff:ff', endpoint_id=1, cluster_type=<ClusterType.Server: 0>, cluster_id=2820, attribute_name='rms_voltage', attribute_id=1285, manufacturer_code=None, raw_value=22853, data_type=33, value=22853) (19 listeners)"

# Synthetic 0xFF66 line in the same real format (no real 0xFF66 capture yet).
SYNTH_FF66_LINE = "2026-12-31 11:16:10.761+01:00 DEBUG (MainThread) [zigpy.event] Emitting event attribute_read with data AttributeReadEvent(event_type='attribute_read', device_ieee='00:11:22:33:44:55:66:77', endpoint_id=1, cluster_type=<ClusterType.Server: 0>, cluster_id=65382, attribute_name='hist_tomorrow_color', attribute_id=1, manufacturer_code=None, raw_value='ROUG', data_type=67, value='ROUG') (19 listeners)"

REAL_LOG = "\n".join([REAL_SONOFF_LINE, REAL_ZLINKY_LINE, SYNTH_FF66_LINE])


# --- legacy zigpy.zcl format ---


def test_parse_log_extracts_cluster_attributes(log_parser):
    attributes = log_parser.parse_log(SAMPLE_LOG)
    assert attributes == {
        0x0300: 1,
        0x0001: "ROUG",
        0x0217: 11,
        0x0200: "HP ROUGE",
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


# --- real zigpy.event format (from the user's capture) ---


def test_parse_event_line_real_zlinky(log_parser):
    assert log_parser.parse_event_line(REAL_ZLINKY_LINE) == {
        "device_ieee": ZLINKY_IEEE,
        "cluster_id": 2820,
        "attribute_id": 1295,
        "attribute_name": "apparent_power",
        "value": 190,
    }


def test_parse_event_line_string_value(log_parser):
    event = log_parser.parse_event_line(SYNTH_FF66_LINE)
    assert event["cluster_id"] == 0xFF66
    assert event["attribute_id"] == 1
    assert event["attribute_name"] == "hist_tomorrow_color"
    assert event["value"] == "ROUG"


def test_parse_event_line_ignores_non_event_lines(log_parser):
    assert log_parser.parse_event_line("2026-01-01 DEBUG [zigpy.zcl] hello") is None
    assert log_parser.parse_event_line(SAMPLE_LOG) is None


def test_parse_log_real_format_with_filters(log_parser):
    by_device = log_parser.parse_log(
        REAL_LOG, cluster_id=0x0B04, device_ieee=ZLINKY_IEEE
    )
    assert by_device == {1295: 190}
    ff66 = log_parser.parse_log(REAL_LOG, cluster_id=0xFF66, device_ieee=ZLINKY_IEEE)
    assert ff66 == {1: "ROUG"}
    merged = log_parser.parse_log(REAL_LOG, cluster_id=0x0B04)
    assert merged == {1285: 22853, 1295: 190}
    assert log_parser.parse_log(REAL_LOG, cluster_id=0xFF66) == {1: "ROUG"}


def test_main_with_device_option(log_parser, tmp_path):
    log = tmp_path / "ha.log"
    out = tmp_path / "fixture.json"
    log.write_text(REAL_LOG)
    rc = log_parser.main([str(log), "--out", str(out), "--device", ZLINKY_IEEE])
    assert rc == 0
    data = json.loads(out.read_text())
    assert data["attributes"] == {"0x1": "ROUG"}
    assert data["metadata"]["device_ieee"] == ZLINKY_IEEE
