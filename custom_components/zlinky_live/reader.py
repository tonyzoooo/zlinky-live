"""Polling reader for the ZLinky's zigpy clusters.

Pure module (no Home Assistant imports): operates on duck-typed clusters
exposing `async read_attributes(list[int])`, which matches zigpy's Cluster
API. zigpy >= 2.0 returns a `(success, failure)` tuple of dicts; older
versions returned a plain dict — both shapes are accepted. The HA glue
(zha_access.py) provides the clusters.

Hybrid polling: fast-changing attributes (PTEC, apparent power) are polled
on the fast interval, slow-changing ones (Tempo colors, tariff option,
mode, energy indexes) on the slow interval. On top of that,
`handle_attribute_update` lets the HA glue push zigpy attribute-report
events straight into the state stores, giving instant updates when the
firmware self-reports (the v2 reports apparent power roughly every 18 s).
All sources merge into per-cluster stores, so a frame always combines the
last known values from every source.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from . import teleinfo

_LOGGER = logging.getLogger(__name__)

DEFAULT_FAST_INTERVAL = 30.0
DEFAULT_SLOW_INTERVAL = 600.0

# Slow-changing attributes on the manufacturer cluster (0xFF66); attributes
# that do not exist in the current TIC mode simply come back unsupported.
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

# Fast-changing: PTEC (current period + today's color) and apparent power.
METERING_FAST_ATTRS = [teleinfo.ATTR_METERING_PTEC]
ELECTRICAL_ATTRS = [teleinfo.ATTR_APPARENT_POWER]

# Slow-changing: the energy tier indexes (history BBRx keys are a subset of
# the standard EASF keys, so the standard list covers both modes).
METERING_SLOW_ATTRS = sorted(teleinfo.STANDARD_EASF_ATTRS)
METERING_ATTRS = METERING_FAST_ATTRS + METERING_SLOW_ATTRS

# Attributes we act on when the firmware self-reports them.
TRACKED_ATTRS: dict[int, frozenset[int]] = {
    teleinfo.MANUFACTURER_CLUSTER_ID: frozenset(MANUFACTURER_ATTRS),
    teleinfo.METERING_CLUSTER_ID: frozenset(METERING_ATTRS),
    teleinfo.ELECTRICAL_MEASUREMENT_CLUSTER_ID: frozenset(ELECTRICAL_ATTRS),
}


class ClusterLike(Protocol):
    """Duck type matching zigpy's Cluster read API."""

    async def read_attributes(
        self, attributes: list[int], allow_cache: bool = False
    ) -> dict[int, Any] | tuple[dict[int, Any], dict[int, Any]]: ...


class ZLinkyReader:
    """Polls the ZLinky clusters and produces normalized frames.

    Keeps the last raw attribute values per cluster so fast polls, slow
    polls and attribute-report events all merge into one coherent frame.
    """

    def __init__(
        self,
        clusters: dict[int, ClusterLike],
        fast_interval: float = DEFAULT_FAST_INTERVAL,
        slow_interval: float = DEFAULT_SLOW_INTERVAL,
    ) -> None:
        self._clusters = clusters
        self.fast_interval = fast_interval
        self.slow_interval = slow_interval
        self._manufacturer: dict[int, Any] = {}
        self._metering: dict[int, Any] = {}
        self._electrical: dict[int, Any] = {}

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
        values = {
            attr_id: value for attr_id, value in success.items() if value is not None
        }
        # Field-diagnosis aid: raw meter answers only (no network key
        # material), safe to paste from the HA log viewer.
        _LOGGER.debug(
            "cluster %s read: %s",
            hex(cluster_id),
            {hex(k): v for k, v in values.items()},
        )
        return values

    def _store(self, cluster_id: int) -> dict[int, Any] | None:
        if cluster_id == teleinfo.MANUFACTURER_CLUSTER_ID:
            return self._manufacturer
        if cluster_id == teleinfo.METERING_CLUSTER_ID:
            return self._metering
        if cluster_id == teleinfo.ELECTRICAL_MEASUREMENT_CLUSTER_ID:
            return self._electrical
        return None

    def _frame(self) -> teleinfo.NormalizedFrame | None:
        """Normalize the current stores; None when nothing is known yet."""
        if not (self._manufacturer or self._metering or self._electrical):
            return None
        frame = teleinfo.normalize(
            self._manufacturer,
            metering=self._metering or None,
            electrical=self._electrical or None,
        )
        _LOGGER.debug(
            "frame: mode=%s today=%s tomorrow=%s period=%s power=%s "
            "manufacturer_attrs=%s",
            frame.mode.value,
            frame.today_color,
            frame.tomorrow_color,
            frame.current_period,
            frame.apparent_power_va,
            sorted(hex(k) for k in self._manufacturer),
        )
        return frame

    async def _poll(
        self, reads: list[tuple[int, list[int]]]
    ) -> teleinfo.NormalizedFrame | None:
        for cluster_id, attrs in reads:
            store = self._store(cluster_id)
            if store is not None:
                store.update(await self._read_cluster(cluster_id, attrs))
        return self._frame()

    async def poll_fast(self) -> teleinfo.NormalizedFrame | None:
        """Read the fast-changing attributes (PTEC, apparent power)."""
        return await self._poll(
            [
                (teleinfo.METERING_CLUSTER_ID, METERING_FAST_ATTRS),
                (teleinfo.ELECTRICAL_MEASUREMENT_CLUSTER_ID, ELECTRICAL_ATTRS),
            ]
        )

    async def poll_slow(self) -> teleinfo.NormalizedFrame | None:
        """Read the slow-changing attributes (0xFF66 set + energy indexes)."""
        return await self._poll(
            [
                (teleinfo.MANUFACTURER_CLUSTER_ID, MANUFACTURER_ATTRS),
                (teleinfo.METERING_CLUSTER_ID, METERING_SLOW_ATTRS),
            ]
        )

    async def poll_once(self) -> teleinfo.NormalizedFrame | None:
        """Read everything once (full refresh); None when nothing readable."""
        return await self._poll(
            [
                (teleinfo.MANUFACTURER_CLUSTER_ID, MANUFACTURER_ATTRS),
                (teleinfo.METERING_CLUSTER_ID, METERING_ATTRS),
                (teleinfo.ELECTRICAL_MEASUREMENT_CLUSTER_ID, ELECTRICAL_ATTRS),
            ]
        )

    def handle_attribute_update(
        self, cluster_id: int, attr_id: int, value: Any
    ) -> teleinfo.NormalizedFrame | None:
        """Merge one self-reported attribute value into the stores.

        Returns the refreshed frame, or None when the attribute is not one
        we track (or carries no value).
        """
        tracked = TRACKED_ATTRS.get(cluster_id)
        if tracked is None or attr_id not in tracked or value is None:
            return None
        store = self._store(cluster_id)
        if store is None:
            return None
        _LOGGER.debug(
            "event: cluster %s attr %s = %r", hex(cluster_id), hex(attr_id), value
        )
        store[attr_id] = value
        return self._frame()

    async def run(
        self,
        on_frame: Callable[[teleinfo.NormalizedFrame], Awaitable[None] | None],
        stop: asyncio.Event | None = None,
    ) -> None:
        """Full-poll loop for standalone use (HA wires fast/slow itself)."""
        while stop is None or not stop.is_set():
            frame = await self.poll_once()
            if frame is not None:
                result = on_frame(frame)
                if result is not None:
                    await result
            await asyncio.sleep(self.fast_interval)
