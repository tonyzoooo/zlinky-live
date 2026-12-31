"""Tests for the polling reader (pure venv, no HA needed)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from custom_components.zlinky_live import reader, teleinfo

FIXTURES = Path(__file__).resolve().parent / "fixtures"


class FakeCluster:
    """Duck-typed zigpy cluster returning canned attribute values.

    Mimics zigpy >= 2.0: read_attributes returns a (success, failure) tuple.
    """

    def __init__(self, values: dict[int, Any], error: Exception | None = None) -> None:
        self._values = values
        self.error = error
        self.requests: list[list[int]] = []
        self.raw_requests: list[list[int]] = []

    async def read_attributes(
        self, attributes: list[int], allow_cache: bool = False
    ) -> tuple[dict[int, Any], dict[int, Any]]:
        if self.error is not None:
            raise self.error
        self.requests.append(list(attributes))
        success = {
            attr: self._values[attr] for attr in attributes if attr in self._values
        }
        failure = {
            attr: "UNSUPPORTED" for attr in attributes if attr not in self._values
        }
        return success, failure

    async def read_attributes_raw(
        self, attributes: list[int], manufacturer: int | None = None, **kwargs: Any
    ) -> tuple[list[Any], None]:
        """Mimic zigpy's raw read: records carry wire-typed values."""
        if self.error is not None:
            raise self.error
        self.raw_requests.append(list(attributes))
        records = [
            SimpleNamespace(
                attrid=attr, status=0, value=SimpleNamespace(value=self._values[attr])
            )
            for attr in attributes
            if attr in self._values
        ]
        return (records, None)


class LegacyFakeCluster(FakeCluster):
    """Pre-2.0 zigpy shape: read_attributes returns a plain dict."""

    async def read_attributes(
        self, attributes: list[int], allow_cache: bool = False
    ) -> dict[int, Any]:
        if self.error is not None:
            raise self.error
        return {attr: self._values[attr] for attr in attributes if attr in self._values}


def _load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def _history_clusters(
    ff66_error: Exception | None = None, cluster_cls: type = FakeCluster
) -> dict[int, FakeCluster]:
    fixture = _load_fixture("historique_tempo_example.json")
    ff66 = {int(k, 16): v for k, v in fixture["attributes"].items()}
    metering = {
        0x0020: "HCJB",  # PTEC: off-peak, blue
        0x0100: 1000001,  # BBRHCJB
        0x0102: 2000002,  # BBRHPJB
        0x0104: 300003,  # BBRHCJW
        0x0106: 400004,  # BBRHPJW
        0x0108: 500005,  # BBRHCJR
        0x010A: 600006,  # BBRHPJR
    }
    return {
        teleinfo.MANUFACTURER_CLUSTER_ID: cluster_cls(ff66, ff66_error),
        teleinfo.METERING_CLUSTER_ID: cluster_cls(metering),
        teleinfo.ELECTRICAL_MEASUREMENT_CLUSTER_ID: cluster_cls({0x050F: 190}),
    }


def test_poll_once_history_frame():
    frame = asyncio.run(reader.ZLinkyReader(_history_clusters()).poll_once())
    assert frame is not None
    assert frame.mode is teleinfo.TicMode.HISTORIQUE
    assert frame.today_color is teleinfo.TempoColor.BLUE  # PTEC HCJB
    assert frame.current_period is teleinfo.Period.HC
    assert frame.tomorrow_color is teleinfo.TempoColor.RED  # DEMAIN ROUG
    assert frame.tariff_label == "BBR"
    assert frame.indexes_wh["BBRHCJB"] == 1000001
    assert frame.indexes_wh["BBRHPJR"] == 600006
    assert frame.apparent_power_va == 190


def test_poll_once_accepts_legacy_dict_return():
    """Pre-2.0 zigpy returned a plain dict; that shape must keep working."""
    clusters = _history_clusters(cluster_cls=LegacyFakeCluster)
    frame = asyncio.run(reader.ZLinkyReader(clusters).poll_once())
    assert frame is not None
    assert frame.mode is teleinfo.TicMode.HISTORIQUE
    assert frame.tomorrow_color is teleinfo.TempoColor.RED
    assert frame.apparent_power_va == 190


def test_poll_fast_reads_only_fast_attrs():
    clusters = _history_clusters()
    frame = asyncio.run(reader.ZLinkyReader(clusters).poll_fast())
    assert frame is not None
    # PTEC + apparent power only; the PTEC signal decides the mode even
    # without manufacturer data.
    assert frame.mode is teleinfo.TicMode.HISTORIQUE
    assert frame.today_color is teleinfo.TempoColor.BLUE
    assert frame.current_period is teleinfo.Period.HC
    assert frame.apparent_power_va == 190
    assert clusters[teleinfo.MANUFACTURER_CLUSTER_ID].requests == []
    metering = clusters[teleinfo.METERING_CLUSTER_ID]
    assert metering.requests == []  # PTEC goes through the raw read path
    assert metering.raw_requests == [[teleinfo.ATTR_METERING_PTEC]]
    assert clusters[teleinfo.ELECTRICAL_MEASUREMENT_CLUSTER_ID].requests == [
        [teleinfo.ATTR_APPARENT_POWER]
    ]


def test_poll_fast_falls_back_to_typed_read_without_raw_api():
    """Clusters without read_attributes_raw use the typed read path."""

    class TypedOnlyCluster:
        def __init__(self, values: dict[int, Any]) -> None:
            self._values = values

        async def read_attributes(
            self, attributes: list[int], allow_cache: bool = False
        ) -> tuple[dict[int, Any], dict[int, Any]]:
            return {
                attr: self._values[attr] for attr in attributes if attr in self._values
            }, {}

    clusters = _history_clusters()
    clusters[teleinfo.METERING_CLUSTER_ID] = TypedOnlyCluster({0x0020: "HCJB"})
    frame = asyncio.run(reader.ZLinkyReader(clusters).poll_fast())
    assert frame is not None
    assert frame.today_color is teleinfo.TempoColor.BLUE
    assert frame.current_period is teleinfo.Period.HC


