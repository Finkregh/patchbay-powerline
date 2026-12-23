# patchbay-powerline

**Note:** This project was created with the help of an LLM.

Out-of-tree patchbay collector for a host powerline probe.

The probe serves a JSON snapshot at `GET /adapters` (default
`http://127.0.0.1:8129`). The collector is discovered through the
`patchbay.collectors` entry-point group:

- Entry point: `patchbay.collectors` → `powerline = patchbay_powerline:collector`
- Collector declares `kind = "cable"`, `title = "Powerline"`, `contract_version = 3`.
- Settings on **Settings > Sources**: the probe address (`url`, default
  `http://127.0.0.1:8129`) and `auto_place`. For standalone/legacy use the
  `POWERLINE_URL` and `POWERLINE_AUTO_PLACE` environment variables still work
  when the plugin is used without declared settings.
- Devices: one `switch`-role device per adapter named `plc-<lowercase-mac>`,
  with one synthetic `plc` interface and the configured Ethernet ports
  (`eth` by default, or `eth0`, `eth1`, … from the probe's `eth_ports`).
  The `plc` port's `speed_bps` is the slower of `tx_rate` and `rx_rate` when
  both are reported, so slow-link checks use the slower direction.
- Links: measured pairs as `source="powerline"` links between `plc` interfaces.
  When `auto_place` is enabled, the far-side adapter's single Ethernet port is
  also linked to the switch port where the probe interface's MAC was learned.
  A Settings cable wins on its own.
- Pass-throughs: `db.save_passthroughs` gets one row per measured pair where
  both adapters have exactly one peer and one Ethernet port; `[]` when none.
  Adapters with several Ethernet ports are not placed yet.
- Prunes/refreshes only its own rows, guarded on a non-empty adapter listing.

The probe reads optional JSON config (`--config` or `POWERLINE_CONFIG`,
default `/etc/powerline-probe.json`) mapping adapter MACs to Ethernet ports:

```json
{"eth_ports": {"BC:F2:AF:D3:78:0F": ["eth0", "eth1", "eth2"]}}
```

Install into the same environment as patchbay, for example:

```bash
pip install .
```

Build a test image from the published patchbay 0.50.0 release image (override
`PATCHBAY_VERSION`/`PATCHBAY_IMAGE` to use another release):

```bash
podman build -t patchbay-powerline-test .
```
