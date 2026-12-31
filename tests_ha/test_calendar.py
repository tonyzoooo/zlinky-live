"""Tests for the calendar platform - run with `make test-ha`."""

from __future__ import annotations

from datetime import date, timedelta

from helpers import history_clusters
from homeassistant.const import Platform
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from test_init import ZLINKY_IEEE, _make_entry

from custom_components.zlinky_live import rte as rte_module
from custom_components.zlinky_live import teleinfo, zha_access
from custom_components.zlinky_live.calendar import build_events
from custom_components.zlinky_live.const import DOMAIN
from custom_components.zlinky_live.teleinfo import TempoColor


def test_build_events_filters_range_and_is_all_day():
    days = {
        date(2026, 12, 30): TempoColor.BLUE,
        date(2026, 12, 31): TempoColor.RED,
        date(2027, 1, 5): TempoColor.WHITE,
    }
    events = build_events(days, date(2026, 12, 31), date(2027, 1, 1))
    assert [event.summary for event in events] == ["Tempo red day"]
    assert events[0].all_day is True
    assert events[0].start == date(2026, 12, 31)
    assert events[0].end == date(2027, 1, 1)


async def test_calendar_and_day_counters(hass, enable_custom_integrations, monkeypatch):
    """Calendar exposes Tempo days; counters come from the season fetch."""
    today = dt_util.now().date()
    start = teleinfo.season_start(today)

    class FakeRteClient:
        def __init__(self, client_id, client_secret, fetch):
            pass

        async def async_get_calendars(self, start_date, end_date):
            days = []
            day = start
            while day <= today + timedelta(days=15):
                color = TempoColor.RED if day == today else TempoColor.BLUE
                days.append(rte_module.TempoDay(date=day, color=color))
                day += timedelta(days=1)
            return days

    monkeypatch.setattr(rte_module, "RteClient", FakeRteClient)
    monkeypatch.setattr(
        zha_access, "get_clusters", lambda hass, ieee: history_clusters()
    )
    entry = await _make_entry(
        hass,
        options={
            "rte_enabled": True,
            "rte_client_id": "id",
            "rte_client_secret": "secret",
        },
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    # Counters: all past season days blue in the fake, today red (not elapsed).
    frame = entry.runtime_data.coordinator.data
    assert frame.days_remaining is not None
    assert frame.days_remaining["red"] == 22
    assert frame.days_remaining["white"] == 43
    expected_blue = teleinfo.blue_day_quota(start) - (today - start).days
    assert frame.days_remaining["blue"] == expected_blue

    registry = er.async_get(hass)
    red_id = registry.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{ZLINKY_IEEE}_red_days_remaining"
    )
    assert hass.states.get(red_id).state == "22"
    assert hass.states.get(red_id).attributes["unit_of_measurement"] == "days"

    # Calendar: meter wins for today (fixture PTEC is blue, fake RTE says red).
    calendar_id = registry.async_get_entity_id(
        Platform.CALENDAR, DOMAIN, f"{ZLINKY_IEEE}_tempo_calendar"
    )
    assert calendar_id is not None
    state = hass.states.get(calendar_id)
    assert state is not None
    assert state.state == "on"
    assert state.attributes["message"] == "Tempo blue day"
    assert state.attributes["all_day"] is True


async def test_no_calendar_for_non_tempo_contract(
    hass, enable_custom_integrations, monkeypatch
):
    """A BASE history contract gets no empty Tempo calendar."""
    clusters = history_clusters()
    # OPTARIF becomes BASE, PTEC loses its Tempo color suffix and the
    # meter exposes no DEMAIN tomorrow color.
    clusters[0xFF66]._values[0x0000] = "BASE"
    clusters[0xFF66]._values.pop(0x0001, None)
    clusters[0x0702]._values[0x0020] = "BASE"
    monkeypatch.setattr(zha_access, "get_clusters", lambda hass, ieee: clusters)
    entry = await _make_entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        Platform.CALENDAR, DOMAIN, f"{ZLINKY_IEEE}_tempo_calendar"
    )
    assert entity_id is None
