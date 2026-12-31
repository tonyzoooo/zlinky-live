#!/usr/bin/env python3
"""Parse ZHA/zigpy debug logs into a zlinky-live fixture file.

Usage (from your workstation, after copying the log off the VM):
    python3 scripts/parse_zha_log.py ha.log --out capture.json
    python3 scripts/parse_zha_log.py ha.log --out capture.json \
        --device 00:11:22:33:44:55:66:77

Two log formats are supported:

1. zigpy.event lines (real format seen on HA 2026.x, bellows/ezsp), e.g.:
     Emitting event attribute_report with data AttributeReportedEvent(...,
       device_ieee='00:11:22:...', cluster_id=2820, attribute_id=1295,
       attribute_name='apparent_power', ..., value=190) (11 listeners)
   Preferred source: structured, decimal cluster/attribute ids.
   Cluster 0xFF66 = 65382 decimal.

2. Legacy zigpy.zcl lines, e.g.:
     ... 0xFF66/0x0300 = 1
     ... cluster 0xFF66 attr 0x0300 value 1
     ... [0xFF66:1] Attribute report: 0x0300=1

Known limitations:
- A purely numeric value is read as decimal unless it contains hex letters
  or a 0x prefix, so an all-digit hex value would be misread. Verify
  captured values against the meter display.
- A string value containing a closing parenthesis would be truncated.

Security: debug logs can contain the Zigbee network key (zigpy.backups
lines). Never commit raw logs; scrub anything that goes into fixtures.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

CLUSTER_ID = 0xFF66

# --- Format 1: zigpy.event attribute_read / attribute_report lines ---
_EVENT_MARKER = "Emitting event attribute_"
_RE_DEVICE = re.compile(r"device_ieee='([0-9a-fA-F:]+)'")
_RE_CLUSTER = re.compile(r"cluster_id=(\d+)")
_RE_ATTR = re.compile(r"attribute_id=(\d+)")
_RE_NAME = re.compile(r"attribute_name=(?:'([^']*)'|None)")
_RE_VALUE = re.compile(r"\bvalue=(.*?)\)\s*(?:\(\d+ listeners\))?\s*$")

# --- Format 2: legacy zigpy.zcl lines ---
_LEGACY_PATTERNS = [
    re.compile(r"0x([0-9A-Fa-f]{4})/0x([0-9A-Fa-f]{4})\s*=\s*(?P<value>.+?)\s*$"),
    re.compile(
        r"cluster\s+0x([0-9A-Fa-f]{4})\s+attr(?:ibute)?\s+0x([0-9A-Fa-f]{4})"
        r"\s+(?:value\s+)?(?P<value>.+?)\s*$",
        re.IGNORECASE,
    ),
    re.compile(r"\[0x([0-9A-Fa-f]{4}):\d+\].*?0x([0-9A-Fa-f]{4})=(?P<value>.+?)\s*$"),
]


def _parse_value(raw: str):
    text = raw.strip().strip('"').strip("'")
    if not text:
        return text
    try:
        if text.lower().startswith("0x"):
            return int(text, 16)
        if re.search(r"[a-fA-F]", text):
            return int(text, 16)
        return int(text, 10)
    except ValueError:
        return text


def parse_event_line(line: str) -> dict | None:
    """Parse one zigpy.event attribute_read/attribute_report line."""
    if _EVENT_MARKER not in line:
        return None
    ieee = _RE_DEVICE.search(line)
    cluster = _RE_CLUSTER.search(line)
    attr = _RE_ATTR.search(line)
    value = _RE_VALUE.search(line)
    if not all((ieee, cluster, attr, value)):
        return None
    name = _RE_NAME.search(line)
    return {
        "device_ieee": ieee.group(1).lower(),
        "cluster_id": int(cluster.group(1)),
        "attribute_id": int(attr.group(1)),
        "attribute_name": name.group(1) if name else None,
        "value": _parse_value(value.group(1)),
    }


def parse_log(
    text: str,
    cluster_id: int = CLUSTER_ID,
    device_ieee: str | None = None,
) -> dict[int, object]:
    """Extract {attribute_id: value} reports for the given cluster/device."""
    attributes: dict[int, object] = {}
    device = device_ieee.lower() if device_ieee else None
    for line in text.splitlines():
        event = parse_event_line(line)
        if event is not None:
            if event["cluster_id"] != cluster_id:
                continue
            if device is not None and event["device_ieee"] != device:
                continue
            attributes[event["attribute_id"]] = event["value"]
            continue
        for pattern in _LEGACY_PATTERNS:
            match = pattern.search(line)
            if not match:
                continue
            if int(match.group(1), 16) != cluster_id:
                break
            attributes[int(match.group(2), 16)] = _parse_value(match.group("value"))
            break
    return attributes


def build_fixture(
    attributes: dict[int, object],
    source: str,
    device_ieee: str | None = None,
    cluster_id: int = CLUSTER_ID,
) -> dict:
    metadata = {
        "source": source,
        "captured_at": datetime.now(UTC).isoformat(),
        "device": "LiXee ZLinky_TIC",
        "cluster": hex(cluster_id),
        "tic_mode": "unknown",
        "note": "Captured from ZHA debug logs. Fill in tic_mode and firmware, "
        "and verify values against the meter.",
    }
    if device_ieee:
        metadata["device_ieee"] = device_ieee.lower()
    return {
        "metadata": metadata,
        "attributes": {hex(k): v for k, v in sorted(attributes.items())},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logfile", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cluster", type=lambda x: int(x, 16), default=CLUSTER_ID)
    parser.add_argument("--device", help="Filter by device IEEE address")
    args = parser.parse_args(argv)

    attributes = parse_log(
        args.logfile.read_text(errors="replace"), args.cluster, args.device
    )
    if not attributes:
        print(
            f"No attribute reports found for cluster {hex(args.cluster)}",
            file=sys.stderr,
        )
        return 1
    fixture = build_fixture(
        attributes,
        source=str(args.logfile),
        device_ieee=args.device,
        cluster_id=args.cluster,
    )
    args.out.write_text(json.dumps(fixture, indent=2) + "\n")
    print(f"Wrote {len(attributes)} attributes to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
