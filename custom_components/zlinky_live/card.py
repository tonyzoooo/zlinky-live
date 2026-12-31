"""Lovelace card serving and resource registration for ZLinky Live.

Kept separate from the setup orchestration in __init__.py so the card
lifecycle can be reviewed and changed independently. The card itself
lives in www/zlinky-live-card.js.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

_LOGGER = logging.getLogger(__name__)

CARD_STATIC_URL = "/zlinky_live_card/zlinky-live-card.js"
CARD_REGISTERED_KEY = "zlinky_live_card_registered"


async def async_register_lovelace_card(hass: HomeAssistant) -> None:
    """Serve the Lovelace card JS and register it as a dashboard resource.

    Idempotent per HA run. In storage-mode dashboards the resource is
    created automatically; in YAML mode (or when lovelace is absent)
    only the static path is served and the log explains the manual step.
    The card is optional: failures are logged and never break setup.
    """
    if hass.data.get(CARD_REGISTERED_KEY):
        return
    hass.data[CARD_REGISTERED_KEY] = True

    if hass.http is None:
        _LOGGER.warning("HTTP component unavailable; card not served")
        return
    from homeassistant.components.http.server import StaticPathConfig

    card_path = Path(__file__).parent / "www" / "zlinky-live-card.js"
    try:
        await hass.http.async_register_static_paths(
            [StaticPathConfig(CARD_STATIC_URL, str(card_path), cache_headers=False)]
        )
    except Exception as err:
        _LOGGER.warning("Could not serve the ZLinky Live card: %s", err)
        return

    try:
        from homeassistant.components.lovelace.const import (
            LOVELACE_DATA,
            MODE_STORAGE,
        )

        data = hass.data.get(LOVELACE_DATA)
        if data is None or data.resource_mode != MODE_STORAGE:
            _LOGGER.info(
                "ZLinky Live card served at %s; add it manually as a "
                "dashboard resource of type module (YAML mode)",
                CARD_STATIC_URL,
            )
            return
        collection = data.resources
        await collection.async_load()
        urls = {item.get("url") for item in (collection.async_items() or [])}
        if CARD_STATIC_URL not in urls:
            await collection.async_create_item(
                {"res_type": "module", "url": CARD_STATIC_URL}
            )
            _LOGGER.info(
                "Registered ZLinky Live card as a Lovelace resource: %s",
                CARD_STATIC_URL,
            )
    except Exception as err:  # lovelace internals vary across versions
        _LOGGER.warning(
            "Could not auto-register the ZLinky Live card resource (%s). "
            "Add %s manually as a dashboard resource of type module.",
            err,
            CARD_STATIC_URL,
        )
