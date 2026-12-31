"""Tests for the CRE regulated price book (pure venv, no HA needed)."""

from __future__ import annotations

import asyncio
from datetime import date

import pytest

from custom_components.zlinky_live import prices

TEMPO_HEADER = [
    "DATE_DEBUT",
    "DATE_FIN",
    "P_SOUSCRITE",
    "PART_FIXE_HT",
    "PART_FIXE_TTC",
    "PART_VARIABLE_HCBleu_HT",
    "PART_VARIABLE_HCBleu_TTC",
    "PART_VARIABLE_HPBleu_HT",
    "PART_VARIABLE_HPBleu_TTC",
    "PART_VARIABLE_HCBlanc_HT",
    "PART_VARIABLE_HCBlanc_TTC",
    "PART_VARIABLE_HPBlanc_HT",
    "PART_VARIABLE_HPBlanc_TTC",
    "PART_VARIABLE_HCRouge_HT",
    "PART_VARIABLE_HCRouge_TTC",
    "PART_VARIABLE_HPRouge_HT",
    "PART_VARIABLE_HPRouge_TTC",
]

BASE_HEADER = [
    "DATE_DEBUT",
    "DATE_FIN",
    "P_SOUSCRITE",
    "PART_FIXE_HT",
    "PART_FIXE_TTC",
    "PART_VARIABLE_HT",
    "PART_VARIABLE_TTC",
]

HPHC_HEADER = [
    "DATE_DEBUT",
    "DATE_FIN",
    "P_SOUSCRITE",
    "PART_FIXE_HT",
    "PART_FIXE_TTC",
    "PART_VARIABLE_HC_HT",
    "PART_VARIABLE_HC_TTC",
    "PART_VARIABLE_HP_HT",
    "PART_VARIABLE_HP_TTC",
]

# (HT, TTC) pairs in Tempo column order: hc/hp x blue/white/red.
# HT values deliberately differ from TTC to prove only TTC is kept.
TEMPO_OLD_PAIRS = [
    ("0,0575", "0,1075"),  # hc blue
    ("0,0744", "0,1278"),  # hp blue
    ("0,0846", "0,1400"),  # hc white
    ("0,1074", "0,1674"),  # hp white
    ("0,1480", "0,2161"),  # hc red
    ("0,4026", "0,5216"),  # hp red
]
TEMPO_NEW_PAIRS = [
    ("0,0600", "0,1100"),
    ("0,0800", "0,1300"),
    ("0,0900", "0,1450"),
    ("0,1100", "0,1700"),
    ("0,1500", "0,2200"),
    ("0,4100", "0,5300"),
]


class FakeFetch:
    """Duck-typed fetch callable returning canned responses per URL.

    A response is a (status, body) or (status, body, headers) tuple, or
    an Exception instance raised to simulate a transport error. Records
    every requested URL and its request headers.
    """

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.request_headers: list[dict[str, str] | None] = []
        self.responses: dict[str, tuple | Exception] = {}

    async def __call__(
        self, url: str, headers: dict[str, str] | None = None
    ) -> tuple[int, str, dict[str, str]]:
        self.calls.append(url)
        self.request_headers.append(headers)
        response = self.responses.get(url, (404, "not found"))
        if isinstance(response, Exception):
            raise response
        if len(response) == 2:
            status, body = response
            return status, body, {}
        return response


def _csv_text(header: list[str], rows: list[list[str]]) -> str:
    """Assemble a semicolon delimited CSV payload with CRLF endings."""
    lines = [";".join(header)]
    lines.extend(";".join(row) for row in rows)
    return "\r\n".join(lines) + "\r\n"


def _tempo_row(
    debut: str,
    fin: str,
    power: int | str,
    fixe_ht: str,
    fixe_ttc: str,
    pairs: list[tuple[str, str]],
) -> list[str]:
    """Build a Tempo row from (HT, TTC) price pairs in column order."""
    row = [debut, fin, str(power), fixe_ht, fixe_ttc]
    for ht, ttc in pairs:
        row.extend([ht, ttc])
    return row


