"""The ZLinky Live integration."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from .const import DOMAIN, PLATFORMS

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

    from . import teleinfo

_LOGGER = logging.getLogger(__name__)

POLL_FAST_INTERVAL = timedelta(seconds=30)
POLL_SLOW_INTERVAL = timedelta(minutes=10)
RTE_REFRESH_INTERVAL = timedelta(hours=6)
RTE_FORECAST_DAYS = 15
PRICE_REFRESH_INTERVAL = timedelta(hours=24)

CARD_STATIC_URL = "/zlinky_live_card/zlinky-live-card.js"
_CARD_REGISTERED_KEY = "zlinky_live_card_registered"


async def _async_register_lovelace_card(hass: HomeAssistant) -> None:
    """Serve the Lovelace card JS and register it as a dashboard resource.

    Idempotent per HA run. In storage-mode dashboards the resource is
    created automatically; in YAML mode (or when lovelace is absent)
    only the static path is served and the log explains the manual step.
    """
    if hass.data.get(_CARD_REGISTERED_KEY):
        return
    hass.data[_CARD_REGISTERED_KEY] = True

    from pathlib import Path

    if hass.http is None:
        _LOGGER.warning("HTTP component unavailable; card not served")
        return
    from homeassistant.components.http.server import StaticPathConfig

    card_path = Path(__file__).parent / "www" / "zlinky-live-card.js"
    try:
        await hass.http.async_register_static_paths(
            [StaticPathConfig(CARD_STATIC_URL, str(card_path), cache_headers=False)]
        )
    except Exception as err:  # the card is optional; never break setup
        _LOGGER.warning("Could not serve the ZLinky Live card: %s", err)
        return

    try:
        from homeassistant.components.lovelace.const import (
            LOVELACE_DATA,
            MODE_STORAGE,
        )

        data = hass.data.get(LOVELACE_DATA)
        if data is None or data.resource_mode != MODE_STORAGE:
            _LOGGER.info(
                "ZLinky Live card served at %s; add it manually as a "
                "dashboard resource of type module (YAML mode)",
                CARD_STATIC_URL,
            )
            return
        collection = data.resources
        await collection.async_load()
        urls = {item.get("url") for item in (collection.async_items() or [])}
        if CARD_STATIC_URL not in urls:
            await collection.async_create_item(
                {"res_type": "module", "url": CARD_STATIC_URL}
            )
            _LOGGER.info(
                "Registered ZLinky Live card as a Lovelace resource: %s",
                CARD_STATIC_URL,
            )
    except Exception as err:  # lovelace internals vary across versions
        _LOGGER.warning(
            "Could not auto-register the ZLinky Live card resource (%s). "
            "Add %s manually as a dashboard resource of type module.",
            err,
            CARD_STATIC_URL,
        )


@dataclass
class ZLinkyRuntimeData:
    """Runtime state stored on the config entry."""

    coordinator: DataUpdateCoordinator[teleinfo.NormalizedFrame]
    ieee: str
    cleanup: list[Callable[[], None]] = field(default_factory=list)
    # Shared with the calendar platform; mutated in place on RTE refreshes.
    rte_days: dict[date, teleinfo.TempoColor] = field(default_factory=dict)


def _zha_ieee_from_device(hass: HomeAssistant, device_id: str) -> str | None:
    """Extract the ZHA IEEE identifier from a device registry entry."""
    from homeassistant.helpers import device_registry as dr

    device = dr.async_get(hass).async_get(device_id)
    if device is None:
        return None
    for domain, identifier in device.identifiers:
        if domain == "zha":
            return identifier
    return None


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up ZLinky Live from a config entry."""
    from homeassistant.exceptions import ConfigEntryError, ConfigEntryNotReady
    from homeassistant.helpers.event import async_track_time_interval
    from homeassistant.helpers.update_coordinator import (
        DataUpdateCoordinator,
        UpdateFailed,
    )

    from . import teleinfo, zha_access
    from .prices import PriceBook, PriceError, option_for_meter
    from .reader import ZLinkyReader
    from .rte import RteClient, RteError

    device_id = entry.data["device_id"]
    ieee = _zha_ieee_from_device(hass, device_id)
    if ieee is None:
        raise ConfigEntryError(f"No ZHA device found for {device_id}")

    clusters = zha_access.get_clusters(hass, ieee)
    if not clusters:
        raise ConfigEntryNotReady("ZHA clusters not available yet")

    reader = ZLinkyReader(
        clusters,
        fast_interval=POLL_FAST_INTERVAL.total_seconds(),
        slow_interval=POLL_SLOW_INTERVAL.total_seconds(),
    )

    async def _async_update_data() -> teleinfo.NormalizedFrame:
        frame = await reader.poll_fast()
        if frame is None:
            raise UpdateFailed("No data could be read from the ZLinky")
        return _merge(frame)

    coordinator = DataUpdateCoordinator(
        hass,
        _LOGGER,
        config_entry=entry,
        name=DOMAIN,
        update_interval=POLL_FAST_INTERVAL,
        update_method=_async_update_data,
    )

    # Full slow read up front so the first fast refresh yields a complete
    # frame (mode, colors, indexes + PTEC/apparent power).
    await reader.poll_slow()

    cleanup: list[Callable[[], None]] = []

    # Optional RTE Tempo API fallback (configured via the options flow).
    # Fills tomorrow's color when the firmware does not expose it and
    # cross-checks today's color against the meter.
    from homeassistant.util import dt as dt_util

    rte_days: dict[date, teleinfo.TempoColor] = {}
    rte_counters: dict[str, int] | None = None
    rte_client: RteClient | None = None
    if entry.options.get("rte_enabled"):
        client_id = str(entry.options.get("rte_client_id", ""))
        client_secret = str(entry.options.get("rte_client_secret", ""))
        if client_id and client_secret:
            from homeassistant.helpers.aiohttp_client import (
                async_get_clientsession,
            )

            session = async_get_clientsession(hass)

            async def _fetch(
                method: str,
                url: str,
                headers: dict[str, str],
                json_body: dict | None,
            ) -> tuple[int, Any]:
                async with session.request(
                    method, url, headers=headers, json=json_body
                ) as resp:
                    return resp.status, await resp.json(content_type=None)

            rte_client = RteClient(client_id, client_secret, _fetch)

    # Optional CRE price data (public CSVs, no credentials). Provides the
    # current price per kWh based on the meter's color and period.
    price_book: PriceBook | None = None
    subscribed_power = int(entry.options.get("subscribed_power", 9))
    if entry.options.get("prices_enabled", False):
        from homeassistant.helpers.aiohttp_client import (
            async_get_clientsession,
        )

        price_session = async_get_clientsession(hass)

        async def _fetch_text(
            url: str, headers: dict[str, str] | None = None
        ) -> tuple[int, str, dict[str, str]]:
            async with price_session.get(url, headers=headers) as resp:
                return resp.status, await resp.text(), dict(resp.headers)

        price_book = PriceBook(_fetch_text)

    last_coherence: str | None = None

    def _merge(frame: teleinfo.NormalizedFrame) -> teleinfo.NormalizedFrame:
        """Apply optional RTE and price data to a frame."""
        nonlocal last_coherence
        today = dt_util.now().date()
        if price_book is not None:
            option = option_for_meter(
                frame.tariff_label,
                has_color=frame.today_color is not None
                or frame.tomorrow_color is not None,
                has_period=frame.current_period is not None,
            )
            if option is not None:
                frame.subscription_eur_year = price_book.subscription_for(
                    option, today, subscribed_power
                )
            if option == "base":
                frame.price_eur_kwh = price_book.price_for(
                    "base", today, subscribed_power, "base", None
                )
            elif option in ("tempo", "hphc") and frame.current_period is not None:
                color = (
                    frame.today_color.value
                    if option == "tempo" and frame.today_color is not None
                    else None
                )
                frame.price_eur_kwh = price_book.price_for(
                    option,
                    today,
                    subscribed_power,
                    frame.current_period.value.lower(),
                    color,
                )
        if not rte_days:
            return frame
        rte_today = rte_days.get(today)
        rte_tomorrow = rte_days.get(today + timedelta(days=1))
        if frame.tomorrow_color is None and rte_tomorrow is not None:
            frame.tomorrow_color = rte_tomorrow
            frame.tomorrow_color_source = "rte"
        elif frame.tomorrow_color is not None:
            frame.tomorrow_color_source = "meter"
        if rte_today is not None and frame.today_color is not None:
            frame.coherence = "ok" if frame.today_color is rte_today else "mismatch"
        if rte_counters:
            frame.days_remaining = dict(rte_counters)
        if frame.coherence != last_coherence:
            if frame.coherence == "mismatch":
                _LOGGER.warning(
                    "Tempo color mismatch for today: meter says %s, RTE says %s",
                    frame.today_color,
                    rte_today,
                )
            last_coherence = frame.coherence
        return frame

    def _push(frame: teleinfo.NormalizedFrame) -> None:
        coordinator.async_set_updated_data(_merge(frame))

    # Attribute-report events: instant updates when the firmware
    # self-reports (e.g. apparent power roughly every 18 s on the v2).
    def _make_handler(cluster_id: int) -> Callable[[int, Any], None]:
        def _handle(attr_id: int, value: Any) -> None:
            frame = reader.handle_attribute_update(cluster_id, attr_id, value)
            if frame is not None:
                hass.loop.call_soon_threadsafe(_push, frame)

        return _handle

    for cluster_id, cluster in clusters.items():
        cleanup.append(
            zha_access.subscribe_attribute_updates(cluster, _make_handler(cluster_id))
        )

    async def _async_poll_slow(now: Any) -> None:
        frame = await reader.poll_slow()
        if frame is not None:
            _push(frame)

    cleanup.append(
        async_track_time_interval(hass, _async_poll_slow, POLL_SLOW_INTERVAL)
    )

    async def _async_refresh_rte(now: Any = None) -> None:
        nonlocal rte_counters
        if rte_client is None:
            return
        today = dt_util.now().date()
        try:
            # Full season range so the day counters can be computed.
            days = await rte_client.async_get_calendars(
                teleinfo.season_start(today),
                today + timedelta(days=RTE_FORECAST_DAYS),
            )
        except RteError:
            # The API may reject past dates: fall back to the forecast window
            # (counters then stay unknown, the forecast still works).
            try:
                days = await rte_client.async_get_calendars(
                    today, today + timedelta(days=RTE_FORECAST_DAYS)
                )
            except RteError as err:
                _LOGGER.warning("RTE Tempo fetch failed: %s", err)
                return
        if not days:
            # Keep the previous forecast: an empty payload usually means
            # a transient API issue or an unparseable response, not a
            # real empty calendar.
            _LOGGER.warning("RTE Tempo fetch returned no usable days")
            return
        rte_days.clear()
        rte_days.update({day.date: day.color for day in days})
        rte_counters = teleinfo.days_remaining(rte_days, today)
        if coordinator.data is not None:
            _push(coordinator.data)

    async def _async_load_prices(now: Any = None) -> None:
        if price_book is None:
            return
        try:
            await price_book.async_load()
        except PriceError as err:
            _LOGGER.warning("Price data fetch failed: %s", err)
            return
        if price_book.errors:
            _LOGGER.warning("Price data partial failure: %s", price_book.errors)
        if coordinator.data is not None:
            _push(coordinator.data)

    try:
        await coordinator.async_config_entry_first_refresh()
    except Exception:
        # Setup will retry: don't leak listeners/timers into the next attempt.
        for callback in cleanup:
            callback()
        raise

    if rte_client is not None:
        # Initial fetch runs as a background task so setup never blocks
        # on the external API; failures only log a warning.
        entry.async_create_background_task(
            hass, _async_refresh_rte(), "zlinky_live_rte_initial_fetch"
        )
        cleanup.append(
            async_track_time_interval(hass, _async_refresh_rte, RTE_REFRESH_INTERVAL)
        )

    if price_book is not None:
        entry.async_create_background_task(
            hass, _async_load_prices(), "zlinky_live_price_initial_fetch"
        )
        cleanup.append(
            async_track_time_interval(hass, _async_load_prices, PRICE_REFRESH_INTERVAL)
        )

    entry.runtime_data = ZLinkyRuntimeData(
        coordinator=coordinator, ieee=ieee, cleanup=cleanup, rte_days=rte_days
    )

    async def _async_options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Reload the entry when any option changes."""
        await hass.config_entries.async_reload(entry.entry_id)

    entry.async_on_unload(entry.add_update_listener(_async_options_updated))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await _async_register_lovelace_card(hass)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry: stop listeners and timers, then platforms."""
    runtime: ZLinkyRuntimeData | None = getattr(entry, "runtime_data", None)
    if runtime is not None:
        for callback in runtime.cleanup:
            callback()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
