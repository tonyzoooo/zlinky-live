"""Constants for the ZLinky Tempo integration.

Keep this module free of Home Assistant imports so it stays importable
in the plain-pytest test suite (loaded by path in tests/conftest.py).
"""

DOMAIN = "zlinky_tempo"

# Platforms will grow in later phases (calendar, binary_sensor, ...).
PLATFORMS: list[str] = ["sensor"]

# ZHA device matching (LiXee ZLinky_TIC).
LIXEE_MANUFACTURER = "LiXee"
ZLINKY_MODEL = "ZLinky_TIC"

# LiXee manufacturer-specific cluster carrying the teleinfo attributes.
MANUFACTURER_CLUSTER_ID = 0xFF66
