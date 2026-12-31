"""Pure teleinfo parsing for the LiXee ZLinky_TIC.

This module intentionally has NO Home Assistant imports so it can be
unit-tested outside of HA (loaded by file path in tests/conftest.py).

Attribute IDs come from the official ZHA quirk
(zhaquirks/lixee/zlinky.py, manufacturer cluster 0xFF66) and from the
ZLinky_TIC firmware docs (fairecasoimeme/Zlinky_TIC README, developer
synthesis) for the standard clusters (Metering 0x0702, Electrical
Measurement 0x0B04). The Metering/PTEC mapping was confirmed against
the author's live ZLinky on 2026-12-31.

Everything still marked "VERIFY" (standard-mode attributes) must be
confirmed against a real meter running in standard mode.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass, field
from datetime import date
from enum import Enum
from typing import Any

MANUFACTURER_CLUSTER_ID = 0xFF66

# --- Attribute IDs, manufacturer cluster 0xFF66 (from zhaquirks/lixee) ---
ATTR_TARIFF_OPTION = 0x0000  # history: OPTARIF / standard: NGTF (both modes)
ATTR_TOMORROW_COLOR = 0x0001  # history: DEMAIN (4 chars)
ATTR_HPHC_SCHEDULE = 0x0002  # history: HHPHC
ATTR_POWER_EXCEEDANCE = 0x0005  # history: ADPS, subscribed power exceedance
ATTR_LINKY_STATUS = 0x0009  # MOTDETAT (from v13, mode unspecified)
ATTR_TARIFF_PERIOD = 0x0010  # both modes (from v15)
ATTR_ACQUISITION_TIME = 0x0100  # both modes (from v7)
ATTR_LTARF = 0x0200  # standard: current tariff label
ATTR_NTARF = 0x0201  # standard: current tariff index number
ATTR_CURRENT_DATE = 0x0202  # standard: DATE
ATTR_EASD01 = 0x0203  # standard: active energy withdrawn indexes (Wh)
ATTR_EASD02 = 0x0204
ATTR_EASD03 = 0x0205
ATTR_EASD04 = 0x0206
ATTR_STGE = 0x0217  # standard: status register (8 hex chars)
ATTR_NJOURF = 0x0225  # standard: current calendar day number
ATTR_NJOURF_NEXT = 0x0226  # standard: next calendar day number
ATTR_PJOURF_NEXT = 0x0227  # standard: next day profile (98 chars)
ATTR_LINKY_MODE = 0x0300  # both modes (from v4)

EASD_ATTRS = {
    ATTR_EASD01: "EASD01",
    ATTR_EASD02: "EASD02",
    ATTR_EASD03: "EASD03",
    ATTR_EASD04: "EASD04",
}

# --- Standard ZCL clusters (source: ZLinky_TIC firmware docs) ---
ELECTRICAL_MEASUREMENT_CLUSTER_ID = 0x0B04
ATTR_APPARENT_POWER = 0x050F  # instantaneous apparent power, VA (confirmed live)

METERING_CLUSTER_ID = 0x0702
ATTR_METERING_PTEC = 0x0020  # history: PTEC, current period + color (4 chars)
ATTR_METERING_BASE_INDEX = 0x0000  # history non-Tempo: BASE index (Wh)

# History mode, Tempo contract: BBRx indexes on tier attributes (Wh).
# Confirmed from firmware docs + live sensor values on 2026-12-31.
TEMPO_HISTORY_INDEX_ATTRS = {
    0x0100: "BBRHCJB",  # blue off-peak
    0x0102: "BBRHPJB",  # blue peak
    0x0104: "BBRHCJW",  # white off-peak
    0x0106: "BBRHPJW",  # white peak
    0x0108: "BBRHCJR",  # red off-peak
    0x010A: "BBRHPJR",  # red peak
}

# Standard mode: EASF01..EASF10 supplier indexes on tier attributes (Wh).
STANDARD_EASF_ATTRS = {0x0100 + 2 * i: f"EASF{i + 1:02d}" for i in range(10)}

# History mode, non-Tempo contracts: the same tier attributes carry
# contract-dependent labels (LiXee firmware docs v9.0, developer summary
# table). Disambiguated by OPTARIF (0xFF66/0x0000).
HISTORY_BASE_INDEX_ATTRS = {ATTR_METERING_BASE_INDEX: "BASE"}
HISTORY_HCHP_INDEX_ATTRS = {0x0100: "HCHC", 0x0102: "HCHP"}
HISTORY_EJP_INDEX_ATTRS = {0x0100: "EJPHN", 0x0102: "EJPHPM"}

# Attributes that only exist in one mode (per the quirk's comments).
# 0x0000 (OPTARIF/NGTF), 0x0009, 0x0010 and 0x0100 exist in both modes
# and are therefore NOT mode signals.
STANDARD_ONLY_ATTRS = frozenset(range(0x0200, 0x0229))
HISTORY_ONLY_ATTRS = frozenset(
    {0x0001, 0x0002, 0x0003, 0x0004, 0x0005, 0x0006, 0x0007, 0x0008}
)

# VERIFY: linky_mode (0x0300) enum values against real hardware.
LINKY_MODE_VALUES = {0: "historique", 1: "standard"}


class TicMode(Enum):
    HISTORIQUE = "historique"
    STANDARD = "standard"
    UNKNOWN = "unknown"


class TempoColor(Enum):
    BLUE = "blue"
    WHITE = "white"
    RED = "red"


class Period(Enum):
    HC = "HC"
    HP = "HP"


_COLOR_KEYWORDS = {
    "BLEU": TempoColor.BLUE,
    "BLAN": TempoColor.WHITE,
    "ROUG": TempoColor.RED,
}

# VERIFY: STGE bit mapping against the Enedis doc and a real meter.
# Assumed layout: bits 0-1 = today's color, bits 2-3 = tomorrow's color,
# with 01 = blue, 10 = white, 11 = red.
_STGE_COLOR_BITS = {
    0b01: TempoColor.BLUE,
    0b10: TempoColor.WHITE,
    0b11: TempoColor.RED,
}


def attributes_from_json(raw: dict[str, Any]) -> dict[int, Any]:
    """Convert a fixture/JSON attribute dict (0x-prefixed hex keys) to int keys."""
    result: dict[int, Any] = {}
    for key, value in raw.items():
        result[int(key, 16) if isinstance(key, str) else int(key)] = value
    return result


def _attr_int(attributes: dict[int, Any], attr_id: int) -> int | None:
    value = attributes.get(attr_id)
    if value is None:
        return None
    if isinstance(value, int):
        return value
    try:
        return int(str(value), 0)
    except ValueError:
        return None


def _attr_str(attributes: dict[int, Any], attr_id: int) -> str | None:
    value = attributes.get(attr_id)
    if value is None:
        return None
    if isinstance(value, (bytes, bytearray)):
        # Some firmware answers string attributes with raw bytes.
        return bytes(value).decode("ascii", errors="ignore").strip("\x00").strip()
    return str(value).strip()


def _ptec_history_signal(metering: dict[int, Any]) -> bool:
    """True when the metering cluster carries a history-mode PTEC label.

    PTEC only exists in history mode, so it is a decisive signal - the v2
    firmware answers standard-mode attributes too, which makes plain field
    presence ambiguous.
    """
    text = _attr_str(metering, ATTR_METERING_PTEC)
    if not text:
        return False
    upper = text.upper().strip()
    period, color = parse_ptec(upper)
    return period is not None or color is not None or upper == "BASE"


def _has_values(attributes: dict[int, Any], attr_ids) -> bool:
    """True when any of `attr_ids` holds a meaningful value.

    The v2 firmware answers the other mode's attributes with zeros, empty
    strings or null bytes - those must not count as presence signals.
    """
    for attr_id in attr_ids:
        value = attributes.get(attr_id)
        if value is None or value == "":
            continue
        if isinstance(value, (int, float)) and value == 0:
            continue
        if isinstance(value, (bytes, bytearray)) and not any(value):
            continue
        return True
    return False


def detect_mode(
    attributes: dict[int, Any], metering: dict[int, Any] | None = None
) -> TicMode:
    """Detect the TIC mode from the present attributes.

    Signal priority: PTEC on the metering cluster (history-only label),
    then the linky_mode attribute (0x0300) explicit hint, then value-aware
    field presence (history first: the v2 firmware exposes both attribute
    sets, so presence alone cannot disambiguate).
    """
    if metering and _ptec_history_signal(metering):
        return TicMode.HISTORIQUE
    hint = _attr_int(attributes, ATTR_LINKY_MODE)
    if hint is not None:
        name = LINKY_MODE_VALUES.get(hint)
        if name == "standard":
            return TicMode.STANDARD
        if name == "historique":
            return TicMode.HISTORIQUE
    if _has_values(attributes, HISTORY_ONLY_ATTRS):
        return TicMode.HISTORIQUE
    if _has_values(attributes, STANDARD_ONLY_ATTRS):
        return TicMode.STANDARD
    return TicMode.UNKNOWN


def parse_color_text(text: str | None) -> TempoColor | None:
    """Parse a Tempo color from a teleinfo string (DEMAIN, LTARF, ...)."""
    if not text:
        return None
    upper = text.upper()
    for keyword, color in _COLOR_KEYWORDS.items():
        if keyword in upper:
            return color
    return None


def parse_period_text(text: str | None) -> Period | None:
    """Parse the current tariff period (HC/HP) from a teleinfo string."""
    if not text:
        return None
    upper = text.upper()
    if upper.startswith("HP") or "PLEINE" in upper:
        return Period.HP
    if upper.startswith("HC") or "CREUSE" in upper:
        return Period.HC
    return None


def decode_stge(value: str | int | None) -> tuple[TempoColor | None, TempoColor | None]:
    """Decode the STGE status register into (today_color, tomorrow_color)."""
    if value is None:
        return None, None
    if isinstance(value, int):
        register = value
    else:
        try:
            register = int(str(value).strip(), 16)
        except ValueError:
            return None, None
    today = _STGE_COLOR_BITS.get(register & 0b11)
    tomorrow = _STGE_COLOR_BITS.get((register >> 2) & 0b11)
    return today, tomorrow


def parse_ptec(text: str | None) -> tuple[Period | None, TempoColor | None]:
    """Parse history-mode PTEC into (period, color).

    PTEC is 4 chars and encodes both: 'HPJR' = peak/red, 'HCJB' = off-peak/blue,
    'HCJW' = off-peak/white. 'BASE' -> (None, None), 'HC'/'HP' -> (period, None).
    """
    if not text:
        return None, None
    upper = text.upper().strip()
    period = parse_period_text(upper)
    color = None
    if upper.endswith("JB"):
        color = TempoColor.BLUE
    elif upper.endswith("JW"):
        color = TempoColor.WHITE
    elif upper.endswith("JR"):
        color = TempoColor.RED
    return period, color


def history_index_attrs(tariff_label: str | None) -> dict[int, str]:
    """Return the history-mode metering index map for an OPTARIF label.

    Prefix matching tolerates truncated labels like 'BBR('; an unknown or
    missing label yields an empty map rather than mislabeled indexes.
    """
    text = (tariff_label or "").strip().upper().rstrip("(")
    if text.startswith("BBR"):
        return TEMPO_HISTORY_INDEX_ATTRS
    if text.startswith("BASE"):
        return HISTORY_BASE_INDEX_ATTRS
    if text.startswith("HC"):
        return HISTORY_HCHP_INDEX_ATTRS
    if text.startswith("EJP"):
        return HISTORY_EJP_INDEX_ATTRS
    return {}


def parse_metering_indexes(
    attributes: dict[int, Any],
    mode: TicMode,
    tariff_label: str | None = None,
) -> dict[str, int]:
    """Extract energy indexes (Wh) from raw Metering cluster (0x0702) attributes.

    History mode: labels depend on the contract, disambiguated by the
    OPTARIF tariff label (Tempo BBRx, BASE, HCHC/HCHP, EJPHN/EJPHPM).
    Standard mode: EASFxx labels.
    """
    if mode is TicMode.STANDARD:
        mapping = STANDARD_EASF_ATTRS
    elif mode is TicMode.HISTORIQUE:
        mapping = history_index_attrs(tariff_label)
    else:
        return {}
    indexes: dict[str, int] = {}
    for attr_id, label in mapping.items():
        value = _attr_int(attributes, attr_id)
        if value is not None:
            indexes[label] = value
    return indexes


@dataclass
class NormalizedFrame:
    """Canonical view of one ZLinky attribute set, whatever the TIC mode."""

    mode: TicMode
    today_color: TempoColor | None = None
    tomorrow_color: TempoColor | None = None
    current_period: Period | None = None
    tariff_label: str | None = None
    apparent_power_va: int | None = None
    indexes_wh: dict[str, int] = field(default_factory=dict)
    raw_attributes: dict[int, Any] = field(default_factory=dict)
    # Set by the integration layer when RTE data is merged in.
    tomorrow_color_source: str | None = None  # "meter" or "rte"
    coherence: str | None = None  # "ok" | "mismatch" (meter vs RTE today color)
    days_remaining: dict[str, int] | None = None  # red/white/blue season quotas
    price_eur_kwh: float | None = None  # current TTC price, set by the price layer
    subscription_eur_year: float | None = None  # yearly subscription TTC, price layer
    power_exceedance_va: int | None = None  # history ADPS warning value
    linky_status: str | None = None  # MOTDETAT raw status word (from v13)


def normalize(
    attributes: dict[int, Any],
    metering: dict[int, Any] | None = None,
    electrical: dict[int, Any] | None = None,
) -> NormalizedFrame:
    """Normalize raw attribute dicts into a NormalizedFrame.

    `attributes` are the 0xFF66 manufacturer cluster attributes (int keys);
    `metering` are the optional Metering cluster (0x0702) attributes, which
    carry the energy indexes and (history mode) PTEC; `electrical` are the
    optional Electrical Measurement cluster (0x0B04) attributes (apparent
    power).
    """
    mode = detect_mode(attributes, metering)
    frame = NormalizedFrame(mode=mode, raw_attributes=dict(attributes))

    if mode is TicMode.STANDARD:
        ltarif = _attr_str(attributes, ATTR_LTARF)
        frame.tariff_label = ltarif
        frame.today_color = parse_color_text(ltarif)
        frame.current_period = parse_period_text(ltarif)
        stge_today, frame.tomorrow_color = decode_stge(attributes.get(ATTR_STGE))
        # Cross-check/fallback: today's color from STGE bits 0-1 if LTARF is missing.
        if frame.today_color is None:
            frame.today_color = stge_today
        for attr_id, name in EASD_ATTRS.items():
            value = _attr_int(attributes, attr_id)
            if value is not None:
                frame.indexes_wh[name] = value
        if metering:
            frame.indexes_wh.update(parse_metering_indexes(metering, mode))
    elif mode is TicMode.HISTORIQUE:
        label = _attr_str(attributes, ATTR_TARIFF_OPTION)
        # Firmware quirk: OPTARIF can come back truncated like 'BBR('.
        frame.tariff_label = label.rstrip("(") if label else label
        frame.tomorrow_color = parse_color_text(
            _attr_str(attributes, ATTR_TOMORROW_COLOR)
        )
        if metering:
            frame.indexes_wh.update(
                parse_metering_indexes(metering, mode, frame.tariff_label)
            )

    if metering and mode is not TicMode.STANDARD:
        # PTEC (0x0702/0x0020) gives today's period + color directly
        # (history mode). Parse it whenever present: a fast poll may not
        # have manufacturer data yet, leaving the mode unknown.
        period, color = parse_ptec(_attr_str(metering, ATTR_METERING_PTEC))
        if period is not None:
            frame.current_period = period
        if color is not None:
            frame.today_color = color

    # Fallback period/color source: linky_tariff_period (0xFF66/0x0010,
    # firmware v15+). VERIFY: exact content format against a real meter.
    # Parsed with the same tolerant helpers and only used when the primary
    # sources (PTEC in history mode, LTARF/STGE in standard mode) gave
    # nothing, so it can never override meter-direct data.
    if frame.current_period is None or frame.today_color is None:
        text = _attr_str(attributes, ATTR_TARIFF_PERIOD)
        period, color = parse_ptec(text)
        if frame.current_period is None and period is not None:
            frame.current_period = period
        if frame.today_color is None:
            if color is None:
                color = parse_color_text(text)
            if color is not None:
                frame.today_color = color

    # ADPS (history only): subscribed power exceedance warning. VERIFY:
    # unit (VA per the Enedis teleinfo doc) and reset behavior against a
    # real meter. 0 means no active exceedance.
    value = _attr_int(attributes, ATTR_POWER_EXCEEDANCE)
    if value is not None:
        frame.power_exceedance_va = value

    # MOTDETAT (from v13): raw 6-char Linky status word, exposed as-is
    # (bit semantics not interpreted).
    status = _attr_str(attributes, ATTR_LINKY_STATUS)
    if status:
        frame.linky_status = status

    if electrical:
        value = _attr_int(electrical, ATTR_APPARENT_POWER)
        if value is not None:
            frame.apparent_power_va = value
    return frame


# --- Tempo season quotas (EDF Tempo contract, season runs Sep 1 to Aug 31) ---


def season_start(today: date) -> date:
    """Start of the Tempo season containing `today` (September 1)."""
    year = today.year if today.month >= 9 else today.year - 1
    return date(year, 9, 1)


def blue_day_quota(start: date) -> int:
    """Blue days per season: 301 when the season contains a Feb 29, else 300."""
    return 301 if calendar.isleap(start.year + 1) else 300


def days_remaining(days: dict[date, TempoColor], today: date) -> dict[str, int] | None:
    """Remaining red/white/blue days for the current season.

    Returns None when the season history in `days` is incomplete (every day
    from the season start up to yesterday must be present), because the
    counters would otherwise be wrong.
    """
    start = season_start(today)
    expected = (today - start).days
    present = sum(1 for day in days if start <= day < today)
    if present < expected:
        return None
    elapsed = {"red": 0, "white": 0, "blue": 0}
    for day, color in days.items():
        if start <= day < today:
            elapsed[color.value] += 1
    quotas = {"red": 22, "white": 43, "blue": blue_day_quota(start)}
    return {name: max(quota - elapsed[name], 0) for name, quota in quotas.items()}
