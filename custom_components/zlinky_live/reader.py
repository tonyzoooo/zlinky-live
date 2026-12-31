"""Polling reader for the ZLinky's zigpy clusters.

Pure module (no Home Assistant imports): operates on duck-typed clusters
exposing `async read_attributes(list[int])`, which matches zigpy's Cluster
API. zigpy >= 2.0 returns a `(success, failure)` tuple of dicts; older
versions returned a plain dict — both shapes are accepted. The HA glue
(zha_access.py) provides the clusters.

Polling (rather than event subscription) is a deliberate phase-1 choice:
it is version-robust and tolerates the ZLinky v2 firmware's read errors —
a failed read is logged and skipped, never fatal to the loop.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from . import teleinfo

_LOGGER = logging.getLogger(__name__)

DEFAULT_INTERVAL = 30.0

# Superset of attributes polled on the manufacturer cluster; attributes that
# do not exist in the current TIC mode simply come back unsupported.
MANUFACTURER_ATTRS = [
    teleinfo.ATTR_TARIFF_OPTION,
    teleinfo.ATTR_TOMORROW_COLOR,
    teleinfo.ATTR_LINKY_MODE,
    teleinfo.ATTR_LTARF,
    teleinfo.ATTR_NTARF,
    teleinfo.ATTR_STGE,
    teleinfo.ATTR_EASD01,
    teleinfo.ATTR_EASD02,
    teleinfo.ATTR_EASD03,
    teleinfo.ATTR_EASD04,
]

# PTEC + all tier attributes (the history BBRx keys are a subset of the
# standard EASF keys, so the standard list covers both modes).
METERING_ATTRS = [teleinfo.ATTR_METERING_PTEC, *sorted(teleinfo.STANDARD_EASF_ATTRS)]

ELECTRICAL_ATTRS = [teleinfo.ATTR_APPARENT_POWER]


class ClusterLike(Protocol):
    """Duck type matching zigpy's Cluster read API."""

    async def read_attributes(
        self, attributes: list[int], allow_cache: bool = False
    ) -> dict[int, Any] | tuple[dict[int, Any], dict[int, Any]]: ...


class ZLinkyReader:
    """Polls the ZLinky clusters and produces normalized frames."""

    def __init__(
        self, clusters: dict[int, ClusterLike], interval: float = DEFAULT_INTERVAL
    ) -> None:
        self._clusters = clusters
        self._interval = interval

    async def _read_cluster(self, cluster_id: int, attrs: list[int]) -> dict[int, Any]:
        cluster = self._clusters.get(cluster_id)
        if cluster is None:
            _LOGGER.warning("cluster %s not available", hex(cluster_id))
            return {}
        try:
            result = await cluster.read_attributes(attrs, allow_cache=False)
        except Exception as err:  # v2 firmware read errors are expected
            _LOGGER.warning("read failed on cluster %s: %s", hex(cluster_id), err)
            return {}
        # zigpy >= 2.0 returns (success, failure); older versions a plain dict.
        # Failed/unsupported attributes are expected (mode-dependent attrs).
        success = result[0] if isinstance(result, tuple) else result
        if isinstance(result, tuple) and result[1]:
            _LOGGER.debug(
                "unsupported attributes on cluster %s: %s",
                hex(cluster_id),
                sorted(result[1]),
            )
        return {
            attr_id: value for attr_id, value in success.items() if value is not None
        }

    async def poll_once(self) -> teleinfo.NormalizedFrame | None:
        """Read all clusters once; None when nothing could be read at all."""
        manufacturer = await self._read_cluster(
            teleinfo.MANUFACTURER_CLUSTER_ID, MANUFACTURER_ATTRS
        )
        metering = await self._read_cluster(
            teleinfo.METERING_CLUSTER_ID, METERING_ATTRS
        )
        electrical = await self._read_cluster(
            teleinfo.ELECTRICAL_MEASUREMENT_CLUSTER_ID, ELECTRICAL_ATTRS
        )
        if not manufacturer and not metering and not electrical:
            return None
        return teleinfo.normalize(
            manufacturer,
            metering=metering or None,
            electrical=electrical or None,
        )

    async def run(
        self,
        on_frame: Callable[[teleinfo.NormalizedFrame], Awaitable[None] | None],
        stop: asyncio.Event | None = None,
    ) -> None:
        """Poll until `stop` is set, calling `on_frame` with each frame."""
        while stop is None or not stop.is_set():
            frame = await self.poll_once()
            if frame is not None:
                result = on_frame(frame)
                if result is not None:
                    await result
            await asyncio.sleep(self._interval)
