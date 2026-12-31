"""The ZLinky Live integration."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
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


@dataclass
class ZLinkyRuntimeData:
    """Runtime state stored on the config entry."""

    coordinator: DataUpdateCoordinator[teleinfo.NormalizedFrame]
    ieee: str
    cleanup: list[Callable[[], None]] = field(default_factory=list)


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

    from . import zha_access
    from .reader import ZLinkyReader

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
        return frame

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
                hass.loop.call_soon_threadsafe(
                    coordinator.async_set_updated_data, frame
                )

        return _handle

    for cluster_id, cluster in clusters.items():
        cleanup.append(
            zha_access.subscribe_attribute_updates(cluster, _make_handler(cluster_id))
        )

    async def _async_poll_slow(now: Any) -> None:
        frame = await reader.poll_slow()
        if frame is not None:
            coordinator.async_set_updated_data(frame)

    cleanup.append(
        async_track_time_interval(hass, _async_poll_slow, POLL_SLOW_INTERVAL)
    )

    try:
        await coordinator.async_config_entry_first_refresh()
    except Exception:
        # Setup will retry: don't leak listeners/timers into the next attempt.
        for callback in cleanup:
            callback()
        raise

    entry.runtime_data = ZLinkyRuntimeData(
        coordinator=coordinator, ieee=ieee, cleanup=cleanup
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry: stop listeners and timers, then platforms."""
    runtime: ZLinkyRuntimeData | None = getattr(entry, "runtime_data", None)
    if runtime is not None:
        for callback in runtime.cleanup:
            callback()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
