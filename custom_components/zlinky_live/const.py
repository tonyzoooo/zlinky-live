"""Constants for the ZLinky Live integration.

Keep this module free of Home Assistant imports so it stays importable
in the plain-pytest test suite (loaded by path in tests/conftest.py).
"""

DOMAIN = "zlinky_live"

# Platforms will grow in later phases (binary_sensor, ...).
PLATFORMS: list[str] = ["sensor", "calendar"]

# ZHA device matching (LiXee ZLinky_TIC - v1 and v2 hardware report the
# same model string; prefix matching covers future revisions).
LIXEE_MANUFACTURER = "LiXee"
ZLINKY_MODEL = "ZLinky_TIC"
ZLINKY_MODEL_PREFIX = "ZLinky"

# LiXee manufacturer-specific cluster carrying the teleinfo attributes.
MANUFACTURER_CLUSTER_ID = 0xFF66


def is_zlinky_model(model: str | None) -> bool:
    """True for any ZLinky hardware revision (v1, v2, ...)."""
    return bool(model) and model.startswith(ZLINKY_MODEL_PREFIX)
