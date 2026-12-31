"""Config flow tests - run with the HA venv (`make test-ha`)."""

from __future__ import annotations

from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.zlinky_live.const import DOMAIN

ZLINKY_IEEE = "00:11:22:33:44:55:66:77"


async def _add_zlinky(hass, model: str = "ZLinky_TIC", ieee: str = ZLINKY_IEEE):
    entry = MockConfigEntry(domain="zha", data={})
    entry.add_to_hass(hass)
    registry = dr.async_get(hass)
    return registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={("zha", ieee)},
        manufacturer="LiXee",
        model=model,
        name="ZLinky",
    )


async def _init_flow(hass):
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )


async def test_form_lists_zlinky(hass, enable_custom_integrations):
    await _add_zlinky(hass)
    result = await _init_flow(hass)
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {}


async def test_form_error_without_zlinky(hass, enable_custom_integrations):
    result = await _init_flow(hass)
    assert result["type"] == FlowResultType.FORM
    assert result["errors"] == {"base": "no_zlinky_found"}


async def test_create_entry(hass, enable_custom_integrations):
    device = await _add_zlinky(hass)
    result = await _init_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"device_id": device.id}
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["title"] == "ZLinky"
    assert result["data"] == {"device_id": device.id}


async def test_v2_model_matched(hass, enable_custom_integrations):
    """Prefix matching must catch model variants beyond the exact string."""
    device = await _add_zlinky(hass, model="ZLinky_TICv2")
    result = await _init_flow(hass)
    assert result["type"] == FlowResultType.FORM
    assert result["errors"] == {}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"device_id": device.id}
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY


async def test_duplicate_aborts(hass, enable_custom_integrations):
    device = await _add_zlinky(hass)
    result = await _init_flow(hass)
    await hass.config_entries.flow.async_configure(
        result["flow_id"], {"device_id": device.id}
    )
    result = await _init_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"device_id": device.id}
    )
    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "already_configured"


def _make_options_entry(hass) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"device_id": "x"},
        unique_id="x",
        options={},
    )
    entry.add_to_hass(hass)
    return entry


async def test_options_form(hass, enable_custom_integrations):
    entry = _make_options_entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "init"


async def test_options_missing_credentials(hass, enable_custom_integrations):
    entry = _make_options_entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"rte_enabled": True, "rte_client_id": "", "rte_client_secret": ""},
    )
    assert result["type"] == FlowResultType.FORM
    assert result["errors"] == {"base": "missing_credentials"}


async def test_options_save(hass, enable_custom_integrations):
    entry = _make_options_entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "rte_enabled": True,
            "rte_client_id": "myid",
            "rte_client_secret": "mysecret",
        },
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert entry.options["rte_enabled"] is True
    assert entry.options["rte_client_id"] == "myid"
    assert entry.options["rte_client_secret"] == "mysecret"


async def test_options_price_defaults(hass, enable_custom_integrations):
    """Submitting the options form without price fields keeps them off."""
    entry = _make_options_entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert entry.options["prices_enabled"] is False
    assert entry.options["subscribed_power"] == 9


async def test_options_save_prices(hass, enable_custom_integrations):
    """Price options are stored when provided."""
    entry = _make_options_entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"prices_enabled": True, "subscribed_power": 12},
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert entry.options["prices_enabled"] is True
    assert entry.options["subscribed_power"] == 12
