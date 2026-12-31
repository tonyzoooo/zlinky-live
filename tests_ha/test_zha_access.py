"""Tests for the ZHA access glue — run with the HA venv (`make test-ha`)."""

from __future__ import annotations

from unittest.mock import MagicMock

from custom_components.zlinky_live import zha_access

ZLINKY_IEEE = "00:11:22:33:44:55:66:77"


def _fake_gateway(clusters: dict | None = None) -> MagicMock:
    gateway = MagicMock()
    controller = MagicMock()
    if clusters is not None:
        endpoint = MagicMock()
        endpoint.in_clusters = clusters
        device = MagicMock()
        device.endpoints = {1: endpoint}
        controller.get_device.return_value = device
    else:
        controller.get_device.return_value = None
    gateway.application_controller = controller
    return gateway


async def test_get_clusters_returns_endpoint_clusters(hass, monkeypatch):
    clusters = {0xFF66: MagicMock(), 0x0702: MagicMock()}
    monkeypatch.setattr(
        zha_access, "get_zha_gateway", lambda hass: _fake_gateway(clusters)
    )
    result = zha_access.get_clusters(hass, ZLINKY_IEEE)
    assert set(result) == {0xFF66, 0x0702}


async def test_get_clusters_no_gateway(hass, monkeypatch):
    def raise_no_gateway(hass):
        raise ValueError("No gateway object exists")

    monkeypatch.setattr(zha_access, "get_zha_gateway", raise_no_gateway)
    assert zha_access.get_clusters(hass, ZLINKY_IEEE) == {}


async def test_get_clusters_device_not_found(hass, monkeypatch):
    monkeypatch.setattr(zha_access, "get_zha_gateway", lambda hass: _fake_gateway())
    assert zha_access.get_clusters(hass, ZLINKY_IEEE) == {}
