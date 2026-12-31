"""Shared device info for the ZLinky Live entities.

Home Assistant namespaces device identifiers per config entry, so these
entities cannot attach to the ZHA device itself: they get a device of
their own, and the device page shows the ZHA device under "Linked
devices" (same hardware, other integration). The explicit name,
manufacturer and model keep the two devices distinguishable in the
device list. A name the user sets in the UI (name_by_user) always wins
over this default.
"""

from homeassistant.helpers.device_registry import DeviceInfo

from .const import LIXEE_MANUFACTURER, ZLINKY_MODEL

# Distinct from the ZHA device name so the two devices sharing this
# hardware are tellable apart at a glance.
DEVICE_NAME = "ZLinky meter"


def device_info(ieee: str) -> DeviceInfo:
    """Device info for the meter data device linked to the ZHA device."""
    return DeviceInfo(
        identifiers={("zha", ieee)},
        manufacturer=LIXEE_MANUFACTURER,
        model=ZLINKY_MODEL,
        name=DEVICE_NAME,
    )
