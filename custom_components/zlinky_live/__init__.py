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

    last_coherence: str | None = None

    def _merge(frame: teleinfo.NormalizedFrame) -> teleinfo.NormalizedFrame:
        """Apply RTE data to a frame: tomorrow fallback + coherence check."""
        nonlocal last_coherence
        if not rte_days:
            return frame
        today = dt_util.now().date()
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
        rte_days.clear()
        rte_days.update({day.date: day.color for day in days})
        rte_counters = teleinfo.days_remaining(rte_days, today)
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
        # Initial fetch after the first refresh so setup never blocks on
        # the external API; failures only log a warning.
        await _async_refresh_rte()
        cleanup.append(
            async_track_time_interval(hass, _async_refresh_rte, RTE_REFRESH_INTERVAL)
        )

    entry.runtime_data = ZLinkyRuntimeData(
        coordinator=coordinator, ieee=ieee, cleanup=cleanup, rte_days=rte_days
    )

    async def _async_options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Reload the entry when the RTE options change."""
        await hass.config_entries.async_reload(entry.entry_id)

    entry.async_on_unload(entry.add_update_listener(_async_options_updated))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry: stop listeners and timers, then platforms."""
    runtime: ZLinkyRuntimeData | None = getattr(entry, "runtime_data", None)
    if runtime is not None:
        for callback in runtime.cleanup:
            callback()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