def _base_row(
    debut: str, fin: str, power: int, fixe_ttc: str, var_ht: str, var_ttc: str
) -> list[str]:
    return [debut, fin, str(power), "", fixe_ttc, var_ht, var_ttc]


def _hphc_row(
    debut: str,
    fin: str,
    power: int,
    fixe_ttc: str,
    hc_ht: str,
    hc_ttc: str,
    hp_ht: str,
    hp_ttc: str,
) -> list[str]:
    return [debut, fin, str(power), "", fixe_ttc, hc_ht, hc_ttc, hp_ht, hp_ttc]


def _tempo_payload() -> str:
    """Two powers (9 and 12 kVA) times two validity periods."""
    return _csv_text(
        TEMPO_HEADER,
        [
            _tempo_row(
                "01/08/2024",
                "31/07/2025",
                9,
                "92,04",
                "116,24",
                TEMPO_OLD_PAIRS,
            ),
            _tempo_row(
                "01/08/2024",
                "31/07/2025",
                12,
                "141,12",
                "181,98",
                TEMPO_OLD_PAIRS,
            ),
            _tempo_row("01/08/2025", "", 9, "95,00", "120,00", TEMPO_NEW_PAIRS),
            _tempo_row("01/08/2025", "", 12, "145,00", "185,00", TEMPO_NEW_PAIRS),
        ],
    )


def _base_payload() -> str:
    return _csv_text(
        BASE_HEADER,
        [
            _base_row("01/08/2024", "31/07/2025", 9, "96,97", "0,0848", "0,1287"),
            _base_row("01/08/2025", "", 9, "100,00", "0,0900", "0,1300"),
        ],
    )


def _hphc_payload() -> str:
    return _csv_text(
        HPHC_HEADER,
        [
            _hphc_row(
                "01/08/2024",
                "31/07/2025",
                9,
                "119,73",
                "0,0578",
                "0,0964",
                "0,0935",
                "0,1391",
            ),
            _hphc_row(
                "01/08/2025",
                "",
                9,
                "125,00",
                "0,0600",
                "0,1000",
                "0,0950",
                "0,1400",
            ),
        ],
    )


def _make_book(
    tempo: tuple[int, str] | Exception | None = None,
    base: tuple[int, str] | Exception | None = None,
    hphc: tuple[int, str] | Exception | None = None,
) -> tuple[prices.PriceBook, FakeFetch]:
    """Build a PriceBook backed by a FakeFetch with standard payloads."""
    fetch = FakeFetch()
    fetch.responses[prices.TEMPO_URL] = (
        tempo if tempo is not None else (200, _tempo_payload())
    )
    fetch.responses[prices.BASE_URL] = (
        base if base is not None else (200, _base_payload())
    )
    fetch.responses[prices.HPHC_URL] = (
        hphc if hphc is not None else (200, _hphc_payload())
    )
    return prices.PriceBook(fetch), fetch


def test_tempo_parsing_builds_price_grids():
    book, fetch = _make_book()
    asyncio.run(book.async_load())
    assert book.errors == {}
    assert set(fetch.calls) == {
        prices.TEMPO_URL,
        prices.BASE_URL,
        prices.HPHC_URL,
    }
    # White-box peek at the parsed grids.
    grids = book._grids["tempo"]
    assert [(g.valid_from, g.valid_to, g.power_kva) for g in grids] == [
        (date(2024, 8, 1), date(2025, 7, 31), 9),
        (date(2024, 8, 1), date(2025, 7, 31), 12),
        (date(2025, 8, 1), None, 9),
        (date(2025, 8, 1), None, 12),
    ]
    # Decimal commas parsed, HT values ignored, only TTC kept.
    assert grids[0] == prices.PriceGrid(
        option="tempo",
        valid_from=date(2024, 8, 1),
        valid_to=date(2025, 7, 31),
        power_kva=9,
        subscription_eur_year_ttc=116.24,
        prices_ttc={
            "hc_blue": 0.1075,
            "hp_blue": 0.1278,
            "hc_white": 0.14,
            "hp_white": 0.1674,
            "hc_red": 0.2161,
            "hp_red": 0.5216,
        },
    )
    assert grids[2].prices_ttc == {
        "hc_blue": 0.11,
        "hp_blue": 0.13,
        "hc_white": 0.145,
        "hp_white": 0.17,
        "hc_red": 0.22,
        "hp_red": 0.53,
    }
    assert grids[2].subscription_eur_year_ttc == 120.0
    assert grids[3].subscription_eur_year_ttc == 185.0


