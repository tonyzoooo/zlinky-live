"""The ZLinky Live integration."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from .const import PLATFORMS

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up ZLinky Live from a config entry."""
    _LOGGER.debug("Setting up ZLinky Live for entry %s", entry.entry_id)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a ZLinky Live config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