def test_poll_slow_reads_slow_attrs():
    clusters = _history_clusters()
    frame = asyncio.run(reader.ZLinkyReader(clusters).poll_slow())
    assert frame is not None
    assert frame.mode is teleinfo.TicMode.HISTORIQUE
    assert frame.tomorrow_color is teleinfo.TempoColor.RED
    assert frame.indexes_wh["BBRHCJB"] == 1000001
    # no PTEC/apparent power in a slow poll
    assert frame.today_color is None
    assert frame.apparent_power_va is None
    metering_requests = clusters[teleinfo.METERING_CLUSTER_ID].requests
    assert metering_requests == [reader.METERING_SLOW_ATTRS]
    assert teleinfo.ATTR_METERING_PTEC not in metering_requests[0]


def test_fast_and_slow_polls_merge_into_one_frame():
    clusters = _history_clusters()
    zlinky_reader = reader.ZLinkyReader(clusters)
    asyncio.run(zlinky_reader.poll_fast())
    frame = asyncio.run(zlinky_reader.poll_slow())
    assert frame is not None
    assert frame.mode is teleinfo.TicMode.HISTORIQUE
    assert frame.today_color is teleinfo.TempoColor.BLUE
    assert frame.tomorrow_color is teleinfo.TempoColor.RED
    assert frame.current_period is teleinfo.Period.HC
    assert frame.apparent_power_va == 190
    assert frame.indexes_wh["BBRHPJR"] == 600006


def test_handle_attribute_update_merges_into_frame():
    clusters = _history_clusters()
    zlinky_reader = reader.ZLinkyReader(clusters)
    asyncio.run(zlinky_reader.poll_once())
    frame = zlinky_reader.handle_attribute_update(
        teleinfo.ELECTRICAL_MEASUREMENT_CLUSTER_ID,
        teleinfo.ATTR_APPARENT_POWER,
        420,
    )
    assert frame is not None
    assert frame.apparent_power_va == 420
    # other values untouched
    assert frame.mode is teleinfo.TicMode.HISTORIQUE
    assert frame.today_color is teleinfo.TempoColor.BLUE


def test_handle_attribute_update_ignores_untracked():
    clusters = _history_clusters()
    zlinky_reader = reader.ZLinkyReader(clusters)
    asyncio.run(zlinky_reader.poll_once())
    assert zlinky_reader.handle_attribute_update(0x0B04, 0x9999, 1) is None
    assert zlinky_reader.handle_attribute_update(0x1234, 0x0001, 1) is None
    assert (
        zlinky_reader.handle_attribute_update(
            0x0B04, teleinfo.ATTR_APPARENT_POWER, None
        )
        is None
    )


def test_handle_attribute_update_before_any_poll():
    """A self-report can be the first data source (e.g. power reports)."""
    zlinky_reader = reader.ZLinkyReader(_history_clusters())
    frame = zlinky_reader.handle_attribute_update(
        teleinfo.ELECTRICAL_MEASUREMENT_CLUSTER_ID,
        teleinfo.ATTR_APPARENT_POWER,
        190,
    )
    assert frame is not None
    assert frame.apparent_power_va == 190
    assert frame.mode is teleinfo.TicMode.UNKNOWN


def test_poll_once_tolerates_manufacturer_read_failure():
    """v2 firmware read errors must not kill the poll; next poll recovers."""
    clusters = _history_clusters(ff66_error=RuntimeError("v2 read error"))
    zlinky_reader = reader.ZLinkyReader(clusters)
    frame = asyncio.run(zlinky_reader.poll_once())
    assert frame is not None
    # no 0xFF66 data, but the PTEC signal still decides history mode
    assert frame.mode is teleinfo.TicMode.HISTORIQUE
    assert frame.today_color is teleinfo.TempoColor.BLUE
    assert frame.apparent_power_va == 190  # electrical cluster still read
    clusters[teleinfo.MANUFACTURER_CLUSTER_ID].error = None
    frame = asyncio.run(zlinky_reader.poll_once())
    assert frame.mode is teleinfo.TicMode.HISTORIQUE
    assert frame.indexes_wh["BBRHCJB"] == 1000001


def test_poll_once_returns_none_when_nothing_readable():
    error = RuntimeError("boom")
    clusters = {
        teleinfo.MANUFACTURER_CLUSTER_ID: FakeCluster({}, error),
        teleinfo.METERING_CLUSTER_ID: FakeCluster({}, error),
        teleinfo.ELECTRICAL_MEASUREMENT_CLUSTER_ID: FakeCluster({}, error),
    }
    assert asyncio.run(reader.ZLinkyReader(clusters).poll_once()) is None


def test_poll_once_missing_clusters():
    assert asyncio.run(reader.ZLinkyReader({}).poll_once()) is None


def test_run_loop_polls_until_stopped():
    clusters = _history_clusters()
    stop = asyncio.Event()
    frames = []

    async def scenario() -> None:
        async def on_frame(frame: teleinfo.NormalizedFrame) -> None:
            frames.append(frame)
            if len(frames) >= 2:
                stop.set()

        await reader.ZLinkyReader(clusters, fast_interval=0.01).run(on_frame, stop)

    asyncio.run(scenario())
    assert len(frames) == 2
    assert all(f.mode is teleinfo.TicMode.HISTORIQUE for f in frames)
