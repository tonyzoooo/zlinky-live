"""Pure-venv tests for the frame enricher (RTE fallback, prices)."""

from __future__ import annotations

import asyncio
from datetime import date, timedelta

from custom_components.zlinky_live import teleinfo
from custom_components.zlinky_live.enrich import FrameEnricher
from custom_components.zlinky_live.prices import PriceError
from custom_components.zlinky_live.rte import RteError, TempoDay

TODAY = date(2026, 12, 31)


def _frame(**kwargs) -> teleinfo.NormalizedFrame:
    """Build a minimal history-mode Tempo frame."""
    defaults = {
        "mode": teleinfo.TicMode.HISTORIQUE,
        "tariff_label": "BBR",
        "today_color": teleinfo.TempoColor.BLUE,
        "current_period": teleinfo.Period.HC,
    }
    defaults.update(kwargs)
    return teleinfo.NormalizedFrame(**defaults)


class FakePriceBook:
    """Stub price book returning fixed values and recording calls."""

    def __init__(self, price: float = 0.1356, subscription: float = 120.0):
        self.price = price
        self.subscription = subscription
        self.calls: list[tuple] = []
        self.errors: dict[str, str] = {}
        self.fail_with: Exception | None = None

    def price_for(self, option, on, power_kva, period, color):
        self.calls.append(("price", option, power_kva, period, color))
        return self.price

    def subscription_for(self, option, on, power_kva):
        self.calls.append(("subscription", option, power_kva))
        return self.subscription

    async def async_load(self):
        if self.fail_with is not None:
            raise self.fail_with


class FakeRteClient:
    """Stub RTE client with scripted behavior."""

    def __init__(self, days=None, fail_season=False, fail_all=False):
        self.days = days or []
        self.fail_season = fail_season
        self.fail_all = fail_all
        self.calls: list[tuple[date, date]] = []

    async def async_get_calendars(self, start, end):
        self.calls.append((start, end))
        if self.fail_all:
            raise RteError("api down")
        if self.fail_season and start < TODAY:
            raise RteError("past dates rejected")
        return self.days


def _enricher(**kwargs) -> FrameEnricher:
    kwargs.setdefault("today_fn", lambda: TODAY)
    return FrameEnricher(**kwargs)


def test_apply_prices_tempo_offpeak_blue():
    book = FakePriceBook()
    enricher = _enricher(price_book=book, subscribed_power=9)
    frame = enricher.apply(_frame())
    assert frame.price_eur_kwh == 0.1356
    assert frame.subscription_eur_year == 120.0
    assert ("price", "tempo", 9, "hc", "blue") in book.calls


def test_apply_prices_base_contract():
    book = FakePriceBook(price=0.20)
    enricher = _enricher(price_book=book)
    frame = enricher.apply(
        _frame(tariff_label="BASE", today_color=None, current_period=None)
    )
    assert frame.price_eur_kwh == 0.20
    assert ("price", "base", 9, "base", None) in book.calls


def test_apply_prices_no_book_leaves_frame_untouched():
    enricher = _enricher()
    frame = enricher.apply(_frame())
    assert frame.price_eur_kwh is None
    assert frame.subscription_eur_year is None


def test_apply_rte_tomorrow_fallback_and_meter_priority():
    enricher = _enricher()
    enricher.rte_days[TODAY] = teleinfo.TempoColor.BLUE
    enricher.rte_days[TODAY + timedelta(days=1)] = teleinfo.TempoColor.RED

    # Meter has no tomorrow color: RTE fills it.
    frame = enricher.apply(_frame(tomorrow_color=None))
    assert frame.tomorrow_color is teleinfo.TempoColor.RED
    assert frame.tomorrow_color_source == "rte"
    assert frame.coherence == "ok"

    # Meter has its own tomorrow color: meter wins.
    frame = enricher.apply(_frame(tomorrow_color=teleinfo.TempoColor.WHITE))
    assert frame.tomorrow_color is teleinfo.TempoColor.WHITE
    assert frame.tomorrow_color_source == "meter"


