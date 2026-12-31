"""Sensor platform for ZLinky Live.

Exposes the data ZHA does not map on the ZLinky (notably the 0xFF66
Tempo attributes): today's and tomorrow's color, the current tariff
period and the TIC mode. Also exposes consumption: per-tier energy
indexes, a total consumption (the v2 firmware leaves the standard
summation attribute at 0, so the total sums the tiers) and the live
apparent power. Sensors attach to the existing ZHA device.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, UnitOfEnergy
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
)

from . import teleinfo
from .device import device_info


def _enum_value(value: Any) -> str:
    """Enum sensor value; 'unknown' when the frame has no data for it."""
    return value.value if value is not None else "unknown"


@dataclass(frozen=True, kw_only=True)
class ZLinkySensorEntityDescription(SensorEntityDescription):
    """Describes a ZLinky Live sensor entity."""

    value_fn: Callable[[teleinfo.NormalizedFrame], Any]
    # State-dependent icons (e.g. red day -> fire); falls back to `icon`.
    state_icons: dict[str, str] | None = None
    # Config entry option that must be enabled for this sensor to exist,
    # so optional features do not clutter the device page with permanent
    # "unknown" entities when switched off.
    requires_option: str | None = None


# Tempo color icons: a blue day is a good (cheap) day, white neutral,
# red a bad (expensive) one. Today uses solid icons, tomorrow the
# outline variants.
_TODAY_COLOR_ICONS = {
    "blue": "mdi:emoticon-happy",
    "white": "mdi:emoticon-neutral",
    "red": "mdi:emoticon-sad",
}
_TOMORROW_COLOR_ICONS = {
    "blue": "mdi:emoticon-happy-outline",
    "white": "mdi:emoticon-neutral-outline",
    "red": "mdi:emoticon-sad-outline",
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
    ZLinkySensorEntityDescription(
        key="tempo_coherence",
        name="Tempo coherence",
        icon="mdi:help-circle-outline",
        device_class=SensorDeviceClass.ENUM,
        options=["ok", "mismatch", "unknown"],
        value_fn=lambda frame: frame.coherence or "unknown",
        state_icons={"ok": "mdi:check-circle", "mismatch": "mdi:alert-circle"},
        entity_category=EntityCategory.DIAGNOSTIC,
        requires_option="rte_enabled",
    ),
    ZLinkySensorEntityDescription(
        key="red_days_remaining",
        name="Red days remaining",
        icon="mdi:emoticon-sad-outline",
        native_unit_of_measurement="days",
        value_fn=lambda frame: (frame.days_remaining or {}).get("red"),
        requires_option="rte_enabled",
    ),
    ZLinkySensorEntityDescription(
        key="white_days_remaining",
        name="White days remaining",
        icon="mdi:emoticon-neutral-outline",
        native_unit_of_measurement="days",
        value_fn=lambda frame: (frame.days_remaining or {}).get("white"),
        requires_option="rte_enabled",
    ),
    ZLinkySensorEntityDescription(
        key="blue_days_remaining",
        name="Blue days remaining",
        icon="mdi:emoticon-happy-outline",
        native_unit_of_measurement="days",
        value_fn=lambda frame: (frame.days_remaining or {}).get("blue"),
        requires_option="rte_enabled",
    ),
    ZLinkySensorEntityDescription(
        key="energy_price",
        name="Energy price",
        icon="mdi:currency-eur",
        native_unit_of_measurement="EUR/kWh",
        suggested_display_precision=4,
        value_fn=lambda frame: frame.price_eur_kwh,
        requires_option="prices_enabled",
    ),
    ZLinkySensorEntityDescription(
        key="subscription_price",
        name="Subscription price",
        icon="mdi:repeat",
        native_unit_of_measurement="EUR/year",
        suggested_display_precision=2,
        value_fn=lambda frame: frame.subscription_eur_year,
        requires_option="prices_enabled",
    ),
    ZLinkySensorEntityDescription(
        key="power_exceedance",
        name="Power exceedance",
        icon="mdi:flash-alert-outline",
        native_unit_of_measurement="VA",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda frame: frame.power_exceedance_va,
    ),
    ZLinkySensorEntityDescription(
        key="linky_status",
        name="Linky status",
        icon="mdi:flag-outline",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda frame: frame.linky_status,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up ZLinky Live sensors from a config entry."""
    runtime = entry.runtime_data
    coordinator = runtime.coordinator
    ieee = runtime.ieee
    entities: list[SensorEntity] = [
        ZLinkySensor(coordinator, ieee, description)
        for description in SENSOR_DESCRIPTIONS
        if not description.requires_option
        or entry.options.get(description.requires_option, False)
    ]
    for label in _energy_labels(coordinator.data):
        entities.append(
            ZLinkyEnergySensor(coordinator, ieee, label, _index_name(label))
        )
    entities.append(ZLinkyEnergySensor(coordinator, ieee, "TOTAL", "Total consumption"))
    entities.append(ZLinkyPowerSensor(coordinator, ieee))
    async_add_entities(entities)


