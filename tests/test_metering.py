"""Tests for Metering cluster (0x0702) parsing: PTEC and tier indexes.

The index attribute mapping is confirmed from the ZLinky_TIC firmware docs
and the user's live sensor values on 2026-12-31.
"""

from __future__ import annotations

# Real index values from the user's ZLinky UI (kWh x 1000 = Wh), 2026-12-31.
LIVE_METERING_ATTRS = {
    0x0100: 1000001,  # BBRHCJB — UI "Linky Blue off-peak" 1,000.001 kWh
    0x0102: 2000002,  # BBRHPJB — 2,000.002 kWh
    0x0104: 300003,  # BBRHCJW — 300.003 kWh
    0x0106: 400004,  # BBRHPJW — 400.004 kWh
    0x0108: 500005,  # BBRHCJR — 500.005 kWh
    0x010A: 600006,  # BBRHPJR — 600.006 kWh
}


def test_parse_ptec(teleinfo):
    assert teleinfo.parse_ptec("HPJR") == (teleinfo.Period.HP, teleinfo.TempoColor.RED)
    assert teleinfo.parse_ptec("HCJB") == (teleinfo.Period.HC, teleinfo.TempoColor.BLUE)
    assert teleinfo.parse_ptec("HCJW") == (
        teleinfo.Period.HC,
        teleinfo.TempoColor.WHITE,
    )
    assert teleinfo.parse_ptec("HPJW") == (
        teleinfo.Period.HP,
        teleinfo.TempoColor.WHITE,
    )
    assert teleinfo.parse_ptec("BASE") == (None, None)
    assert teleinfo.parse_ptec("HC") == (teleinfo.Period.HC, None)
    assert teleinfo.parse_ptec(None) == (None, None)
    assert teleinfo.parse_ptec("") == (None, None)


def test_parse_metering_indexes_tempo_history(teleinfo):
    indexes = teleinfo.parse_metering_indexes(
        LIVE_METERING_ATTRS, teleinfo.TicMode.HISTORIQUE
    )
    assert indexes == {
        "BBRHCJB": 1000001,
        "BBRHPJB": 2000002,
        "BBRHCJW": 300003,
        "BBRHPJW": 400004,
        "BBRHCJR": 500005,
        "BBRHPJR": 600006,
    }


def test_parse_metering_indexes_standard(teleinfo):
    indexes = teleinfo.parse_metering_indexes(
        {0x0100: 1000, 0x0112: 42}, teleinfo.TicMode.STANDARD
    )
    assert indexes == {"EASF01": 1000, "EASF10": 42}


def test_parse_metering_indexes_unknown_mode(teleinfo):
    assert teleinfo.parse_metering_indexes({0x0100: 1}, teleinfo.TicMode.UNKNOWN) == {}


def test_normalize_history_with_metering(teleinfo, historique_fixture):
    """PTEC gives today's period+color; DEMAIN gives tomorrow's; tiers give indexes."""
    attributes = teleinfo.attributes_from_json(historique_fixture["attributes"])
    metering = {0x0020: "HCJB", 0x0100: 1000001, 0x0102: 2000002}
    frame = teleinfo.normalize(attributes, metering=metering)
    assert frame.mode is teleinfo.TicMode.HISTORIQUE
    assert frame.today_color is teleinfo.TempoColor.BLUE
    assert frame.current_period is teleinfo.Period.HC
    assert frame.tomorrow_color is teleinfo.TempoColor.RED
    assert frame.indexes_wh == {"BBRHCJB": 1000001, "BBRHPJB": 2000002}


def test_normalize_standard_with_metering(teleinfo, standard_fixture):
    attributes = teleinfo.attributes_from_json(standard_fixture["attributes"])
    frame = teleinfo.normalize(attributes, metering={0x0100: 1000})
    assert frame.indexes_wh["EASD01"] == 123456  # from 0xFF66
    assert frame.indexes_wh["EASF01"] == 1000  # from Metering cluster
