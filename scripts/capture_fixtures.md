# Capturing real ZLinky fixtures

The synthetic examples in `tests/fixtures/` must be replaced (or complemented)
with real captures from your meter, in **both** TIC modes if possible.

## 1. Enable debug logging on the HA VM

Add to `configuration.yaml` (dev VM, or prod behind a Proxmox snapshot):

```yaml
logger:
  logs:
    homeassistant.components.zha: debug
    zigpy: debug
```

Restart Home Assistant and let it run a few minutes so attribute reports
for cluster `0xFF66` appear in the log. If few attributes show up, open the
ZHA device page for the ZLinky (it triggers reads) and wait again.

## 2. Copy the log off the VM

With the Terminal & SSH add-on, the log is at `/config/home-assistant.log`.
Copy it to your workstation (scp, or the Samba add-on).

## 3. Parse it into a fixture

```bash
python3 scripts/parse_zha_log.py home-assistant.log --out tests/fixtures/capture_<mode>_<date>.json
```

The parser targets cluster `0xFF66` attribute-report lines. Log formats vary
between HA/zigpy versions: if the parser finds nothing, look at the actual
line shapes in your log and extend the regexes in `scripts/parse_zha_log.py`
(the test suite in `tests/test_parse_zha_log.py` shows the supported shapes).

## 4. Complete the metadata

Edit the generated fixture: set `metadata.tic_mode` (`historique` or
`standard`), add the ZLinky firmware version (ZHA device page), and verify
a few values against the meter display (the parser reads all-digit values
as decimal, see its docstring).

## 5. Verify

```bash
.venv/bin/python -m pytest -v
```

`tests/test_fixtures.py` automatically picks up any new fixture file and
checks that the detected mode matches its metadata.

## Alternative: dongle swap

Since the Zigbee network state lives on the ZBDongle itself, you can move the
USB passthrough from the prod VM to the dev VM for a capture session, and the
ZLinky stays paired, no re-pairing needed. Keep both VMs on the same HA
version and never run ZHA on both at once.