def test_empty_date_fin_means_ongoing_grid():
    book, _ = _make_book()
    asyncio.run(book.async_load())
    ongoing = [g for g in book._grids["tempo"] if g.valid_to is None]
    assert len(ongoing) == 2
    assert all(g.valid_from == date(2025, 8, 1) for g in ongoing)
    # An ongoing grid still answers far in the future.
    assert book.price_for("tempo", date(2035, 1, 1), 9, "hc", "blue") == 0.11


def test_price_for_selects_grid_valid_on_date():
    book, _ = _make_book()
    asyncio.run(book.async_load())
    # Past grid vs current grid.
    assert book.price_for("tempo", date(2025, 1, 15), 9, "hc", "blue") == 0.1075
    assert book.price_for("tempo", date(2026, 1, 15), 9, "hc", "blue") == 0.11
    # Boundary dates are inclusive on both ends.
    assert book.price_for("tempo", date(2025, 7, 31), 9, "hc", "blue") == 0.1075
    assert book.price_for("tempo", date(2025, 8, 1), 9, "hc", "blue") == 0.11


def test_price_for_latest_valid_from_wins_on_overlap():
    overlap_pairs = [
        ("0,0700", "0,1200"),
        ("0,0900", "0,1400"),
        ("0,1000", "0,1500"),
        ("0,1200", "0,1800"),
        ("0,1600", "0,2300"),
        ("0,4200", "0,5400"),
    ]
    payload = _csv_text(
        TEMPO_HEADER,
        [
            _tempo_row("01/08/2025", "", 9, "", "120,00", TEMPO_NEW_PAIRS),
            _tempo_row("01/01/2026", "", 9, "", "130,00", overlap_pairs),
        ],
    )
    book, _ = _make_book(tempo=(200, payload))
    asyncio.run(book.async_load())
    # Before the overlap, the older grid answers.
    assert book.price_for("tempo", date(2025, 9, 1), 9, "hc", "blue") == 0.11
    # On the overlap, the latest valid_from wins.
    assert book.price_for("tempo", date(2026, 6, 1), 9, "hc", "blue") == 0.12
    assert book.subscription_for("tempo", date(2026, 6, 1), 9) == 130.0


def test_price_for_returns_none_when_nothing_matches():
    book, _ = _make_book()
    asyncio.run(book.async_load())
    on = date(2026, 1, 15)
    # Unknown power.
    assert book.price_for("tempo", on, 42, "hc", "blue") is None
    # Unknown option.
    assert book.price_for("ejp", on, 9, "hc", "blue") is None
    # Date before all grids.
    assert book.price_for("tempo", date(2020, 1, 1), 9, "hc", "blue") is None
    # Unknown period/color key.
    assert book.price_for("tempo", on, 9, "hc", "green") is None
    # Date after a closed grid with no successor.
    closed_only = _csv_text(
        TEMPO_HEADER,
        [_tempo_row("01/08/2024", "31/07/2025", 9, "", "116,24", TEMPO_OLD_PAIRS)],
    )
    book2, _ = _make_book(tempo=(200, closed_only))
    asyncio.run(book2.async_load())
    assert book2.price_for("tempo", date(2026, 1, 1), 9, "hc", "blue") is None
    assert book2.subscription_for("tempo", date(2026, 1, 1), 9) is None