def test_apply_rte_coherence_mismatch():
    enricher = _enricher()
    enricher.rte_days[TODAY] = teleinfo.TempoColor.RED  # meter says blue
    frame = enricher.apply(_frame())
    assert frame.coherence == "mismatch"


def test_apply_rte_counters_copied():
    enricher = _enricher()
    enricher.rte_days[TODAY] = teleinfo.TempoColor.BLUE
    enricher.rte_counters = {"red": 22, "white": 43, "blue": 300}
    frame = enricher.apply(_frame())
    assert frame.days_remaining == {"red": 22, "white": 43, "blue": 300}
    # The frame gets a copy, not the shared dict.
    assert frame.days_remaining is not enricher.rte_counters


def test_refresh_rte_success_updates_cache_and_counters():
    days = [
        TempoDay(date=TODAY, color=teleinfo.TempoColor.BLUE),
        TempoDay(date=TODAY + timedelta(days=1), color=teleinfo.TempoColor.RED),
    ]
    client = FakeRteClient(days=days)
    enricher = _enricher()
    changed = asyncio.run(enricher.refresh_rte(client))
    assert changed is True
    assert enricher.rte_days[TODAY] is teleinfo.TempoColor.BLUE
    # First call requested the season history up to tomorrow (D+1).
    assert client.calls[0] == (
        teleinfo.season_start(TODAY),
        TODAY + timedelta(days=2),
    )


def test_refresh_rte_empty_payload_keeps_previous_days():
    enricher = _enricher()
    enricher.rte_days[TODAY] = teleinfo.TempoColor.BLUE
    client = FakeRteClient(days=[])
    changed = asyncio.run(enricher.refresh_rte(client))
    assert changed is False
    assert enricher.rte_days[TODAY] is teleinfo.TempoColor.BLUE


def test_refresh_rte_season_rejection_falls_back_to_today_window():
    days = [TempoDay(date=TODAY, color=teleinfo.TempoColor.BLUE)]
    client = FakeRteClient(days=days, fail_season=True)
    enricher = _enricher()
    changed = asyncio.run(enricher.refresh_rte(client))
    assert changed is True
    assert len(client.calls) == 2
    assert client.calls[1] == (TODAY, TODAY + timedelta(days=2))


def test_refresh_rte_clamps_history_to_api_range_limit():
    """Late in a leap season the season start exceeds the API range limit."""
    late = date(2028, 8, 31)  # season 2027-09-01..2028-08-31 contains Feb 29
    enricher = FrameEnricher(today_fn=lambda: late)
    client = FakeRteClient(days=[TempoDay(date=late, color=teleinfo.TempoColor.BLUE)])
    assert asyncio.run(enricher.refresh_rte(client)) is True
    start, end = client.calls[0]
    assert start == late - timedelta(days=364)
    assert end == late + timedelta(days=2)


def test_refresh_rte_total_failure_keeps_cache():
    enricher = _enricher()
    enricher.rte_days[TODAY] = teleinfo.TempoColor.BLUE
    client = FakeRteClient(fail_all=True)
    changed = asyncio.run(enricher.refresh_rte(client))
    assert changed is False
    assert enricher.rte_days[TODAY] is teleinfo.TempoColor.BLUE


def test_refresh_prices_total_failure_returns_false():
    book = FakePriceBook()
    book.fail_with = PriceError("all grids failed")
    enricher = _enricher(price_book=book)
    assert asyncio.run(enricher.refresh_prices()) is False


def test_refresh_prices_partial_failure_still_returns_true():
    book = FakePriceBook()
    book.errors = {"tempo": "HTTP status 500"}
    enricher = _enricher(price_book=book)
    assert asyncio.run(enricher.refresh_prices()) is True


def test_refresh_prices_without_book_returns_false():
    enricher = _enricher()
    assert asyncio.run(enricher.refresh_prices()) is False
