"""Shared helpers for HA-venv tests."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"


class FakeCluster:
    """Duck-typed zigpy cluster returning canned attribute values.

    Mimics zigpy >= 2.0: read_attributes returns a (success, failure) tuple,
    and on_event("attribute_updated", cb) subscribes to self-reports
    (simulated with emit_attribute).
    """

    def __init__(self, values: dict[int, Any], error: Exception | None = None) -> None:
        self._values = values
        self.error = error
        self.event_listeners: list[Any] = []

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

    async def read_attributes_raw(
        self, attributes: list[int], manufacturer: int | None = None, **kwargs: Any
    ) -> tuple[list[Any], None]:
        """Mimic zigpy's raw read: records carry wire-typed values."""
        if self.error is not None:
            raise self.error
        records = [
            SimpleNamespace(
                attrid=attr, status=0, value=SimpleNamespace(value=self._values[attr])
            )
            for attr in attributes
            if attr in self._values
        ]
        return (records, None)

    def on_event(self, event_name: str, callback: Any, with_context: bool = False):
        assert event_name == "attribute_updated"
        self.event_listeners.append(callback)

        def unsubscribe() -> None:
            self.event_listeners.remove(callback)

        return unsubscribe

    def emit_attribute(self, attr_id: int, value: Any) -> None:
        """Simulate a firmware attribute report."""
        event = SimpleNamespace(attribute_id=attr_id, value=value)
        for callback in list(self.event_listeners):
            callback(event)


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def history_clusters() -> dict[int, FakeCluster]:
    """Synthetic clusters mimicking a history-mode Tempo ZLinky."""
    fixture = load_fixture("historique_tempo_example.json")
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
        0xFF66: FakeCluster(ff66),
        0x0702: FakeCluster(metering),
        0x0B04: FakeCluster({0x050F: 190}),
    }
