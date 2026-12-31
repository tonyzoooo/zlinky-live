"""Tests for the ZHA access glue - run with the HA venv (`make test-ha`)."""

from __future__ import annotations

from types import SimpleNamespace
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


def test_subscribe_uses_on_event_when_available():
    cluster = MagicMock()
    unsubscribe = MagicMock()
    cluster.on_event.return_value = unsubscribe
    received = []

    result = zha_access.subscribe_attribute_updates(
        cluster, lambda attr_id, value: received.append((attr_id, value))
    )

    assert result is unsubscribe
    cluster.on_event.assert_called_once()
    event_name, callback = cluster.on_event.call_args.args
    assert event_name == "attribute_updated"
    callback(SimpleNamespace(attribute_id=0x0001, value="ROUG"))
    assert received == [(0x0001, "ROUG")]


def test_subscribe_falls_back_to_legacy_listener():
    class LegacyCluster:
        def __init__(self):
            self.listeners = []

        def add_listener(self, listener):
            self.listeners.append(listener)

        def remove_listener(self, listener):
            self.listeners.remove(listener)

    cluster = LegacyCluster()
    received = []
    unsubscribe = zha_access.subscribe_attribute_updates(
        cluster, lambda attr_id, value: received.append((attr_id, value))
    )

    assert len(cluster.listeners) == 1
    cluster.listeners[0].attribute_updated(0x050F, 190, None)
    assert received == [(0x050F, 190)]
    unsubscribe()
    assert cluster.listeners == []
