#!/usr/bin/env python3
"""Parse ZHA/zigpy debug logs into a zlinky-tempo fixture file.

Usage (from your workstation, after copying home-assistant.log off the VM):
    python3 scripts/parse_zha_log.py home-assistant.log --out tests/fixtures/capture.json

The parser targets attribute-report lines for the LiXee manufacturer
cluster 0xFF66. Log formats vary between HA/zigpy versions; the regexes
below cover the common shapes and are meant to be adjusted after the
first real capture (see scripts/capture_fixtures.md).

Known limitation: a purely numeric value is read as decimal unless it
contains hex letters or a 0x prefix, so an all-digit hex value would be
misread. Verify captured values against the meter display.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

CLUSTER_ID = 0xFF66

# Common zigpy/ZHA debug line shapes for attribute reports, e.g.:
#   ... 0xFF66/0x0300 = 1
#   ... cluster 0xFF66 attr 0x0300 value 1
#   ... [0xFF66:1] Attribute report: 0x0300=1
_PATTERNS = [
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


def parse_log(text: str, cluster_id: int = CLUSTER_ID) -> dict[int, object]:
    """Extract {attribute_id: value} reports for the given cluster."""
    attributes: dict[int, object] = {}
    for line in text.splitlines():
        for pattern in _PATTERNS:
            match = pattern.search(line)
            if not match:
                continue
            cluster = int(match.group(1), 16)
            if cluster != cluster_id:
                break
            attr_id = int(match.group(2), 16)
            attributes[attr_id] = _parse_value(match.group("value"))
            break
    return attributes


def build_fixture(attributes: dict[int, object], source: str) -> dict:
    return {
        "metadata": {
            "source": source,
            "captured_at": datetime.now(timezone.utc).isoformat(),
            "device": "LiXee ZLinky_TIC",
            "cluster": hex(CLUSTER_ID),
            "tic_mode": "unknown",
            "note": "Captured from ZHA debug logs. Fill in tic_mode and firmware, "
                    "and verify values against the meter.",
        },
        "attributes": {hex(k): v for k, v in sorted(attributes.items())},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logfile", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cluster", type=lambda x: int(x, 16), default=CLUSTER_ID)
    args = parser.parse_args(argv)

    attributes = parse_log(args.logfile.read_text(errors="replace"), args.cluster)
    if not attributes:
        print(f"No attribute reports found for cluster {hex(args.cluster)}", file=sys.stderr)
        return 1
    fixture = build_fixture(attributes, source=str(args.logfile))
    args.out.write_text(json.dumps(fixture, indent=2) + "\n")
    print(f"Wrote {len(attributes)} attributes to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
