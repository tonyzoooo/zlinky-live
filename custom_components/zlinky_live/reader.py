"""Polling reader for the ZLinky's zigpy clusters.

Pure module (no Home Assistant imports): operates on duck-typed clusters
exposing `async read_attributes(list[int])`, which matches zigpy's Cluster
API. zigpy >= 2.0 returns a `(success, failure)` tuple of dicts; older
versions returned a plain dict - both shapes are accepted. The HA glue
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
    teleinfo.ATTR_TARIFF_PERIOD,
    teleinfo.ATTR_POWER_EXCEEDANCE,
    teleinfo.ATTR_LINKY_STATUS,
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
# the standard EASF keys, so the standard list covers both modes) plus the
# history BASE contract index on 0x0000.
METERING_SLOW_ATTRS = sorted(
    set(teleinfo.STANDARD_EASF_ATTRS) | {teleinfo.ATTR_METERING_BASE_INDEX}
)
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
        values = {
            attr_id: value for attr_id, value in success.items() if value is not None
        }
        if _LOGGER.isEnabledFor(logging.DEBUG):
            if isinstance(result, tuple) and result[1]:
                _LOGGER.debug(
                    "unsupported attributes on cluster %s: %s",
                    hex(cluster_id),
                    sorted(result[1]),
                )
            # Field-diagnosis aid: raw meter answers only (no network key
            # material), safe to paste from the HA log viewer.
            _LOGGER.debug(
                "cluster %s read: %s",
                hex(cluster_id),
                {hex(k): v for k, v in values.items()},
            )
        return values

    async def _read_cluster_raw(
        self, cluster_id: int, attrs: list[int]
    ) -> dict[int, Any]:
        """Read attributes without zigpy's typed conversion.

        Required for metering attr 0x0020 (PTEC): zigpy's standard Metering
        cluster defines that ID as `active_register_tier_delivered` (an
        enum), but the ZLinky firmware sends a PTEC string there - the typed
        read dies with `KeyError: 'HPJB'`. The raw read deserializes by the
        wire type byte, so the string survives. Falls back to the typed
        read on clusters without `read_attributes_raw`.
        """
        cluster = self._clusters.get(cluster_id)
        if cluster is None:
            _LOGGER.warning("cluster %s not available", hex(cluster_id))
            return {}
        read_raw = getattr(cluster, "read_attributes_raw", None)
        if read_raw is None:
            return await self._read_cluster(cluster_id, attrs)
        try:
            result = await read_raw(attrs)
        except Exception as err:
            _LOGGER.warning("raw read failed on cluster %s: %s", hex(cluster_id), err)
            return {}
        records = result
        if isinstance(result, tuple):
            records = result[0]
        elif not isinstance(result, list):
            records = getattr(result, "status_records", None)
            if records is None:
                try:
                    records = result[0]
                except Exception:
                    records = []
        values: dict[int, Any] = {}
        for record in records or []:
            if getattr(record, "status", None) != 0:  # foundation.Status.SUCCESS
                continue
            typed = getattr(record, "value", None)
            value = getattr(typed, "value", typed)
            attr_id = getattr(record, "attrid", None)
            if attr_id is not None and value is not None:
                values[int(attr_id)] = value
        if _LOGGER.isEnabledFor(logging.DEBUG):
            _LOGGER.debug(
                "cluster %s raw read: %s",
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
        if _LOGGER.isEnabledFor(logging.DEBUG):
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
        self, reads: list[tuple[int, list[int], bool]]
    ) -> teleinfo.NormalizedFrame | None:
        for cluster_id, attrs, raw in reads:
            store = self._store(cluster_id)
            if store is None:
                continue
            if raw:
                store.update(await self._read_cluster_raw(cluster_id, attrs))
            else:
                store.update(await self._read_cluster(cluster_id, attrs))
        return self._frame()

    async def poll_fast(self) -> teleinfo.NormalizedFrame | None:
        """Read the fast-changing attributes (PTEC, apparent power)."""
        return await self._poll(
            [
                (teleinfo.METERING_CLUSTER_ID, METERING_FAST_ATTRS, True),
                (teleinfo.ELECTRICAL_MEASUREMENT_CLUSTER_ID, ELECTRICAL_ATTRS, False),
            ]
        )

    async def poll_slow(self) -> teleinfo.NormalizedFrame | None:
        """Read the slow-changing attributes (0xFF66 set + energy indexes)."""
        return await self._poll(
            [
                (teleinfo.MANUFACTURER_CLUSTER_ID, MANUFACTURER_ATTRS, False),
                (teleinfo.METERING_CLUSTER_ID, METERING_SLOW_ATTRS, False),
            ]
        )

    async def poll_once(self) -> teleinfo.NormalizedFrame | None:
        """Read everything once (full refresh); None when nothing readable."""
        return await self._poll(
            [
                (teleinfo.MANUFACTURER_CLUSTER_ID, MANUFACTURER_ATTRS, False),
                (teleinfo.METERING_CLUSTER_ID, METERING_SLOW_ATTRS, False),
                (teleinfo.METERING_CLUSTER_ID, METERING_FAST_ATTRS, True),
                (teleinfo.ELECTRICAL_MEASUREMENT_CLUSTER_ID, ELECTRICAL_ATTRS, False),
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