def test_tempo_price_keys_map_to_right_columns():
    book, _ = _make_book()
    asyncio.run(book.async_load())
    on = date(2026, 1, 15)
    expected = {
        ("hc", "blue"): 0.11,
        ("hp", "blue"): 0.13,
        ("hc", "white"): 0.145,
        ("hp", "white"): 0.17,
        ("hc", "red"): 0.22,
        ("hp", "red"): 0.53,
    }
    for (period, color), value in expected.items():
        assert book.price_for("tempo", on, 9, period, color) == value


def test_hphc_and_base_price_keys():
    book, _ = _make_book()
    asyncio.run(book.async_load())
    on = date(2026, 1, 15)
    assert book.price_for("hphc", on, 9, "hc", None) == 0.10
    assert book.price_for("hphc", on, 9, "hp", None) == 0.14
    assert book.price_for("base", on, 9, "base", None) == 0.13
    # Past grids still answer for past dates.
    past = date(2025, 1, 15)
    assert book.price_for("hphc", past, 9, "hc", None) == 0.0964
    assert book.price_for("hphc", past, 9, "hp", None) == 0.1391
    assert book.price_for("base", past, 9, "base", None) == 0.1287


def test_subscription_for_returns_part_fixe_ttc():
    book, _ = _make_book()
    asyncio.run(book.async_load())
    on = date(2026, 1, 15)
    assert book.subscription_for("tempo", on, 9) == 120.0
    assert book.subscription_for("tempo", on, 12) == 185.0
    assert book.subscription_for("tempo", date(2025, 1, 15), 9) == 116.24
    assert book.subscription_for("base", on, 9) == 100.0
    assert book.subscription_for("hphc", on, 9) == 125.0
    assert book.subscription_for("tempo", on, 42) is None
    assert book.subscription_for("ejp", on, 9) is None


def test_option_for_label():
    assert prices.option_for_label("BBR(") == "tempo"
    assert prices.option_for_label("BBRHPJB") == "tempo"
    assert prices.option_for_label("  bbrxxx  ") == "tempo"
    assert prices.option_for_label("base") == "base"
    assert prices.option_for_label("BASE") == "base"
    assert prices.option_for_label("HC..") == "hphc"
    assert prices.option_for_label("  hCxxx ") == "hphc"
    assert prices.option_for_label(None) is None
    assert prices.option_for_label("") is None
    assert prices.option_for_label("garbage") is None
    assert prices.option_for_label("EJPH") is None


def test_async_load_records_error_and_continues_on_one_failure():
    book, _ = _make_book(tempo=(500, "server error"))
    asyncio.run(book.async_load())
    assert set(book.errors) == {"tempo"}
    assert "500" in book.errors["tempo"]
    # The other options are still loaded and answer queries.
    on = date(2026, 1, 15)
    assert book.price_for("base", on, 9, "base", None) == 0.13
    assert book.price_for("hphc", on, 9, "hc", None) == 0.10
    assert book.price_for("tempo", on, 9, "hc", "blue") is None


def test_async_load_records_transport_error_and_continues():
    book, _ = _make_book(tempo=OSError("network unreachable"))
    asyncio.run(book.async_load())
    assert set(book.errors) == {"tempo"}
    assert "network unreachable" in book.errors["tempo"]
    assert book.price_for("base", date(2026, 1, 15), 9, "base", None) == 0.13


def test_non_2xx_status_is_a_failure_for_that_option():
    book, _ = _make_book(base=(301, "moved permanently"))
    asyncio.run(book.async_load())
    assert set(book.errors) == {"base"}
    assert "301" in book.errors["base"]
    assert book.price_for("base", date(2026, 1, 15), 9, "base", None) is None
    assert book.price_for("tempo", date(2026, 1, 15), 9, "hc", "blue") == 0.11


