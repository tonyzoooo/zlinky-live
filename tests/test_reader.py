"""Tests for the polling reader (pure venv, no HA needed)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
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

    async def read_attributes(
        self, attributes: list[int], allow_cache: bool = False
    ) -> tuple[dict[int, Any], dict[int, Any]]:
        if self.error is not None:
            raise self.error
        success = {
            attr: self._values[attr] for attr in attributes if attr in self._values
        }
        failure = {
            attr: "UNSUPPORTED" for attr in attributes if attr not in self._values
        }
        return success, failure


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


def test_poll_once_tolerates_manufacturer_read_failure():
    """v2 firmware read errors must not kill the poll; next poll recovers."""
    clusters = _history_clusters(ff66_error=RuntimeError("v2 read error"))
    zlinky_reader = reader.ZLinkyReader(clusters)
    frame = asyncio.run(zlinky_reader.poll_once())
    assert frame is not None
    assert frame.mode is teleinfo.TicMode.UNKNOWN  # no 0xFF66 data → mode unknown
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

        await reader.ZLinkyReader(clusters, interval=0.01).run(on_frame, stop)

    asyncio.run(scenario())
    assert len(frames) == 2
    assert all(f.mode is teleinfo.TicMode.HISTORIQUE for f in frames)
