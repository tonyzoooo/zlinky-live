"""Pure teleinfo parsing for the LiXee ZLinky_TIC.

This module intentionally has NO Home Assistant imports so it can be
unit-tested outside of HA (loaded by file path in tests/conftest.py).

Attribute IDs come from the official ZHA quirk
(zhaquirks/lixee/zlinky.py, manufacturer cluster 0xFF66).

Everything marked "VERIFY" must be confirmed against a real meter
capture during phase 0 (see scripts/capture_fixtures.md).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

MANUFACTURER_CLUSTER_ID = 0xFF66

# --- Attribute IDs (from zhaquirks/lixee/zlinky.py) ---
ATTR_TARIFF_OPTION = 0x0000        # history: OPTARIF / standard: NGTF (both modes)
ATTR_TOMORROW_COLOR = 0x0001       # history: DEMAIN (4 chars)
ATTR_HPHC_SCHEDULE = 0x0002        # history: HHPHC
ATTR_LINKY_STATUS = 0x0009         # MOTDETAT (from v13, mode unspecified)
ATTR_TARIFF_PERIOD = 0x0010        # both modes (from v15)
ATTR_ACQUISITION_TIME = 0x0100     # both modes (from v7)
ATTR_LTARF = 0x0200                # standard: current tariff label
ATTR_NTARF = 0x0201                # standard: current tariff index number
ATTR_CURRENT_DATE = 0x0202         # standard: DATE
ATTR_EASD01 = 0x0203               # standard: active energy withdrawn indexes (Wh)
ATTR_EASD02 = 0x0204
ATTR_EASD03 = 0x0205
ATTR_EASD04 = 0x0206
ATTR_STGE = 0x0217                 # standard: status register (8 hex chars)
ATTR_NJOURF = 0x0225               # standard: current calendar day number
ATTR_NJOURF_NEXT = 0x0226          # standard: next calendar day number
ATTR_PJOURF_NEXT = 0x0227          # standard: next day profile (98 chars)
ATTR_LINKY_MODE = 0x0300           # both modes (from v4)

EASD_ATTRS = {
    ATTR_EASD01: "EASD01",
    ATTR_EASD02: "EASD02",
    ATTR_EASD03: "EASD03",
    ATTR_EASD04: "EASD04",
}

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
    return str(value).strip()


def detect_mode(attributes: dict[int, Any]) -> TicMode:
    """Detect the TIC mode from the set of present attributes.

    Field presence is the primary signal (robust to firmware differences);
    the linky_mode attribute (0x0300) is only a fallback hint.
    """
    present = set(attributes)
    if present & STANDARD_ONLY_ATTRS:
        return TicMode.STANDARD
    if present & HISTORY_ONLY_ATTRS:
        return TicMode.HISTORIQUE
    hint = _attr_int(attributes, ATTR_LINKY_MODE)
    if hint is not None:
        name = LINKY_MODE_VALUES.get(hint)
        if name == "standard":
            return TicMode.STANDARD
        if name == "historique":
            return TicMode.HISTORIQUE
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


@dataclass
class NormalizedFrame:
    """Canonical view of one ZLinky attribute set, whatever the TIC mode."""

    mode: TicMode
    today_color: TempoColor | None = None
    tomorrow_color: TempoColor | None = None
    current_period: Period | None = None
    tariff_label: str | None = None
    indexes_wh: dict[str, int] = field(default_factory=dict)
    raw_attributes: dict[int, Any] = field(default_factory=dict)


def normalize(attributes: dict[int, Any]) -> NormalizedFrame:
    """Normalize a raw 0xFF66 attribute dict (int keys) into a NormalizedFrame."""
    mode = detect_mode(attributes)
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
    elif mode is TicMode.HISTORIQUE:
        frame.tariff_label = _attr_str(attributes, ATTR_TARIFF_OPTION)
        frame.tomorrow_color = parse_color_text(
            _attr_str(attributes, ATTR_TOMORROW_COLOR)
        )
        # Today's color is NOT present in a single history-mode frame:
        # the integration derives it from yesterday's persisted DEMAIN
        # or falls back to the RTE calendar (phase 2).
        frame.today_color = None
    return frame