def test_async_load_raises_price_error_when_all_fail():
    book, _ = _make_book(
        tempo=OSError("network unreachable"),
        base=(500, "server error"),
        hphc=(404, "not found"),
    )
    with pytest.raises(prices.PriceError):
        asyncio.run(book.async_load())
    assert set(book.errors) == {"tempo", "base", "hphc"}


def test_empty_price_cells_are_skipped_for_those_keys():
    row = _tempo_row("01/08/2025", "", 9, "", "120,00", TEMPO_NEW_PAIRS)
    row[6] = ""  # PART_VARIABLE_HCBleu_TTC left empty.
    no_fixe = _tempo_row("01/08/2025", "", 12, "", "", TEMPO_NEW_PAIRS)
    payload = _csv_text(TEMPO_HEADER, [row, no_fixe])
    book, _ = _make_book(tempo=(200, payload))
    asyncio.run(book.async_load())
    on = date(2026, 1, 15)
    assert book.price_for("tempo", on, 9, "hc", "blue") is None
    assert book.price_for("tempo", on, 9, "hp", "blue") == 0.13
    # Empty PART_FIXE_TTC gives a None subscription but keeps prices.
    assert book.subscription_for("tempo", on, 12) is None
    assert book.price_for("tempo", on, 12, "hc", "blue") == 0.11


def test_malformed_rows_are_skipped():
    payload = _csv_text(
        TEMPO_HEADER,
        [
            _tempo_row("not-a-date", "", 9, "", "120,00", TEMPO_NEW_PAIRS),
            _tempo_row("01/08/2025", "", "abc", "", "120,00", TEMPO_NEW_PAIRS),
            ["01/08/2025", "", "6"],  # Short row, missing price cells.
            _tempo_row("01/08/2025", "", 9, "", "120,00", TEMPO_NEW_PAIRS),
        ],
    )
    book, _ = _make_book(tempo=(200, payload))
    asyncio.run(book.async_load())
    grids = book._grids["tempo"]
    assert [g.power_kva for g in grids] == [6, 9]
    assert grids[0].prices_ttc == {}
    assert grids[0].subscription_eur_year_ttc is None


def test_utf8_bom_prefix_is_tolerated():
    payload = "\ufeff" + _tempo_payload()
    book, _ = _make_book(tempo=(200, payload))
    asyncio.run(book.async_load())
    assert book.errors == {}
    assert book.price_for("tempo", date(2026, 1, 15), 9, "hc", "blue") == 0.11


def test_failed_reload_keeps_previous_grids():
    """A total failure on a later load must not wipe working prices."""
    book, fetch = _make_book()
    asyncio.run(book.async_load())
    on = date(2026, 1, 15)
    assert book.price_for("tempo", on, 9, "hc", "blue") == 0.11

    fetch.responses[prices.TEMPO_URL] = OSError("network unreachable")
    fetch.responses[prices.BASE_URL] = (500, "server error")
    fetch.responses[prices.HPHC_URL] = (404, "not found")
    # No PriceError: previous grids are still available.
    asyncio.run(book.async_load())
    assert set(book.errors) == {"tempo", "base", "hphc"}
    assert book.price_for("tempo", on, 9, "hc", "blue") == 0.11
    assert book.price_for("base", on, 9, "base", None) == 0.13


def test_empty_parse_on_reload_keeps_previous_grid():
    """A 200 response with no usable rows counts as a failure."""
    book, fetch = _make_book()
    asyncio.run(book.async_load())
    on = date(2026, 1, 15)
    assert book.price_for("hphc", on, 9, "hc", None) == 0.10

    fetch.responses[prices.HPHC_URL] = (200, "garbage\nnot;a;csv\n")
    asyncio.run(book.async_load())
    assert "hphc" in book.errors
    assert book.price_for("hphc", on, 9, "hc", None) == 0.10


