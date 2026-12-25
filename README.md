# patchbay-powerline

**Note:** This project was created with the help of an LLM.

Out-of-tree patchbay collector for a host powerline probe.

The probe serves a JSON snapshot at `GET /adapters` (default
`http://127.0.0.1:8129`). The collector is discovered through the
`patchbay.collectors` entry-point group:

- Entry point: `patchbay.collectors` → `powerline = patchbay_powerline:collector`
- Collector declares `kind = "cable"`, `title = "Powerline"`, `contract_version = 3`.
- Settings on **Settings > Sources**: the probe address (`url`, default
  `http://127.0.0.1:8129`) and `auto_place`.
- Devices: one `switch`-role device per adapter named `plc--<lowercase-mac-with-hyphens>`, e.g. `plc--bc-f2-af-dd-62-43`,
  with one synthetic `plc` interface and the hardware/configured Ethernet ports
  (`eth` for one port, `eth0`, `eth1`, … for several). The probe's
  `eth_ports`/`eth_links` drive each port's up/down state and retire stale
  Ethernet interfaces; configured names are honored when their count matches
  hardware.
- Identity: the probe’s `identity` block supplies product model (`model`),
  firmware (`os`), hardware family/type and build metadata; `network` carries
  NID/SNID/TEI/role/CCo/access/neighbor-network membership details; and
  `switching` carries `CM_BRG_INFO` bridge TEI plus the bridged MAC list in
  the raw probe payload only. It is diagnostic, not placed as `fdb`: the
  list is bridge-wide, not per-port, and writing it as a switch port's MAC
  table makes normalize invent unmanaged switches behind the adapter. Rows
  written by older versions are retired on the next poll.
  The `plc` port's `speed_bps` is the slower of `tx_rate` and `rx_rate` when
  both are reported, so slow-link checks use the slower direction.
- Links: measured pairs as `source="powerline"` links between `plc` interfaces.
  When `auto_place` is enabled, the far-side adapter's single Ethernet port is
  also linked to the switch port where the probe/adapter MAC was learned.
  Candidate ports are scored to prefer an up, access-side physical port over
  uplinks/trunks; equal best candidates are ambiguous and place nothing. A
  Settings cable wins on its own and suppresses this link.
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
