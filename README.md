# ZLinky Live

Home Assistant custom integration for the [LiXee ZLinky_TIC](https://github.com/fairecasoimeme/Zlinky_TIC) (Zigbee Linky teleinfo gateway).

- Reads the meter through **ZHA** (LiXee manufacturer cluster `0xFF66`) — no Zigbee2MQTT needed.
- **Any tariff contract**: Base, Heures Creuses / Heures Pleines, Tempo — consumption is normalized the same way for all of them.
- **Both TIC modes supported** (`historique` and `standard`), normalized into the same entities.
- **EDF Tempo** (when subscribed): colors from the meter itself (today/tomorrow, works offline), plus D+2..D+15 forecast via the RTE Tempo API (optional).
- Energy-dashboard-ready sensors and a Lovelace card (planned).

## Status

**Phase 1 validated on hardware (ZLinky_TIC v2, history mode, Tempo) — v0.1.1.
Phase 2b (hybrid polling) shipped in v0.2.0.**
Config flow (v1/v2 device picker), ZHA access layer and the first sensors
(today/tomorrow color, current period, TIC mode — the data ZHA does not map
on the ZLinky) are implemented, tested and confirmed working against the real
meter: 71 pure-venv tests + 15 HA-venv tests (`make test` / `make test-ha`).

Polling is hybrid: fast-changing attributes (PTEC, apparent power) every 30 s,
slow-changing ones (Tempo colors, tariff option, mode, indexes) every 10 min,
plus instant updates from zigpy attribute-report events when the firmware
self-reports. Sensors carry state-dependent icons (red day → fire, HC → night,
etc.). See [examples/lovelace-dashboard.yaml](examples/lovelace-dashboard.yaml)
for a ready-to-paste dashboard (live consumption vs grid energy indexes).

## Roadmap

| Phase | Content | Status |
|---|---|---|
| 0 | Repo scaffold, parsing core, tests, fixture tooling | Done |
| 1 | Core integration: config flow, ZHA access, hybrid polling, base sensors | Done — validated on real hardware (ZLinky_TIC v2, history/Tempo) |
| 2 | RTE/Enedis data: tomorrow color fallback (firmware gap), forecast D+2..D+15, coherence cross-check, auth options flow, calendar entity, day counters | **Next** |
| 3 | Energy dashboard wiring, tariff prices | Planned |
| 4 | `zlinky-live-card` Lovelace card | Deferred (standard dashboard chosen for now) |
| 5 | Release: GitHub releases + HACS custom repository | Done; HACS default store submission later |

## Development

Linting and formatting use [Ruff](https://docs.astral.sh/ruff/) (Rust-based,
replaces flake8/black/isort). Common tasks are in the `Makefile`:

```bash
make install   # create .venv and install dev tools (pytest, ruff)
make check     # lint + format check + tests + compile check — same as CI
make format    # auto-fix lint issues and reformat
make test      # run pytest only
```

The parsing core (`custom_components/zlinky_live/teleinfo.py`) has no Home Assistant
imports and is unit-tested outside of HA. HA-dependent modules are compile-checked
(`py_compile`) here and will be integration-tested in phase 1 inside a dev HA venv.

## HA dev environment (phase 1+)

Tests that need a real Home Assistant run in a separate Python 3.14 venv
(matches the production container) with `pytest-homeassistant-custom-component`:

```bash
python3 -m venv .venv-ha && .venv-ha/bin/pip install homeassistant  # provides uv
.venv-ha/bin/uv python install 3.14
.venv-ha/bin/uv venv --python 3.14 .venv-ha314
.venv-ha/bin/uv pip install --python .venv-ha314/bin/python -r requirements-dev-ha.txt
make test-ha   # HA-dependent tests (config flow, ZHA access layer)
```

Pure parsing tests keep running in `.venv` via `make test` / `make check`.
Note: HA 2026.10+ re-architected ZHA around a new `zha` package wrapping
zigpy 2.3 — the ZHA access layer targets the APIs of the HA version running
in production (see scratch notes / code comments).

## Capturing real meter data

See [scripts/capture_fixtures.md](scripts/capture_fixtures.md). Real captures replace
the synthetic example fixtures in `tests/fixtures/`.

## Installation (once released)

- HACS: add `https://github.com/tonyzoooo/zlinky-live` as a custom repository (integration), or
- Manual: copy `custom_components/zlinky_live` into your HA `config/custom_components/` and restart.

## License

MIT — see [LICENSE](LICENSE).
