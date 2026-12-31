"""Tests for the integration setup wiring - run with `make test-ha`."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import ClassVar

from helpers import history_clusters
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import Platform
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.zlinky_live import rte as rte_module
from custom_components.zlinky_live import zha_access
from custom_components.zlinky_live.const import DOMAIN
from custom_components.zlinky_live.teleinfo import TempoColor

ZLINKY_IEEE = "00:11:22:33:44:55:66:77"


async def _make_entry(hass, options: dict | None = None) -> MockConfigEntry:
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
        options=options or {},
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
        "today_color": "mdi:emoticon-happy",  # blue day = good day
        "tomorrow_color": "mdi:emoticon-sad-outline",  # red day tomorrow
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


def _fake_rte_client(today_color: TempoColor, tomorrow_color: TempoColor):
    """Build a fake RteClient class returning fixed calendar days."""
    today = dt_util.now().date()

    class FakeRteClient:
        def __init__(self, client_id, client_secret, fetch):
            pass

        async def async_get_calendars(self, start, end):
            return [
                rte_module.TempoDay(date=today, color=today_color),
                rte_module.TempoDay(
                    date=today + timedelta(days=1), color=tomorrow_color
                ),
            ]

    return FakeRteClient


async def test_rte_tomorrow_fallback_and_coherence(
    hass, enable_custom_integrations, monkeypatch
):
    """RTE fills tomorrow's color when the meter has none; coherence ok."""
    monkeypatch.setattr(
        rte_module, "RteClient", _fake_rte_client(TempoColor.BLUE, TempoColor.RED)
    )
    clusters = history_clusters()
    clusters[0xFF66]._values.pop(0x0001, None)  # meter exposes no DEMAIN
    monkeypatch.setattr(zha_access, "get_clusters", lambda hass, ieee: clusters)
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

    frame = entry.runtime_data.coordinator.data
    assert frame.tomorrow_color is TempoColor.RED
    assert frame.tomorrow_color_source == "rte"
    assert frame.coherence == "ok"  # meter PTEC blue, RTE today blue

    registry = er.async_get(hass)
    tomorrow_id = registry.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{ZLINKY_IEEE}_tomorrow_color"
    )
    assert hass.states.get(tomorrow_id).state == "red"
    coherence_id = registry.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{ZLINKY_IEEE}_tempo_coherence"
    )
    assert hass.states.get(coherence_id).state == "ok"


async def test_rte_coherence_mismatch_and_meter_priority(
    hass, enable_custom_integrations, monkeypatch
):
    """Meter and RTE disagree: flagged, and the meter keeps priority."""
    monkeypatch.setattr(
        rte_module, "RteClient", _fake_rte_client(TempoColor.RED, TempoColor.BLUE)
    )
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

    frame = entry.runtime_data.coordinator.data
    # Meter PTEC says blue today, RTE says red: mismatch flagged.
    assert frame.coherence == "mismatch"
    # Meter DEMAIN says red tomorrow: meter wins over RTE blue.
    assert frame.tomorrow_color is TempoColor.RED
    assert frame.tomorrow_color_source == "meter"

    registry = er.async_get(hass)
    coherence_id = registry.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{ZLINKY_IEEE}_tempo_coherence"
    )
    assert hass.states.get(coherence_id).state == "mismatch"


async def test_consumption_sensors(hass, enable_custom_integrations, monkeypatch):
    """Energy indexes, total consumption and live power are exposed."""
    monkeypatch.setattr(
        zha_access, "get_clusters", lambda hass, ieee: history_clusters()
    )
    entry = await _make_entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)

    def state_of(unique_id: str):
        entity_id = registry.async_get_entity_id(Platform.SENSOR, DOMAIN, unique_id)
        assert entity_id is not None, unique_id
        state = hass.states.get(entity_id)
        assert state is not None, unique_id
        return state

    # Fixture indexes (Wh): 1000001 + 2000002 + 300003 + 400004 + 500005 + 600006
    total = state_of(f"{ZLINKY_IEEE}_energy_total")
    assert total.state == "4800.021"
    assert total.attributes["unit_of_measurement"] == "kWh"
    assert total.attributes["device_class"] == "energy"
    assert total.attributes["state_class"] == "total_increasing"

    blue_off_peak = state_of(f"{ZLINKY_IEEE}_energy_bbrhcjb")
    assert blue_off_peak.state == "1000.001"
    assert blue_off_peak.attributes["unit_of_measurement"] == "kWh"

    power = state_of(f"{ZLINKY_IEEE}_apparent_power")
    assert power.state == "190"
    assert power.attributes["unit_of_measurement"] == "VA"
    assert power.attributes["device_class"] == "apparent_power"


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


