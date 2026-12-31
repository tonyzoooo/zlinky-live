"""Frame enrichment: optional RTE Tempo data and CRE price data.

Pure module (no Home Assistant imports): the current date is injected
through ``today_fn`` and all transports come from the injected clients,
so the whole enrichment logic is unit-testable in a plain venv. The HA
glue (__init__.py) wires the real clock and HTTP sessions.

The enricher owns the RTE day cache, which is shared with the calendar
platform by reference and mutated in place on refreshes.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import date, timedelta

from . import teleinfo
from .prices import PriceBook, PriceError, option_for_meter
from .rte import RteClient, RteError

_LOGGER = logging.getLogger(__name__)

# RTE publishes at most tomorrow's color (D+1); the +2 day end bound
# makes sure tomorrow's entry is included whatever the request hour.
# The API also returns season history (about 366 days per request max),
# which the day counters need.
RTE_LOOKAHEAD_DAYS = 2
RTE_HISTORY_DAYS = 364


class FrameEnricher:
    """Applies optional RTE Tempo data and CRE prices to frames.

    Meter data always wins when present: RTE only fills gaps (tomorrow's
    color) and flags disagreements (coherence) instead of silently
    resolving them.
    """

    def __init__(
        self,
        price_book: PriceBook | None = None,
        subscribed_power: int = 9,
        today_fn: Callable[[], date] | None = None,
    ) -> None:
        self.price_book = price_book
        self.subscribed_power = subscribed_power
        self._today_fn = today_fn or date.today
        # Shared with the calendar platform by reference.
        self.rte_days: dict[date, teleinfo.TempoColor] = {}
        self.rte_counters: dict[str, int] | None = None
        self._last_coherence: str | None = None

    def apply(self, frame: teleinfo.NormalizedFrame) -> teleinfo.NormalizedFrame:
        """Apply price data, then the RTE fallback and coherence check."""
        today = self._today_fn()
        self._apply_prices(frame, today)
        self._apply_rte(frame, today)
        return frame

    def _apply_prices(self, frame: teleinfo.NormalizedFrame, today: date) -> None:
        if self.price_book is None:
            return
        option = option_for_meter(
            frame.tariff_label,
            has_color=frame.today_color is not None or frame.tomorrow_color is not None,
            has_period=frame.current_period is not None,
        )
        if option is None:
            return
        frame.subscription_eur_year = self.price_book.subscription_for(
            option, today, self.subscribed_power
        )
        if option == "base":
            frame.price_eur_kwh = self.price_book.price_for(
                "base", today, self.subscribed_power, "base", None
            )
        elif frame.current_period is not None:
            color = (
                frame.today_color.value
                if option == "tempo" and frame.today_color is not None
                else None
            )
            frame.price_eur_kwh = self.price_book.price_for(
                option,
                today,
                self.subscribed_power,
                frame.current_period.value.lower(),
                color,
            )

    def _apply_rte(self, frame: teleinfo.NormalizedFrame, today: date) -> None:
        if not self.rte_days:
            return
        rte_today = self.rte_days.get(today)
        rte_tomorrow = self.rte_days.get(today + timedelta(days=1))
        if frame.tomorrow_color is None and rte_tomorrow is not None:
            frame.tomorrow_color = rte_tomorrow
            frame.tomorrow_color_source = "rte"
        elif frame.tomorrow_color is not None:
            frame.tomorrow_color_source = "meter"
        if rte_today is not None and frame.today_color is not None:
            frame.coherence = "ok" if frame.today_color is rte_today else "mismatch"
        if self.rte_counters:
            frame.days_remaining = dict(self.rte_counters)
        if frame.coherence != self._last_coherence:
            if frame.coherence == "mismatch":
                _LOGGER.warning(
                    "Tempo color mismatch for today: meter says %s, RTE says %s",
                    frame.today_color,
                    rte_today,
                )
            self._last_coherence = frame.coherence

    async def refresh_rte(self, client: RteClient) -> bool:
        """Fetch the Tempo calendars and update the day cache.

        Requests the season history up to tomorrow (clamped to the API
        per-request range limit) so the day counters can be computed,
        falling back to a today-only window when the API rejects past
        dates (counters then stay unknown). Empty or failed fetches
        keep the previous days. Returns True when the cache changed.
        """
        today = self._today_fn()
        end = today + timedelta(days=RTE_LOOKAHEAD_DAYS)
        start = max(
            teleinfo.season_start(today), today - timedelta(days=RTE_HISTORY_DAYS)
        )
        try:
            days = await client.async_get_calendars(start, end)
        except RteError:
            try:
                days = await client.async_get_calendars(today, end)
            except RteError as err:
                _LOGGER.warning("RTE Tempo fetch failed: %s", err)
                return False
        if not days:
            # An empty payload usually means a transient API issue or an
            # unparseable response, not a real empty calendar.
            _LOGGER.warning("RTE Tempo fetch returned no usable days")
            return False
        _LOGGER.debug(
            "RTE Tempo fetch returned %d days (%s to %s)",
            len(days),
            min(day.date for day in days),
            max(day.date for day in days),
        )
        self.rte_days.clear()
        self.rte_days.update({day.date: day.color for day in days})
        self.rte_counters = teleinfo.days_remaining(self.rte_days, today)
        return True

    async def refresh_prices(self) -> bool:
        """Reload the price book. Returns False only on total failure."""
        if self.price_book is None:
            return False
        try:
            await self.price_book.async_load()
        except PriceError as err:
            _LOGGER.warning("Price data fetch failed: %s", err)
            return False
        if self.price_book.errors:
            _LOGGER.warning("Price data partial failure: %s", self.price_book.errors)
        return True
