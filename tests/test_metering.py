"""Tests for Metering cluster (0x0702) parsing: PTEC and tier indexes.

The index attribute mapping is confirmed from the ZLinky_TIC firmware docs
and cross-checked against a live meter; values here are synthetic.
"""

from __future__ import annotations

# Synthetic example index values (Wh).
EXAMPLE_METERING_ATTRS = {
    0x0100: 1000001,  # BBRHCJB
    0x0102: 2000002,  # BBRHPJB - 2,000.002 kWh
    0x0104: 300003,  # BBRHCJW - 300.003 kWh
    0x0106: 400004,  # BBRHPJW - 400.004 kWh
    0x0108: 500005,  # BBRHCJR - 500.005 kWh
    0x010A: 600006,  # BBRHPJR - 600.006 kWh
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
        EXAMPLE_METERING_ATTRS, teleinfo.TicMode.HISTORIQUE, "BBR"
    )
    assert indexes == {
        "BBRHCJB": 1000001,
        "BBRHPJB": 2000002,
        "BBRHCJW": 300003,
        "BBRHPJW": 400004,
        "BBRHCJR": 500005,
        "BBRHPJR": 600006,
    }


def test_history_index_attrs_contracts(teleinfo):
    """OPTARIF disambiguates the shared tier attributes (LiXee docs v9.0)."""
    assert teleinfo.history_index_attrs("BBR") == teleinfo.TEMPO_HISTORY_INDEX_ATTRS
    assert teleinfo.history_index_attrs("BBR(") == teleinfo.TEMPO_HISTORY_INDEX_ATTRS
    assert teleinfo.history_index_attrs("BASE") == {0x0000: "BASE"}
    assert teleinfo.history_index_attrs("HC..") == {0x0100: "HCHC", 0x0102: "HCHP"}
    assert teleinfo.history_index_attrs("EJP") == {0x0100: "EJPHN", 0x0102: "EJPHPM"}
    assert teleinfo.history_index_attrs(None) == {}
    assert teleinfo.history_index_attrs("") == {}
    # Any "HC" prefix is the HP/HC contract per the LiXee docs ("HC..");
    # special contracts (e.g. super creuses) require standard mode anyway.
    assert teleinfo.history_index_attrs("HCRE") == {0x0100: "HCHC", 0x0102: "HCHP"}
    assert teleinfo.history_index_attrs("XXX") == {}


def test_parse_metering_indexes_history_contracts(teleinfo):
    attrs = {0x0000: 5000, 0x0100: 1000, 0x0102: 2000}
    assert teleinfo.parse_metering_indexes(
        attrs, teleinfo.TicMode.HISTORIQUE, "BASE"
    ) == {"BASE": 5000}
    assert teleinfo.parse_metering_indexes(
        attrs, teleinfo.TicMode.HISTORIQUE, "HC"
    ) == {"HCHC": 1000, "HCHP": 2000}
    assert teleinfo.parse_metering_indexes(
        attrs, teleinfo.TicMode.HISTORIQUE, "EJP"
    ) == {"EJPHN": 1000, "EJPHPM": 2000}
    # Unknown label: no mislabeled indexes.
    assert teleinfo.parse_metering_indexes(attrs, teleinfo.TicMode.HISTORIQUE) == {}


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


def test_normalize_history_base_contract(teleinfo):
    """BASE history contract: single index on 0x0000, no Tempo colors."""
    attributes = {
        0x0000: "BASE",  # OPTARIF
        0x0300: 0,  # linky_mode = historique
    }
    metering = {0x0000: 1234567, 0x0020: "BASE"}
    frame = teleinfo.normalize(attributes, metering=metering)
    assert frame.mode is teleinfo.TicMode.HISTORIQUE
    assert frame.tariff_label == "BASE"
    assert frame.indexes_wh == {"BASE": 1234567}
    assert frame.today_color is None
    assert frame.current_period is None


def test_normalize_history_hchp_contract(teleinfo):
    """HCHP history contract: HCHC/HCHP indexes, period from PTEC."""
    attributes = {
        0x0000: "HC....",  # OPTARIF (truncated-style label)
        0x0300: 0,
    }
    metering = {0x0100: 1000, 0x0102: 2000, 0x0020: "HP.."}
    frame = teleinfo.normalize(attributes, metering=metering)
    assert frame.mode is teleinfo.TicMode.HISTORIQUE
    assert frame.indexes_wh == {"HCHC": 1000, "HCHP": 2000}
    assert frame.current_period is teleinfo.Period.HP
    assert frame.today_color is None


def test_normalize_tariff_period_fallback(teleinfo):
    """0xFF66/0x0010 fills period/color when PTEC gave nothing."""
    attributes = {0x0000: "BBR", 0x0300: 0, 0x0010: "HCJB"}
    frame = teleinfo.normalize(attributes, metering={0x0100: 1000})
    assert frame.mode is teleinfo.TicMode.HISTORIQUE
    assert frame.current_period is teleinfo.Period.HC
    assert frame.today_color is teleinfo.TempoColor.BLUE


def test_normalize_tariff_period_never_overrides_ptec(teleinfo):
    """The fallback only fills gaps; PTEC always wins."""
    attributes = {0x0000: "BBR", 0x0300: 0, 0x0010: "HCJB"}
    metering = {0x0020: "HPJR", 0x0100: 1000}
    frame = teleinfo.normalize(attributes, metering=metering)
    assert frame.current_period is teleinfo.Period.HP
    assert frame.today_color is teleinfo.TempoColor.RED


def test_normalize_tariff_period_unparseable(teleinfo):
    """An unrecognized 0x0010 content leaves period/color unknown."""
    attributes = {0x0000: "BBR", 0x0300: 0, 0x0010: "????"}
    frame = teleinfo.normalize(attributes, metering={0x0100: 1000})
    assert frame.current_period is None
    assert frame.today_color is None


def test_normalize_power_exceedance(teleinfo):
    """ADPS (0xFF66/0x0005) exposes the subscribed power exceedance warning."""
    attributes = {0x0000: "BBR", 0x0300: 0, 0x0005: 2300}
    frame = teleinfo.normalize(attributes, metering={0x0100: 1000})
    assert frame.power_exceedance_va == 2300

    del attributes[0x0005]
    frame = teleinfo.normalize(attributes, metering={0x0100: 1000})
    assert frame.power_exceedance_va is None


def test_normalize_linky_status(teleinfo):
    """MOTDETAT (0xFF66/0x0009) is exposed raw, uninterpreted."""
    attributes = {0x0000: "BBR", 0x0300: 0, 0x0009: "000000"}
    frame = teleinfo.normalize(attributes, metering={0x0100: 1000})
    assert frame.linky_status == "000000"

    del attributes[0x0009]
    frame = teleinfo.normalize(attributes, metering={0x0100: 1000})
    assert frame.linky_status is None


def test_normalize_standard_with_metering(teleinfo, standard_fixture):
    attributes = teleinfo.attributes_from_json(standard_fixture["attributes"])
    frame = teleinfo.normalize(attributes, metering={0x0100: 1000})
    assert frame.indexes_wh["EASD01"] == 123456  # from 0xFF66
    assert frame.indexes_wh["EASF01"] == 1000  # from Metering cluster
