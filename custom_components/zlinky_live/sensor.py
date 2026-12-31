"""Sensor platform for ZLinky Live.

Exposes the data ZHA does not map on the ZLinky (notably the 0xFF66
Tempo attributes): today's and tomorrow's color, the current tariff
period and the TIC mode. Sensors attach to the existing ZHA device.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
)

from . import teleinfo


def _enum_value(value: Any) -> str:
    """Enum sensor value; 'unknown' when the frame has no data for it."""
    return value.value if value is not None else "unknown"


@dataclass(frozen=True, kw_only=True)
class ZLinkySensorEntityDescription(SensorEntityDescription):
    """Describes a ZLinky Live sensor entity."""

    value_fn: Callable[[teleinfo.NormalizedFrame], Any]
    # State-dependent icons (e.g. red day -> fire); falls back to `icon`.
    state_icons: dict[str, str] | None = None


# Tempo color icons: good / neutral / bad day. Today uses solid icons,
# tomorrow the outline variants.
_TODAY_COLOR_ICONS = {
    "blue": "mdi:thumb-up",
    "white": "mdi:minus-circle",
    "red": "mdi:alert",
}
_TOMORROW_COLOR_ICONS = {
    "blue": "mdi:thumb-up-outline",
    "white": "mdi:minus-circle-outline",
    "red": "mdi:alert-outline",
}

SENSOR_DESCRIPTIONS: tuple[ZLinkySensorEntityDescription, ...] = (
    ZLinkySensorEntityDescription(
        key="today_color",
        name="Today color",
        icon="mdi:help-circle",
        device_class=SensorDeviceClass.ENUM,
        options=["blue", "white", "red", "unknown"],
        value_fn=lambda frame: _enum_value(frame.today_color),
        state_icons=_TODAY_COLOR_ICONS,
    ),
    ZLinkySensorEntityDescription(
        key="tomorrow_color",
        name="Tomorrow color",
        icon="mdi:help-circle-outline",
        device_class=SensorDeviceClass.ENUM,
        options=["blue", "white", "red", "unknown"],
        value_fn=lambda frame: _enum_value(frame.tomorrow_color),
        state_icons=_TOMORROW_COLOR_ICONS,
    ),
    ZLinkySensorEntityDescription(
        key="current_period",
        name="Current period",
        icon="mdi:clock-outline",
        device_class=SensorDeviceClass.ENUM,
        options=["HC", "HP", "unknown"],
        value_fn=lambda frame: _enum_value(frame.current_period),
        state_icons={"HC": "mdi:weather-night", "HP": "mdi:weather-sunny"},
    ),
    ZLinkySensorEntityDescription(
        key="tic_mode",
        name="TIC mode",
        icon="mdi:information-outline",
        device_class=SensorDeviceClass.ENUM,
        options=["historique", "standard", "unknown"],
        value_fn=lambda frame: frame.mode.value,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up ZLinky Live sensors from a config entry."""
    runtime = entry.runtime_data
    async_add_entities(
        ZLinkySensor(runtime.coordinator, runtime.ieee, description)
        for description in SENSOR_DESCRIPTIONS
    )


class ZLinkySensor(CoordinatorEntity, SensorEntity):
    """A sensor fed by the ZLinky Live polling coordinator."""

    entity_description: ZLinkySensorEntityDescription
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: DataUpdateCoordinator,
        ieee: str,
        description: ZLinkySensorEntityDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{ieee}_{description.key}"
        self._attr_device_info = DeviceInfo(identifiers={("zha", ieee)})

    @property
    def native_value(self) -> Any:
        """Return the sensor value from the latest normalized frame."""
        if self.coordinator.data is None:
            return None
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def icon(self) -> str | None:
        """State-dependent icon when the description defines one."""
        state_icons = self.entity_description.state_icons
        value = self.native_value
        if state_icons and isinstance(value, str) and value in state_icons:
            return state_icons[value]
        return self.entity_description.icon
