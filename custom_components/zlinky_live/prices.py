"""Client for the CRE regulated electricity tariff open data CSVs.

This module intentionally has NO Home Assistant imports and no HTTP
library import: the actual HTTP transport is injected by the caller
through the ``FetchTextCallable`` signature, which keeps the module
testable in a plain venv. The integration layer wires in the real
transport.

The data source is the French energy regulator (CRE) open data portal:
one CSV per tariff option (Tempo, Base, Heures Creuses), semicolon
delimited, with French decimal commas and DD/MM/YYYY dates. An empty
DATE_FIN means the grid is still valid.
"""

from __future__ import annotations

import csv
import datetime
import io
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

_CRE_OPEN_DATA_ROOT = (
    "https://www.cre.fr/fileadmin/Documents/Open_data/Marches_de_detail"
)
TEMPO_URL = f"{_CRE_OPEN_DATA_ROOT}/Option_Tempo.csv"
BASE_URL = f"{_CRE_OPEN_DATA_ROOT}/Option_Base.csv"
HPHC_URL = f"{_CRE_OPEN_DATA_ROOT}/Option_HPHC.csv"

_OPTION_URLS = {
    "tempo": TEMPO_URL,
    "base": BASE_URL,
    "hphc": HPHC_URL,
}

# Mapping of prices_ttc key to TTC column name, per option. HT columns
# are intentionally not mapped: only TTC prices are kept.
_OPTION_PRICE_COLUMNS = {
    "tempo": {
        "hc_blue": "PART_VARIABLE_HCBleu_TTC",
        "hp_blue": "PART_VARIABLE_HPBleu_TTC",
        "hc_white": "PART_VARIABLE_HCBlanc_TTC",
        "hp_white": "PART_VARIABLE_HPBlanc_TTC",
        "hc_red": "PART_VARIABLE_HCRouge_TTC",
        "hp_red": "PART_VARIABLE_HPRouge_TTC",
    },
    "base": {
        "base": "PART_VARIABLE_TTC",
    },
    "hphc": {
        "hc": "PART_VARIABLE_HC_TTC",
        "hp": "PART_VARIABLE_HP_TTC",
    },
}

_DATE_FORMAT = "%d/%m/%Y"


@dataclass(frozen=True)
class PriceGrid:
    """One validity period of regulated prices for a given power."""

    option: str
    valid_from: datetime.date
    valid_to: datetime.date | None
    power_kva: int
    subscription_eur_year_ttc: float | None
    prices_ttc: dict[str, float]


class PriceError(Exception):
    """Fetch or parse failure."""


# fetch_text(url, request_headers) -> awaitable (status_code, body_text,
# response_headers). Request headers carry the conditional cache
# validator (If-Modified-Since); response headers let the book store
# the next validator (Last-Modified).
FetchTextCallable = Callable[
    [str, dict[str, str] | None], Awaitable[tuple[int, str, dict[str, str]]]
]


def _parse_decimal(raw: str | None) -> float | None:
    """Parse a French decimal comma value; empty or invalid gives None."""
    if raw is None:
        return None
    text = raw.strip()
    if not text:
        return None
    try:
        return float(text.replace(",", "."))
    except ValueError:
        return None


def _parse_date(raw: str | None) -> datetime.date | None:
    """Parse a DD/MM/YYYY date; empty or invalid gives None."""
    if raw is None:
        return None
    text = raw.strip()
    if not text:
        return None
    try:
        return datetime.datetime.strptime(text, _DATE_FORMAT).date()
    except ValueError:
        return None


def _header(headers: dict[str, str], name: str) -> str | None:
    """Case-insensitive response header lookup."""
    lowered = name.lower()
    for key, value in headers.items():
        if key.lower() == lowered:
            return value
    return None


def _parse_grids(option: str, text: str) -> list[PriceGrid]:
    """Parse one CSV payload into PriceGrid objects, skipping bad rows."""
    # The file may start with a UTF-8 BOM; a transport decoding with
    # plain utf-8 leaves it as a leading "\ufeff" character.
    if text.startswith("\ufeff"):
        text = text[1:]
    columns = _OPTION_PRICE_COLUMNS[option]
    grids: list[PriceGrid] = []
    reader = csv.DictReader(io.StringIO(text), delimiter=";")
    for row in reader:
        raw_power = (row.get("P_SOUSCRITE") or "").strip()
        try:
            power_kva = int(raw_power)
        except ValueError:
            continue
        valid_from = _parse_date(row.get("DATE_DEBUT"))
        if valid_from is None:
            continue
        prices_ttc: dict[str, float] = {}
        for key, column in columns.items():
            value = _parse_decimal(row.get(column))
            if value is not None:
                prices_ttc[key] = value
        grids.append(
            PriceGrid(
                option=option,
                valid_from=valid_from,
                valid_to=_parse_date(row.get("DATE_FIN")),
                power_kva=power_kva,
                subscription_eur_year_ttc=_parse_decimal(row.get("PART_FIXE_TTC")),
                prices_ttc=prices_ttc,
            )
        )
    return grids


