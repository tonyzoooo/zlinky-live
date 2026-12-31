"""Tests for the pure teleinfo parsing core."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

# --- mode detection -------------------------------------------------------


def test_detect_mode_standard_fixture(teleinfo, standard_fixture):
    attrs = teleinfo.attributes_from_json(standard_fixture["attributes"])
    assert teleinfo.detect_mode(attrs) is teleinfo.TicMode.STANDARD


def test_detect_mode_historique_fixture(teleinfo, historique_fixture):
    attrs = teleinfo.attributes_from_json(historique_fixture["attributes"])
    assert teleinfo.detect_mode(attrs) is teleinfo.TicMode.HISTORIQUE


def test_detect_mode_empty_is_unknown(teleinfo):
    assert teleinfo.detect_mode({}) is teleinfo.TicMode.UNKNOWN


def test_detect_mode_linky_mode_hint_only(teleinfo):
    assert teleinfo.detect_mode({0x0300: 1}) is teleinfo.TicMode.STANDARD
    assert teleinfo.detect_mode({0x0300: 0}) is teleinfo.TicMode.HISTORIQUE


def test_detect_mode_both_mode_attrs_are_not_signals(teleinfo):
    # 0x0000 (OPTARIF/NGTF) and 0x0010 exist in both modes: no signal alone.
    assert teleinfo.detect_mode({0x0000: "BASE"}) is teleinfo.TicMode.UNKNOWN
    assert teleinfo.detect_mode({0x0010: "HP BLEUE"}) is teleinfo.TicMode.UNKNOWN


def test_detect_mode_ptec_signal_wins_over_standard_attrs(teleinfo):
    """v2 firmware answers both attribute sets; PTEC decides history mode."""
    attributes = {0x0001: "ROUG", 0x0200: "HPJB", 0x0217: "00000000", 0x0300: 1}
    metering = {0x0020: "HPJB"}
    assert teleinfo.detect_mode(attributes, metering) is teleinfo.TicMode.HISTORIQUE


def test_detect_mode_base_ptec_is_history(teleinfo):
    assert teleinfo.detect_mode({}, {0x0020: "BASE"}) is teleinfo.TicMode.HISTORIQUE


def test_detect_mode_history_values_win_when_both_sets_present(teleinfo):
    attributes = {0x0001: "ROUG", 0x0200: "SOMETHING"}
    assert teleinfo.detect_mode(attributes) is teleinfo.TicMode.HISTORIQUE


def test_detect_mode_empty_values_are_not_signals(teleinfo):
    attributes = {0x0001: "", 0x0200: "LTARF"}
    assert teleinfo.detect_mode(attributes) is teleinfo.TicMode.STANDARD


def test_detect_mode_zero_values_are_not_signals(teleinfo):
    """v2 firmware answers the other mode's attrs with zeros/empty bytes."""
    attributes = {0x0200: "", 0x0201: 0, 0x0203: 0, 0x0217: b"\x00" * 8}
    assert teleinfo.detect_mode(attributes) is teleinfo.TicMode.UNKNOWN


def test_detect_mode_meaningful_history_value_wins_over_zeros(teleinfo):
    attributes = {0x0001: "ROUG", 0x0200: "", 0x0201: 0}
    assert teleinfo.detect_mode(attributes) is teleinfo.TicMode.HISTORIQUE


def test_normalize_decodes_byte_string_attributes(teleinfo):
    """Firmware may answer string attributes with raw bytes."""
    frame = teleinfo.normalize({0x0200: b"HEURE PLEINE BLEUE", 0x0300: 1})
    assert frame.mode is teleinfo.TicMode.STANDARD
    assert frame.today_color is teleinfo.TempoColor.BLUE
    assert frame.current_period is teleinfo.Period.HP


def test_normalize_cleans_truncated_tariff_label(teleinfo):
    """OPTARIF can come back truncated like 'BBR(' on the v2 firmware."""
    frame = teleinfo.normalize({0x0000: "BBR(", 0x0001: "ROUG"})
    assert frame.mode is teleinfo.TicMode.HISTORIQUE
    assert frame.tariff_label == "BBR"


def test_normalize_base_contract_index(teleinfo):
    """History BASE contract: single energy index on metering 0x0000."""
    frame = teleinfo.normalize(
        {0x0000: "BASE"}, metering={0x0000: 123456, 0x0020: "BASE"}
    )
    assert frame.mode is teleinfo.TicMode.HISTORIQUE
    assert frame.tariff_label == "BASE"
    assert frame.indexes_wh == {"BASE": 123456}


# --- Tempo season quotas ---------------------------------------------------


def test_season_start(teleinfo):
    assert teleinfo.season_start(date(2027, 1, 15)) == date(2026, 9, 1)
    assert teleinfo.season_start(date(2026, 9, 1)) == date(2026, 9, 1)
    assert teleinfo.season_start(date(2026, 8, 31)) == date(2025, 9, 1)


def test_blue_day_quota(teleinfo):
    assert teleinfo.blue_day_quota(date(2025, 9, 1)) == 300  # 2026 not leap
    assert teleinfo.blue_day_quota(date(2027, 9, 1)) == 301  # 2028 is leap


