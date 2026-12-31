"""Config flow for the ZLinky Live integration.

Skeleton for phase 0: lets the user pick a ZLinky_TIC device already
paired in ZHA. Will be completed and integration-tested in phase 1
(inside a dev HA environment with pytest-homeassistant-custom-component).
"""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from .const import DOMAIN, LIXEE_MANUFACTURER, ZLINKY_MODEL

_LOGGER = logging.getLogger(__name__)


def _zlinky_devices(hass: HomeAssistant) -> dict[str, str]:
    """Return {device_id: display name} for ZLinky_TIC devices paired in ZHA."""
    registry = dr.async_get(hass)
    return {
        device.id: device.name_by_user or device.name or device.id
        for device in registry.devices.values()
        if device.manufacturer == LIXEE_MANUFACTURER and device.model == ZLINKY_MODEL
    }


class ZLinkyLiveConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for ZLinky Live."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        """Select the ZLinky device to monitor."""
        errors: dict[str, str] = {}
        devices = _zlinky_devices(self.hass)

        if user_input is not None:
            device_id = user_input["device_id"]
            if device_id in devices:
                await self.async_set_unique_id(device_id)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=devices[device_id], data={"device_id": device_id}
                )
            errors["base"] = "unknown_device"

        if not devices:
            errors["base"] = "no_zlinky_found"

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required("device_id"): vol.In(devices)}),
            errors=errors,
        )
