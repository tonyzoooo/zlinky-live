"""Sensor platform for the ZLinky Tempo integration.

Phase 0 skeleton: entity creation lands in phase 1, built on the
normalized frames produced by teleinfo.normalize().
"""
from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up ZLinky Tempo sensors for a config entry."""
    _LOGGER.debug("ZLinky Tempo sensor platform loaded for entry %s", entry.entry_id)