def test_days_remaining_complete_season(teleinfo):
    today = date(2026, 12, 31)
    start = teleinfo.season_start(today)
    days = {}
    day = start
    while day < today:
        days[day] = teleinfo.TempoColor.BLUE
        day += timedelta(days=1)
    days[today] = teleinfo.TempoColor.RED  # today is not counted as elapsed
    remaining = teleinfo.days_remaining(days, today)
    assert remaining is not None
    assert remaining["red"] == 22
    assert remaining["white"] == 43
    assert remaining["blue"] == 300 - (today - start).days


def test_days_remaining_incomplete_season_returns_none(teleinfo):
    today = date(2026, 12, 31)
    days = {today: teleinfo.TempoColor.BLUE}  # no season history
    assert teleinfo.days_remaining(days, today) is None


# --- color / period text parsing ------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("ROUG", "RED"),
        ("bleu", "BLUE"),
        ("BLANC", "WHITE"),
        ("HP ROUGE", "RED"),
        ("HC BLEUE", "BLUE"),
        (None, None),
        ("", None),
        ("BASE", None),
    ],
)
def test_parse_color_text(teleinfo, text, expected):
    result = teleinfo.parse_color_text(text)
    assert (result.name if result else None) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("HP ROUGE", "HP"),
        ("HC BLEUE", "HC"),
        ("HEURES PLEINES", "HP"),
        ("HEURES CREUSES", "HC"),
        ("BASE", None),
        (None, None),
    ],
)
def test_parse_period_text(teleinfo, text, expected):
    result = teleinfo.parse_period_text(text)
    assert (result.name if result else None) == expected


# --- STGE status register ---------------------------------------------------


@pytest.mark.parametrize(
    ("value", "today", "tomorrow"),
    [
        ("0000000B", "RED", "WHITE"),  # 0b1011: today=11, tomorrow=10
        ("00000007", "RED", "BLUE"),  # 0b0111: today=11, tomorrow=01
        ("00000000", None, None),
        (0x0000000B, "RED", "WHITE"),
        ("not-hex", None, None),
        (None, None, None),
    ],
)
def test_decode_stge(teleinfo, value, today, tomorrow):
    t, tm = teleinfo.decode_stge(value)
    assert (t.name if t else None) == today
    assert (tm.name if tm else None) == tomorrow


# --- normalization -----------------------------------------------------------


def test_normalize_standard_fixture(teleinfo, standard_fixture):
    frame = teleinfo.normalize(
        teleinfo.attributes_from_json(standard_fixture["attributes"])
    )
    assert frame.mode is teleinfo.TicMode.STANDARD
    assert frame.today_color is teleinfo.TempoColor.RED
    assert frame.tomorrow_color is teleinfo.TempoColor.WHITE
    assert frame.current_period is teleinfo.Period.HP
    assert frame.tariff_label == "HP ROUGE"
    assert frame.indexes_wh["EASD01"] == 123456
    assert set(frame.indexes_wh) == {"EASD01", "EASD02", "EASD03", "EASD04"}


def test_normalize_standard_stge_fallback_when_no_ltarf(teleinfo):
    frame = teleinfo.normalize({0x0217: "00000007", 0x0300: 1})
    assert frame.mode is teleinfo.TicMode.STANDARD
    assert frame.today_color is teleinfo.TempoColor.RED
    assert frame.tomorrow_color is teleinfo.TempoColor.BLUE
    assert frame.current_period is None


def test_normalize_historique_fixture(teleinfo, historique_fixture):
    frame = teleinfo.normalize(
        teleinfo.attributes_from_json(historique_fixture["attributes"])
    )
    assert frame.mode is teleinfo.TicMode.HISTORIQUE
    assert frame.tomorrow_color is teleinfo.TempoColor.RED
    assert frame.today_color is None  # derived day-over-day by the integration
    assert frame.tariff_label == "BBR"
    assert frame.current_period is None


def test_normalize_unknown_mode(teleinfo):
    frame = teleinfo.normalize({})
    assert frame.mode is teleinfo.TicMode.UNKNOWN
    assert frame.today_color is None
    assert frame.tomorrow_color is None


# --- fixture key conversion ---------------------------------------------------


def test_attributes_from_json(teleinfo):
    assert teleinfo.attributes_from_json({"0x0001": "ROUG", "0x0203": 42}) == {
        0x0001: "ROUG",
        0x0203: 42,
    }
    assert teleinfo.attributes_from_json({1: "x"}) == {1: "x"}


def test_normalize_base_contract_fixture(teleinfo, base_fixture):
    """Non-Tempo contracts normalize too, simply without colors."""
    frame = teleinfo.normalize(
        teleinfo.attributes_from_json(base_fixture["attributes"])
    )
    assert frame.mode is teleinfo.TicMode.HISTORIQUE
    assert frame.tariff_label == "BASE"
    assert frame.today_color is None
    assert frame.tomorrow_color is None
    assert frame.current_period is None
