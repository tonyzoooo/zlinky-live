"""The ZLinky Live integration."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING

from .const import DOMAIN, PLATFORMS

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant
    from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

    from . import teleinfo

_LOGGER = logging.getLogger(__name__)

POLL_INTERVAL = timedelta(seconds=30)


@dataclass
class ZLinkyRuntimeData:
    """Runtime state stored on the config entry."""

    coordinator: DataUpdateCoordinator[teleinfo.NormalizedFrame]
    ieee: str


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

    reader = ZLinkyReader(clusters, interval=POLL_INTERVAL.total_seconds())

    async def _async_update_data() -> teleinfo.NormalizedFrame:
        frame = await reader.poll_once()
        if frame is None:
            raise UpdateFailed("No data could be read from the ZLinky")
        return frame

    coordinator = DataUpdateCoordinator(
        hass,
        _LOGGER,
        config_entry=entry,
        name=DOMAIN,
        update_interval=POLL_INTERVAL,
        update_method=_async_update_data,
    )
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = ZLinkyRuntimeData(coordinator=coordinator, ieee=ieee)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a ZLinky Live config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
