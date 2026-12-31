"""Tests for the integration setup wiring — run with `make test-ha`."""

from __future__ import annotations

import asyncio

from helpers import history_clusters
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import Platform
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.zlinky_live import zha_access
from custom_components.zlinky_live.const import DOMAIN

ZLINKY_IEEE = "00:11:22:33:44:55:66:77"


async def _make_entry(hass) -> MockConfigEntry:
    zha_entry = MockConfigEntry(domain="zha", data={})
    zha_entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=zha_entry.entry_id,
        identifiers={("zha", ZLINKY_IEEE)},
        manufacturer="LiXee",
        model="ZLinky_TIC",
        name="ZLinky",
    )
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"device_id": device.id},
        unique_id=device.id,
    )
    entry.add_to_hass(hass)
    return entry


async def test_setup_creates_coordinator_and_sensors(
    hass, enable_custom_integrations, monkeypatch
):
    monkeypatch.setattr(
        zha_access, "get_clusters", lambda hass, ieee: history_clusters()
    )
    entry = await _make_entry(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    runtime = entry.runtime_data
    assert runtime.ieee == ZLINKY_IEEE

    frame = runtime.coordinator.data
    assert frame is not None
    assert frame.today_color is not None and frame.today_color.value == "blue"
    assert frame.tomorrow_color is not None and frame.tomorrow_color.value == "red"
    assert frame.apparent_power_va == 190

    registry = er.async_get(hass)
    expected_states = {
        "today_color": "blue",
        "tomorrow_color": "red",
        "current_period": "HC",
        "tic_mode": "historique",
    }
    for key, expected in expected_states.items():
        entity_id = registry.async_get_entity_id(
            Platform.SENSOR, DOMAIN, f"{ZLINKY_IEEE}_{key}"
        )
        assert entity_id is not None, key
        state = hass.states.get(entity_id)
        assert state is not None, key
        assert state.state == expected, key

    expected_icons = {
        "today_color": "mdi:thumb-up",  # blue day = good day
        "tomorrow_color": "mdi:alert-outline",  # red day tomorrow
        "current_period": "mdi:weather-night",  # HC
        "tic_mode": "mdi:information-outline",
    }
    for key, expected in expected_icons.items():
        entity_id = registry.async_get_entity_id(
            Platform.SENSOR, DOMAIN, f"{ZLINKY_IEEE}_{key}"
        )
        state = hass.states.get(entity_id)
        assert state.attributes.get("icon") == expected, key


async def test_attribute_event_updates_sensors(
    hass, enable_custom_integrations, monkeypatch
):
    """A firmware self-report must refresh the coordinator and sensors."""
    clusters = history_clusters()
    monkeypatch.setattr(zha_access, "get_clusters", lambda hass, ieee: clusters)
    entry = await _make_entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{ZLINKY_IEEE}_today_color"
    )
    assert hass.states.get(entity_id).state == "blue"

    # Firmware self-reports PTEC = HPJR (peak period, red day).
    clusters[0x0702].emit_attribute(0x0020, "HPJR")
    await asyncio.sleep(0)
    await hass.async_block_till_done()

    frame = entry.runtime_data.coordinator.data
    assert frame.today_color.value == "red"
    assert frame.current_period.value == "HP"
    assert hass.states.get(entity_id).state == "red"

    # ... and apparent power on the electrical cluster.
    clusters[0x0B04].emit_attribute(0x050F, 420)
    await asyncio.sleep(0)
    await hass.async_block_till_done()
    assert entry.runtime_data.coordinator.data.apparent_power_va == 420


async def test_unload_removes_listeners(hass, enable_custom_integrations, monkeypatch):
    clusters = history_clusters()
    monkeypatch.setattr(zha_access, "get_clusters", lambda hass, ieee: clusters)
    entry = await _make_entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert all(cluster.event_listeners for cluster in clusters.values())

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.NOT_LOADED
    assert all(not cluster.event_listeners for cluster in clusters.values())


async def test_setup_retries_when_clusters_unavailable(
    hass, enable_custom_integrations, monkeypatch
):
    monkeypatch.setattr(zha_access, "get_clusters", lambda hass, ieee: {})
    entry = await _make_entry(hass)

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_setup_error_when_device_missing(hass, enable_custom_integrations):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"device_id": "nonexistent"},
        unique_id="nonexistent",
    )
    entry.add_to_hass(hass)

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.SETUP_ERROR