def _fake_price_book(price: float):
    """Build a fake PriceBook class returning a fixed price."""

    class FakePriceBook:
        errors: ClassVar[dict] = {}
        calls: ClassVar[list] = []

        def __init__(self, fetch_text):
            pass

        async def async_load(self):
            pass

        def price_for(self, option, on, power_kva, period, color):
            FakePriceBook.calls.append((option, power_kva, period, color))
            return price

        def subscription_for(self, option, on, power_kva):
            return 120.0

    return FakePriceBook


async def test_energy_price_sensor(hass, enable_custom_integrations, monkeypatch):
    """CRE price data feeds the energy price sensor from color and period."""
    from custom_components.zlinky_live import prices as prices_module

    fake_book = _fake_price_book(0.1356)
    monkeypatch.setattr(prices_module, "PriceBook", fake_book)
    monkeypatch.setattr(
        zha_access, "get_clusters", lambda hass, ieee: history_clusters()
    )
    entry = await _make_entry(
        hass, options={"prices_enabled": True, "subscribed_power": 9}
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    frame = entry.runtime_data.coordinator.data
    # Fixture: OPTARIF BBR( -> tempo, PTEC HCJB -> off-peak on a blue day.
    assert (fake_book.calls[-1]) == ("tempo", 9, "hc", "blue")
    assert frame.price_eur_kwh == 0.1356

    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{ZLINKY_IEEE}_energy_price"
    )
    assert entity_id is not None
    state = hass.states.get(entity_id)
    assert state is not None
    assert state.state == "0.1356"
    assert state.attributes.get("unit_of_measurement") == "EUR/kWh"

    assert frame.subscription_eur_year == 120.0
    sub_id = registry.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{ZLINKY_IEEE}_subscription_price"
    )
    assert sub_id is not None
    sub_state = hass.states.get(sub_id)
    assert sub_state is not None
    assert sub_state.state == "120.0"
    assert sub_state.attributes.get("unit_of_measurement") == "EUR/year"


async def test_price_sensor_absent_when_disabled(
    hass, enable_custom_integrations, monkeypatch
):
    """Without the option, no price is computed and the sensor stays unknown."""
    monkeypatch.setattr(
        zha_access, "get_clusters", lambda hass, ieee: history_clusters()
    )
    entry = await _make_entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    frame = entry.runtime_data.coordinator.data
    assert frame.price_eur_kwh is None
    assert frame.subscription_eur_year is None


async def test_setup_does_not_block_on_slow_rte(
    hass, enable_custom_integrations, monkeypatch
):
    """Setup completes while the initial RTE fetch is still pending."""
    import asyncio as _asyncio

    gate = _asyncio.Event()

    class SlowRteClient:
        def __init__(self, client_id, client_secret, fetch):
            pass

        async def async_get_calendars(self, start, end):
            await gate.wait()
            return []

    monkeypatch.setattr(rte_module, "RteClient", SlowRteClient)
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
    # Without the background-task fix this await would hang on the gate.
    assert await hass.config_entries.async_setup(entry.entry_id)
    gate.set()
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED


