"""The ZLinky Live integration.

Setup orchestration only: device resolution, polling coordinator,
attribute-event wiring, timers and the optional external clients.
Frame enrichment (RTE fallback, coherence, prices) lives in enrich.py,
the Lovelace card lifecycle in card.py.
"""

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
PRICE_REFRESH_INTERVAL = timedelta(hours=24)


@dataclass
class ZLinkyRuntimeData:
    """Runtime state stored on the config entry."""

    coordinator: DataUpdateCoordinator[teleinfo.NormalizedFrame]
    ieee: str
    cleanup: list[Callable[[], None]] = field(default_factory=list)
    # Shared with the calendar platform; mutated in place on RTE
    # refreshes. Same dict object as the enricher's cache.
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
    from homeassistant.util import dt as dt_util

    from . import zha_access
    from .card import async_register_lovelace_card
    from .enrich import FrameEnricher
    from .prices import PriceBook
    from .reader import ZLinkyReader
    from .rte import RteClient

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

    # Optional RTE Tempo API client (configured via the options flow).
    # Fills tomorrow's color when the firmware does not expose it and
    # cross-checks today's color against the meter.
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

    # Optional CRE price data (public CSVs, no credentials).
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

    enricher = FrameEnricher(
        price_book=price_book,
        subscribed_power=subscribed_power,
        today_fn=lambda: dt_util.now().date(),
    )

    def _push(frame: teleinfo.NormalizedFrame) -> None:
        coordinator.async_set_updated_data(enricher.apply(frame))

    async def _async_update_data() -> teleinfo.NormalizedFrame:
        frame = await reader.poll_fast()
        if frame is None:
            raise UpdateFailed("No data could be read from the ZLinky")
        return enricher.apply(frame)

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
        if rte_client is None:
            return
        if await enricher.refresh_rte(rte_client) and coordinator.data is not None:
            _push(coordinator.data)

    async def _async_load_prices(now: Any = None) -> None:
        if price_book is None:
            return
        if await enricher.refresh_prices() and coordinator.data is not None:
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
        coordinator=coordinator,
        ieee=ieee,
        cleanup=cleanup,
        rte_days=enricher.rte_days,
    )

    async def _async_options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Reload the entry when any option changes."""
        await hass.config_entries.async_reload(entry.entry_id)

    entry.async_on_unload(entry.add_update_listener(_async_options_updated))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await async_register_lovelace_card(hass)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry: stop listeners and timers, then platforms."""
    runtime: ZLinkyRuntimeData | None = getattr(entry, "runtime_data", None)
    if runtime is not None:
        for callback in runtime.cleanup:
            callback()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