# Friendly names for the history tier labels; other labels (standard
# EASFxx, EASDxx) fall back to the raw label.
_INDEX_NAMES = {
    "BBRHCJB": "Blue off-peak",
    "BBRHPJB": "Blue peak",
    "BBRHCJW": "White off-peak",
    "BBRHPJW": "White peak",
    "BBRHCJR": "Red off-peak",
    "BBRHPJR": "Red peak",
    "BASE": "Base",
    "HCHC": "Off-peak",
    "HCHP": "Peak",
    "EJPHN": "EJP normal hours",
    "EJPHPM": "EJP mobile peak",
}


def _index_name(label: str) -> str:
    return _INDEX_NAMES.get(label, label)


def _energy_labels(frame: teleinfo.NormalizedFrame | None) -> list[str]:
    """Index labels to expose as sensors, in a stable order.

    Includes the labels of the detected mode's mapping even when a read
    failed, so the entities exist and simply show unknown until data
    arrives.
    """
    if frame is None:
        return []
    labels: list[str] = []
    if frame.mode is teleinfo.TicMode.HISTORIQUE:
        labels.extend(teleinfo.history_index_attrs(frame.tariff_label).values())
    elif frame.mode is teleinfo.TicMode.STANDARD:
        labels.extend(teleinfo.STANDARD_EASF_ATTRS.values())
        labels.extend(teleinfo.EASD_ATTRS.values())
    labels.extend(label for label in frame.indexes_wh if label not in labels)
    return labels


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
        self._attr_device_info = device_info(ieee)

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


class ZLinkyEnergySensor(CoordinatorEntity, SensorEntity):
    """An energy index sensor (kWh), or the total when key is 'TOTAL'.

    The v2 firmware leaves the standard summation attribute at 0, so the
    total sums the tier indexes instead. Values are stored in Wh on the
    meter and converted to kWh here.
    """

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR

    def __init__(
        self,
        coordinator: DataUpdateCoordinator,
        ieee: str,
        key: str,
        name: str,
    ) -> None:
        super().__init__(coordinator)
        self._key = key
        self._attr_name = name
        self._attr_unique_id = f"{ieee}_energy_{key.lower()}"
        self._attr_device_info = device_info(ieee)
        self._attr_icon = "mdi:sigma" if key == "TOTAL" else "mdi:counter"

    @property
    def native_value(self) -> float | None:
        """Return the index in kWh from the latest normalized frame."""
        data = self.coordinator.data
        if data is None:
            return None
        if self._key == "TOTAL":
            if not data.indexes_wh:
                return None
            return round(sum(data.indexes_wh.values()) / 1000, 3)
        value = data.indexes_wh.get(self._key)
        return round(value / 1000, 3) if value is not None else None


class ZLinkyPowerSensor(CoordinatorEntity, SensorEntity):
    """Live apparent power (VA) from the latest normalized frame."""

    _attr_has_entity_name = True
    _attr_device_class = SensorDeviceClass.APPARENT_POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "VA"
    _attr_icon = "mdi:flash"
    _attr_name = "Apparent power"

    def __init__(self, coordinator: DataUpdateCoordinator, ieee: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{ieee}_apparent_power"
        self._attr_device_info = device_info(ieee)

    @property
    def native_value(self) -> int | None:
        data = self.coordinator.data
        return data.apparent_power_va if data is not None else None
