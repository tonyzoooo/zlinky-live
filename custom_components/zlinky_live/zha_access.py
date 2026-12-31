"""Access to the ZLinky's raw zigpy device through ZHA.

Targets HA 2026.10+ (the `zha` package architecture); production runs
HA 2026.12.3. The raw zigpy device is reached through the gateway's
application controller, which keeps this independent of the radio stack.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from homeassistant.core import HomeAssistant

try:
    from homeassistant.components.zha.helpers import get_zha_gateway
except ImportError:  # minimal envs without ZHA's full runtime dep tree
    get_zha_gateway = None  # type: ignore[assignment]

_LOGGER = logging.getLogger(__name__)


def get_zigpy_device(hass: HomeAssistant, ieee: str) -> Any | None:
    """Return the raw zigpy device for `ieee`, or None when unavailable."""
    if get_zha_gateway is None:
        _LOGGER.error("ZHA helpers not importable (missing runtime deps)")
        return None
    try:
        gateway = get_zha_gateway(hass)
    except ValueError:
        _LOGGER.warning("ZHA gateway not available")
        return None
    controller = gateway.application_controller
    if controller is None:
        _LOGGER.warning("ZHA application controller not started")
        return None
    from zigpy.types import EUI64  # local import: zigpy is a ZHA runtime dep

    return controller.get_device(EUI64.convert(ieee))


def get_clusters(
    hass: HomeAssistant, ieee: str, endpoint_id: int = 1
) -> dict[int, Any]:
    """Return {cluster_id: cluster} for the device's endpoint (empty if unavailable)."""
    device = get_zigpy_device(hass, ieee)
    if device is None:
        return {}
    endpoint = device.endpoints.get(endpoint_id)
    if endpoint is None:
        _LOGGER.warning("endpoint %s not found on %s", endpoint_id, ieee)
        return {}
    return dict(endpoint.in_clusters)


def subscribe_attribute_updates(
    cluster: Any, callback: Callable[[int, Any], None]
) -> Callable[[], None]:
    """Subscribe to a cluster's attribute-report events.

    `callback` receives (attribute_id, value) for every self-reported
    attribute. Returns an unsubscribe callable. Uses zigpy's `on_event`
    API (zigpy >= 2.3) and falls back to the legacy `add_listener`
    protocol on older versions.
    """
    on_event = getattr(cluster, "on_event", None)
    if on_event is not None:

        def _on_event(event: Any) -> None:
            callback(event.attribute_id, event.value)

        return on_event("attribute_updated", _on_event)

    class _LegacyListener:
        def attribute_updated(
            self, attr_id: int, value: Any, timestamp: Any = None
        ) -> None:
            callback(attr_id, value)

    listener = _LegacyListener()
    cluster.add_listener(listener)

    def _unsubscribe() -> None:
        cluster.remove_listener(listener)

    return _unsubscribe
