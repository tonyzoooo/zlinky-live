"""Config flow for the ZLinky Live integration.

Lets the user pick a ZLinky device already paired in ZHA. Model matching
is prefix-based so both v1 and v2 hardware (and future revisions) match.
"""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import selector

from .const import DOMAIN, LIXEE_MANUFACTURER, is_zlinky_model

_LOGGER = logging.getLogger(__name__)


def _zlinky_devices(hass: HomeAssistant) -> dict[str, str]:
    """Return {device_id: display name} for ZLinky devices paired in ZHA."""
    registry = dr.async_get(hass)
    return {
        device.id: device.name_by_user or device.name or device.id
        for device in registry.devices
        if device.manufacturer == LIXEE_MANUFACTURER and is_zlinky_model(device.model)
    }


class ZLinkyLiveConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for ZLinky Live."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> ZLinkyLiveOptionsFlow:
        """Return the options flow (RTE API settings)."""
        return ZLinkyLiveOptionsFlow()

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


class ZLinkyLiveOptionsFlow(config_entries.OptionsFlow):
    """Options for the optional RTE Tempo API fallback."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        """Manage the RTE API credentials."""
        errors: dict[str, str] = {}
        current = self.config_entry.options
        if user_input is not None:
            enabled = bool(user_input.get("rte_enabled", False))
            client_id = str(user_input.get("rte_client_id", "")).strip()
            # A blank secret keeps the previously stored one.
            client_secret = str(
                user_input.get("rte_client_secret", "")
            ).strip() or current.get("rte_client_secret", "")
            if enabled and (not client_id or not client_secret):
                errors["base"] = "missing_credentials"
            else:
                return self.async_create_entry(
                    data={
                        "rte_enabled": enabled,
                        "rte_client_id": client_id,
                        "rte_client_secret": client_secret,
                        "prices_enabled": bool(
                            user_input.get(
                                "prices_enabled", current.get("prices_enabled", False)
                            )
                        ),
                        "subscribed_power": int(
                            user_input.get(
                                "subscribed_power", current.get("subscribed_power", 9)
                            )
                        ),
                    }
                )

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        "rte_enabled", default=current.get("rte_enabled", False)
                    ): bool,
                    vol.Optional(
                        "rte_client_id", default=current.get("rte_client_id", "")
                    ): str,
                    vol.Optional("rte_client_secret"): selector.TextSelector(
                        selector.TextSelectorConfig(
                            type=selector.TextSelectorType.PASSWORD
                        )
                    ),
                    vol.Optional(
                        "prices_enabled",
                        default=current.get("prices_enabled", False),
                    ): bool,
                    vol.Optional(
                        "subscribed_power",
                        default=current.get("subscribed_power", 9),
                    ): vol.In([6, 9, 12, 15, 18, 24, 30, 36]),
                }
            ),
            errors=errors,
        )