async def test_optional_sensors_hidden_when_options_off(
    hass, enable_custom_integrations, monkeypatch
):
    """Without the options, optional sensors are not created at all."""
    monkeypatch.setattr(
        zha_access, "get_clusters", lambda hass, ieee: history_clusters()
    )
    entry = await _make_entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    for key in (
        "tempo_coherence",
        "red_days_remaining",
        "white_days_remaining",
        "blue_days_remaining",
        "energy_price",
        "subscription_price",
    ):
        entity_id = registry.async_get_entity_id(
            Platform.SENSOR, DOMAIN, f"{ZLINKY_IEEE}_{key}"
        )
        assert entity_id is None, key

    # Core sensors are still there.
    for key in ("today_color", "current_period", "tic_mode"):
        entity_id = registry.async_get_entity_id(
            Platform.SENSOR, DOMAIN, f"{ZLINKY_IEEE}_{key}"
        )
        assert entity_id is not None, key


async def test_rte_empty_fetch_keeps_previous_days(
    hass, enable_custom_integrations, monkeypatch
):
    """An empty RTE payload must not wipe previously fetched days."""
    from pytest_homeassistant_custom_component.common import (
        async_fire_time_changed,
    )

    today = dt_util.now().date()
    calls = 0

    class FlakyRteClient:
        def __init__(self, client_id, client_secret, fetch):
            pass

        async def async_get_calendars(self, start, end):
            nonlocal calls
            calls += 1
            if calls > 1:
                return []
            return [
                rte_module.TempoDay(date=today, color=TempoColor.BLUE),
                rte_module.TempoDay(
                    date=today + timedelta(days=1), color=TempoColor.RED
                ),
            ]

    monkeypatch.setattr(rte_module, "RteClient", FlakyRteClient)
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
    assert entry.runtime_data.rte_days.get(today) is TempoColor.BLUE

    # The 6h refresh returns an empty payload: previous days are kept.
    async_fire_time_changed(hass, dt_util.now() + timedelta(hours=6, seconds=1))
    await hass.async_block_till_done()
    assert calls >= 2
    assert entry.runtime_data.rte_days.get(today) is TempoColor.BLUE
    assert entry.runtime_data.rte_days.get(today + timedelta(days=1)) is TempoColor.RED


async def test_lovelace_card_served_and_registered(
    hass, enable_custom_integrations, monkeypatch
):
    """Setup serves the card JS and registers it once per HA run."""
    from custom_components.zlinky_live.card import (
        CARD_REGISTERED_KEY,
        async_register_lovelace_card,
    )

    monkeypatch.setattr(
        zha_access, "get_clusters", lambda hass, ieee: history_clusters()
    )
    entry = await _make_entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert hass.data.get(CARD_REGISTERED_KEY) is True
    # Idempotent: a second call (e.g. after a reload) is a no-op.
    await async_register_lovelace_card(hass)
    await async_register_lovelace_card(hass)
    assert hass.data.get(CARD_REGISTERED_KEY) is True


async def test_meter_device_is_distinct_from_zha_device(
    hass, enable_custom_integrations, monkeypatch
):
    """Our device carries an explicit name so it is tellable from ZHA's.

    HA namespaces device identifiers per config entry, so the entities
    cannot attach to the ZHA device itself; they get a linked device.
    """
    from custom_components.zlinky_live.device import DEVICE_NAME

    monkeypatch.setattr(
        zha_access, "get_clusters", lambda hass, ieee: history_clusters()
    )
    entry = await _make_entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    registry = dr.async_get(hass)
    devices = dr.async_entries_for_config_entry(registry, entry.entry_id)
    assert len(devices) == 1
    device = devices[0]
    assert device.name == DEVICE_NAME == "ZLinky meter"
    assert device.manufacturer == "LiXee"
    assert device.model == "ZLinky_TIC"
    assert device.identifiers == {("zha", ZLINKY_IEEE)}

    # The ZHA device stays separate and is reachable as the linked device.
    zha_devices = [d for d in registry.devices if d.id != device.id]
    assert len(zha_devices) == 1
    assert zha_devices[0].name == "ZLinky"

    # Entities belong to our device, not the ZHA one.
    entity_registry = er.async_get(hass)
    entity_id = entity_registry.async_get_entity_id(
        Platform.SENSOR, DOMAIN, f"{ZLINKY_IEEE}_today_color"
    )
    assert entity_registry.async_get(entity_id).device_id == device.id