def test_empty_parse_on_first_load_raises_when_nothing_available():
    """Unparseable payloads on a fresh book still raise PriceError."""
    book, _ = _make_book(
        tempo=(200, "garbage"),
        base=(200, "garbage"),
        hphc=(200, "garbage"),
    )
    with pytest.raises(prices.PriceError):
        asyncio.run(book.async_load())
    assert set(book.errors) == {"tempo", "base", "hphc"}


def test_option_for_meter_label_first():
    """A mappable label always wins over the color/period fallback."""
    assert prices.option_for_meter("BBR(", has_color=True, has_period=True) == "tempo"
    assert prices.option_for_meter("BASE", has_color=False, has_period=False) == "base"
    assert prices.option_for_meter("HC..", has_color=False, has_period=True) == "hphc"


def test_option_for_meter_standard_mode_fallbacks():
    """Standard-mode LTARF labels like 'HP BLEUE' do not map directly."""
    # Tempo: color gives it away even when the label is unmappable.
    assert (
        prices.option_for_meter("HP BLEUE", has_color=True, has_period=True) == "tempo"
    )
    assert prices.option_for_meter(None, has_color=True, has_period=False) == "tempo"
    # HP/HC: period without any color.
    assert prices.option_for_meter("HP", has_color=False, has_period=True) == "hphc"
    assert prices.option_for_meter(None, has_color=False, has_period=True) == "hphc"
    # Nothing known: no option.
    assert prices.option_for_meter(None, has_color=False, has_period=False) is None
    assert (
        prices.option_for_meter("HP BLEUE", has_color=False, has_period=False) is None
    )


def test_conditional_load_sends_validator_and_keeps_grid_on_304():
    """A loaded grid is revalidated with If-Modified-Since; 304 keeps it."""
    book, fetch = _make_book()
    fetch.responses[prices.TEMPO_URL] = (
        200,
        _tempo_payload(),
        {"Last-Modified": "Wed, 26 Aug 2026 10:40:42 GMT"},
    )
    asyncio.run(book.async_load())
    on = date(2026, 1, 15)
    assert book.price_for("tempo", on, 9, "hc", "blue") == 0.11

    # Second load: the tempo CSV answers 304 Not Modified.
    fetch.responses[prices.TEMPO_URL] = (304, "")
    fetch.calls.clear()
    fetch.request_headers.clear()
    asyncio.run(book.async_load())

    assert book.errors == {}
    assert book.price_for("tempo", on, 9, "hc", "blue") == 0.11
    # The validator was sent for tempo (loaded) but not for the others
    # on the first load; on the second load all three have validators
    # only if their responses carried Last-Modified.
    tempo_index = fetch.calls.index(prices.TEMPO_URL)
    assert fetch.request_headers[tempo_index] == {
        "If-Modified-Since": "Wed, 26 Aug 2026 10:40:42 GMT"
    }


def test_validator_updated_when_csv_changes():
    """A 200 response stores the new Last-Modified for the next load."""
    book, fetch = _make_book()
    fetch.responses[prices.BASE_URL] = (
        200,
        _base_payload(),
        {"last-modified": "Mon, 01 Jan 2024 00:00:00 GMT"},
    )
    asyncio.run(book.async_load())
    assert book._validators["base"] == "Mon, 01 Jan 2024 00:00:00 GMT"

    fetch.responses[prices.BASE_URL] = (
        200,
        _base_payload(),
        {"Last-Modified": "Fri, 01 Aug 2026 00:00:00 GMT"},
    )
    asyncio.run(book.async_load())
    assert book._validators["base"] == "Fri, 01 Aug 2026 00:00:00 GMT"
    # Case-insensitive header lookup worked for the lowercase variant.
    assert book.price_for("base", date(2026, 1, 15), 9, "base", None) == 0.13


def test_304_without_loaded_grid_is_an_error():
    """A 304 on a fresh book cannot satisfy the load."""
    book, _ = _make_book(tempo=(304, ""), base=(304, ""), hphc=(304, ""))
    with pytest.raises(prices.PriceError):
        asyncio.run(book.async_load())