def option_for_label(label: str | None) -> str | None:
    """Map a meter tariff label to an option, or None if unknown.

    Labels starting with "BBR" map to "tempo", "BASE" to "base" and
    "HC" to "hphc" (case-insensitive, surrounding space ignored).
    """
    if not label:
        return None
    text = label.strip().upper()
    if text.startswith("BBR"):
        return "tempo"
    if text.startswith("BASE"):
        return "base"
    if text.startswith("HC"):
        return "hphc"
    return None


def option_for_meter(
    label: str | None, has_color: bool, has_period: bool
) -> str | None:
    """Map meter data to a tariff option for price lookup.

    The tariff label (OPTARIF in history mode, LTARF in standard mode)
    is the primary source. Standard-mode LTARF labels like 'HP BLEUE'
    do not map, so fall back to what the meter reports: a Tempo color
    implies the tempo option, an HC/HP period implies hphc. Non-Tempo
    contracts never report colors, so the color fallback is safe.
    """
    option = option_for_label(label)
    if option is not None:
        return option
    if has_color:
        return "tempo"
    if has_period:
        return "hphc"
    return None


class PriceBook:
    """In-memory book of regulated price grids for the three options.

    All transport goes through the injected ``fetch_text`` callable.
    Individual option failures are tolerated and recorded in
    ``errors``; previously loaded grids are kept on failure. Loads are
    conditional: when a grid is already loaded, the book sends its
    Last-Modified validator and a 304 response keeps the grid without
    re-downloading or re-parsing the CSV.
    """

    def __init__(self, fetch_text: FetchTextCallable) -> None:
        self._fetch_text = fetch_text
        self._grids: dict[str, list[PriceGrid]] = {}
        self._validators: dict[str, str] = {}
        self.errors: dict[str, str] = {}

    async def async_load(self) -> None:
        """Fetch and parse the three CSVs, tolerating individual failures.

        Populates ``errors`` with one entry per failed option. Previously
        loaded grids are kept for options that fail, return no usable
        rows or answer 304 Not Modified, so a transient failure never
        wipes working price data. PriceError is raised only when nothing
        is available at all.
        """
        self.errors = {}
        grids: dict[str, list[PriceGrid]] = dict(self._grids)
        validators: dict[str, str] = dict(self._validators)
        for option, url in _OPTION_URLS.items():
            # Revalidate only when a grid is already loaded; a 304 then
            # means "unchanged" and the cached grid stays valid.
            request_headers = None
            if option in grids and option in validators:
                request_headers = {"If-Modified-Since": validators[option]}
            try:
                status, body, response_headers = await self._fetch_text(
                    url, request_headers
                )
                if status == 304 and option in grids:
                    continue
                if not 200 <= status < 300:
                    raise PriceError(f"HTTP status {status} for {url}")
                parsed = _parse_grids(option, body)
                if not parsed:
                    raise PriceError(f"No usable price rows in {url}")
                grids[option] = parsed
                validator = _header(response_headers, "Last-Modified")
                if validator:
                    validators[option] = validator
                else:
                    validators.pop(option, None)
            except Exception as err:
                self.errors[option] = str(err)
        if not grids:
            details = "; ".join(
                f"{option}: {message}" for option, message in self.errors.items()
            )
            raise PriceError(f"Could not load any price grid: {details}")
        self._grids = grids
        self._validators = validators

    def _select_grid(
        self, option: str, on: datetime.date, power_kva: int
    ) -> PriceGrid | None:
        """Return the matching grid with the latest valid_from, if any."""
        best: PriceGrid | None = None
        for grid in self._grids.get(option, []):
            if grid.power_kva != power_kva:
                continue
            if on < grid.valid_from:
                continue
            if grid.valid_to is not None and on > grid.valid_to:
                continue
            if best is None or grid.valid_from > best.valid_from:
                best = grid
        return best

    def price_for(
        self,
        option: str,
        on: datetime.date,
        power_kva: int,
        period: str,
        color: str | None,
    ) -> float | None:
        """Return the TTC price per kWh of the grid valid on ``on``.

        ``period`` is "hc", "hp" or "base"; ``color`` is "blue",
        "white", "red" or None. Returns None when no grid matches or
        the period/color key is absent from the grid.
        """
        grid = self._select_grid(option, on, power_kva)
        if grid is None:
            return None
        key = f"{period}_{color}" if color else period
        return grid.prices_ttc.get(key)

    def subscription_for(
        self, option: str, on: datetime.date, power_kva: int
    ) -> float | None:
        """Return the yearly subscription TTC of the matching grid."""
        grid = self._select_grid(option, on, power_kva)
        if grid is None:
            return None
        return grid.subscription_eur_year_ttc
