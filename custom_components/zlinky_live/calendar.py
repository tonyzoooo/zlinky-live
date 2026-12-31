"""Calendar platform: Tempo day colors as all-day events.

The calendar merges the RTE season days (history plus tomorrow when
published) with the meter-derived today and tomorrow colors (the meter
wins on conflicts, same rule as the sensors). Without the RTE option it
still shows the meter's today/tomorrow.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
)
from homeassistant.util import dt as dt_util

from . import teleinfo


def build_events(
    days: dict[date, teleinfo.TempoColor], start: date, end: date
) -> list[CalendarEvent]:
    """All-day events for the known Tempo days within [start, end]."""
    events: list[CalendarEvent] = []
    for day, color in sorted(days.items()):
        if start <= day <= end:
            events.append(
                CalendarEvent(
                    summary=f"Tempo {color.value} day",
                    start=day,
                    end=day + timedelta(days=1),
                    description=f"EDF Tempo {color.value} day",
                )
            )
    return events


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Tempo calendar from a config entry.

    Only created for Tempo contracts: on Base or HP/HC setups the
    calendar would stay empty and only confuse. The first refresh has
    already run, so the frame usually knows the tariff; a Tempo meter
    whose colors all fail to read at setup gets the calendar after the
    next reload.
    """
    runtime = entry.runtime_data
    frame = runtime.coordinator.data
    is_tempo = frame is not None and (
        frame.today_color is not None
        or frame.tomorrow_color is not None
        or (frame.tariff_label or "").upper().startswith("BBR")
    )
    if not is_tempo:
        return
    async_add_entities(
        [ZLinkyTempoCalendar(runtime.coordinator, runtime.ieee, runtime.rte_days)]
    )


class ZLinkyTempoCalendar(CoordinatorEntity, CalendarEntity):
    """A calendar of Tempo day colors."""

    _attr_has_entity_name = True
    _attr_name = "Tempo calendar"
    _attr_icon = "mdi:calendar-month"

    def __init__(
        self,
        coordinator: DataUpdateCoordinator,
        ieee: str,
        rte_days: dict[date, teleinfo.TempoColor],
    ) -> None:
        super().__init__(coordinator)
        self._rte_days = rte_days
        self._attr_unique_id = f"{ieee}_tempo_calendar"
        self._attr_device_info = DeviceInfo(identifiers={("zha", ieee)})

    def _days(self) -> dict[date, teleinfo.TempoColor]:
        """Merged view: RTE days plus meter today/tomorrow (meter wins)."""
        days = dict(self._rte_days)
        frame = self.coordinator.data
        if frame is not None:
            today = dt_util.now().date()
            if frame.today_color is not None:
                days[today] = frame.today_color
            if frame.tomorrow_color is not None:
                days[today + timedelta(days=1)] = frame.tomorrow_color
        return days

    @property
    def event(self) -> CalendarEvent | None:
        """Return today's Tempo event, if the color is known."""
        today = dt_util.now().date()
        color = self._days().get(today)
        if color is None:
            return None
        return CalendarEvent(
            summary=f"Tempo {color.value} day",
            start=today,
            end=today + timedelta(days=1),
        )

    async def async_get_events(
        self,
        hass: HomeAssistant,
        start_date: datetime,
        end_date: datetime,
    ) -> list[CalendarEvent]:
        """Return the Tempo events within the requested range."""
        return build_events(self._days(), start_date.date(), end_date.date())
