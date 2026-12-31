# ZLinky Live

ZLinky Live is a Home Assistant custom integration for Linky electricity meters, read through the [LiXee ZLinky_TIC](https://github.com/fairecasoimeme/Zlinky_TIC) Zigbee teleinfo gateway.

- Reads the meter through **ZHA** (LiXee manufacturer cluster `0xFF66`) - no Zigbee2MQTT needed.
- **Developed and validated on the ZLinky_TIC v2** hardware (history mode, Tempo contract). v1 units report the same model string and are matched by prefix, but only v2 has been confirmed on real hardware.
- **Any tariff contract**: Base, Heures Creuses / Heures Pleines, Tempo - consumption is normalized the same way for all of them, in both TIC modes (history-mode indexes are disambiguated by the OPTARIF label: BASE, HCHC/HCHP, EJPHN/EJPHPM, BBRx).
- **Both TIC modes supported** (`historique` and `standard`), normalized into the same entities.
- **EDF Tempo** (when subscribed): colors from the meter itself (today/tomorrow, works offline), plus tomorrow's color fallback, full season calendar history and day counters via the RTE Tempo API (optional).
- Energy-dashboard-ready sensors and a bundled Lovelace card (v0.8.0).

## Status

**Phase 1 validated on hardware (ZLinky_TIC v2, history mode, Tempo). Phases 2 and 3 shipped in v0.3.x and v0.4.0; current release is v0.8.7.**
Config flow (v1/v2 device picker), ZHA access layer, hybrid polling and the
sensors are implemented, tested and confirmed working against the real
meter: 149 pure-venv tests + 33 HA-venv tests (`make test` / `make test-ha`).

**Two devices, one meter:** the integration's entities live on a device
named **ZLinky meter** (manufacturer LiXee, model ZLinky_TIC). Home Assistant
namespaces device identifiers per integration, so they cannot attach to the
ZHA device itself; the device page shows the ZHA device under "Linked
devices" instead. Rename either device in the UI if you like, your choice
is kept across restarts.

Sensors: today/tomorrow color, current period, TIC mode, Tempo coherence
(diagnostic), per-tier energy indexes, total consumption (the v2 firmware
leaves the standard summation at 0, so the total sums the tiers), live
apparent power, season day counters, tempo calendar, and optional price
sensors (energy price, subscription price). Diagnostic sensors cover power
exceedance (ADPS) and the raw Linky status word (MOTDETAT). Polling is
hybrid: fast-changing attributes (PTEC, apparent
power) every 30 s, slow-changing ones (Tempo colors, tariff option, mode,
indexes) every 10 min, plus instant updates from zigpy attribute-report
events when the firmware self-reports.

**Lovelace card (v0.8.0):** the integration ships a custom card and
registers it as a dashboard resource automatically on setup (storage-mode
dashboards; in YAML mode add `/zlinky_live_card/zlinky-live-card.js`
yourself as a module resource). Add it to a dashboard with:

```yaml
type: custom:zlinky-live-card
entity: sensor.zlinky_today_color  # any ZLinky Live entity, used as anchor
name: My Linky                     # optional
max_power: 9000                    # optional gauge max in VA
```

The card shows today/tomorrow Tempo colors, the current period, live
consumption with a gauge bar, total grid energy, current price and the
per-tier indexes. Entity discovery uses stable unique_ids, so renamed
entities keep working; individual entities can be overridden with an
`entities` map (roles: `today_color`, `tomorrow_color`, `current_period`,
`apparent_power`, `total`, `energy_price`, `subscription_price`,
`index_<label>`).

**RTE Tempo API (optional, v0.3.0):** enable it in the integration options
with your free client ID/secret from data.rte-france.com. It fills tomorrow's
color when the firmware does not expose it (v2 firmware gap), cross-checks
today's color against the meter, and feeds the Tempo calendar with the full
season history plus the season day counters (RTE publishes at most tomorrow's
color, there is no longer-range forecast). Without it, the calendar only shows
the days the meter itself knows (today, plus tomorrow on firmware that
exposes DEMAIN); mismatches are flagged on the coherence
sensor and in the logs instead of being silently resolved. Meter data always
wins when present. See [examples/lovelace-dashboard.yaml](examples/lovelace-dashboard.yaml)
for a ready-to-paste dashboard (live consumption vs grid energy indexes).

**Energy prices (optional, v0.4.0):** enable "Price data" in the integration
options and set your subscribed power (kVA). Prices come from the French
regulator's open data (CRE CSVs for the Base, HP/HC and Tempo regulated
tariffs), no account needed. Two sensors then appear: `Energy price`
(EUR/kWh, follows your meter's current color and period) and
`Subscription price` (EUR/year, the fixed part). Both refresh daily.

**Cost tracking:** the Linky only sees grid energy, so pair the `Total
consumption` sensor with a `utility_meter` (daily kWh) and multiply by the
`Energy price` sensor in a template sensor to estimate what each day cost;
add the `Subscription price` sensor for the fixed part. Select `Total
consumption` under Settings -> Dashboards -> Energy -> Grid consumption for
the official energy dashboard.

## Roadmap

| Phase | Content | Status |
|---|---|---|
| 0 | Repo scaffold, parsing core, tests, fixture tooling | Done |
| 1 | Core integration: config flow, ZHA access, hybrid polling, base sensors | Done - validated on real hardware (ZLinky_TIC v2, history/Tempo) |
| 2 | RTE/Enedis data: tomorrow color fallback, coherence cross-check, auth options flow, calendar entity with season history, day counters | Done (v0.3.x) |
| 3 | Energy dashboard wiring, tariff prices (CRE open data) | Done (v0.4.0) |
| 4 | `zlinky-live-card` Lovelace card | Done (v0.8.0, bundled with the integration) |
| 5 | Release: GitHub releases + HACS custom repository | Done; HACS default store submission later |

## Development

Linting and formatting use [Ruff](https://docs.astral.sh/ruff/) (Rust-based,
replaces flake8/black/isort). Common tasks are in the `Makefile`:

```bash
make install   # create .venv and install dev tools (pytest, ruff)
make check     # lint + format check + tests + compile check - same as CI
make format    # auto-fix lint issues and reformat
make test      # run pytest only
```

The parsing core (`custom_components/zlinky_live/teleinfo.py`) has no Home Assistant
imports and is unit-tested outside of HA. HA-dependent modules are integration-tested
in a dev HA venv (see below) and compile-checked (`py_compile`) in CI.

Module map (each module is reviewable on its own):

| Module | Role | HA imports |
|---|---|---|
| `teleinfo.py` | Wire parsing, mode detection, frame normalization, season helpers | none (pure) |
| `reader.py` | Hybrid polling over duck-typed zigpy clusters | none (pure) |
| `rte.py` | RTE Tempo API client (OAuth, calendars) | none (pure) |
| `prices.py` | CRE price CSV parsing, conditional caching, option mapping | none (pure) |
| `enrich.py` | Frame enrichment: RTE fallback, coherence, prices | none (pure) |
| `zha_access.py` | Raw zigpy device/cluster access through ZHA | yes |
| `sensor.py`, `calendar.py` | Entity platforms | yes |
| `config_flow.py` | Config and options flows | yes |
| `card.py` | Lovelace card serving and resource registration | yes |
| `__init__.py` | Setup orchestration: coordinator, timers, clients | yes |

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
zigpy 2.3 - the ZHA access layer targets the APIs of the HA version running
in production (see scratch notes / code comments).

## Capturing real meter data

See [scripts/capture_fixtures.md](scripts/capture_fixtures.md). Real captures replace
the synthetic example fixtures in `tests/fixtures/`.

## Installation

- HACS: add `https://github.com/tonyzoooo/zlinky-live` as a custom repository (integration), or
- Manual: copy `custom_components/zlinky_live` into your HA `config/custom_components/` and restart.

## Security

- **No runtime dependencies**: the manifest declares none; the integration only uses Home Assistant, ZHA/zigpy and the Python standard library. A CI job fails if this ever changes.
- **Credentials**: RTE client ID and secret are stored in Home Assistant's config entry storage (`.storage/core.config_entries`, plaintext JSON), which is standard HA practice for integration tokens. The options dialog masks the secret field. Treat the HA host as trusted; anyone with read access to its configuration can read the stored secret.
- **Network**: all external fetches (RTE API, CRE open data) go over HTTPS. The integration makes no inbound connections.
- **Logs**: DEBUG logs can contain meter data (indexes, IEEE address). ZHA/zigpy debug logs can contain the Zigbee network key - never share or commit raw logs; `scripts/parse_zha_log.py` documents how to scrub captures.
- **Scans**: a weekly GitHub Actions workflow runs bandit (static analysis), pip-audit (dependency audit) and gitleaks (secret scanning) on the repository.
- **Reporting**: open a GitHub issue for anything suspicious.

## License

MIT - see [LICENSE](LICENSE).
