# ZLinky Tempo

Home Assistant custom integration for the [LiXee ZLinky_TIC](https://github.com/fairecasoimeme/Zlinky_TIC) (Zigbee Linky teleinfo gateway), with first-class support for the EDF **Tempo** tariff.

- Reads the meter through **ZHA** (LiXee manufacturer cluster `0xFF66`) — no Zigbee2MQTT needed.
- **Both TIC modes supported** (`historique` and `standard`), normalized into the same entities.
- **Tempo colors from the meter itself** (today/tomorrow, works offline), plus D+2..D+15 forecast via the RTE Tempo API (optional).
- Energy-dashboard-ready sensors and a Lovelace card (planned).

## Status

**Phase 0 — scaffold.** Repo structure, integration skeleton, pure teleinfo parsing core with a pytest suite, and fixture-capture tooling. Not yet installable in Home Assistant.

## Roadmap

| Phase | Content |
|---|---|
| 0 | Repo scaffold, parsing core, tests, fixture tooling (current) |
| 1 | Core integration: config flow, ZHA cluster listener, mode detection, base sensors |
| 2 | Tempo brain: color decoding, RTE API forecast, calendar entity |
| 3 | Energy dashboard wiring, tariff prices, day counters |
| 4 | `zlinky-tempo-card` Lovelace card |
| 5 | Release: GitHub releases + HACS custom repository |

## Development

```bash
python3 -m venv .venv
.venv/bin/pip install pytest
.venv/bin/python -m pytest -v
```

The parsing core (`custom_components/zlinky_tempo/teleinfo.py`) has no Home Assistant
imports and is unit-tested outside of HA. HA-dependent modules are compile-checked
(`py_compile`) here and will be integration-tested in phase 1 inside a dev HA venv.

## Capturing real meter data

See [scripts/capture_fixtures.md](scripts/capture_fixtures.md). Real captures replace
the synthetic example fixtures in `tests/fixtures/`.

## Installation (once released)

- HACS: add `https://github.com/tonyzoooo/zlinky-live` as a custom repository (integration), or
- Manual: copy `custom_components/zlinky_tempo` into your HA `config/custom_components/` and restart.

## License

MIT — see [LICENSE](LICENSE).
