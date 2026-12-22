# patchbay-powerline

**Note:** This project was created with the help of an LLM.

Out-of-tree patchbay collector for a host powerline probe.

The probe serves a JSON snapshot at `GET /adapters` (default
`http://127.0.0.1:8129`; override with `POWERLINE_URL`). The collector is
discovered through the `patchbay.collectors` entry-point group:

- Entry point: `patchbay.collectors` → `powerline = patchbay_powerline:collector`
- Devices: one `switch`-role device per adapter named `plc-<lowercase-mac>`,
  with one synthetic `plc` interface and one `eth` interface.
- Links: measured pairs as `source="powerline"` links between `plc` interfaces.
- Placements: when `POWERLINE_AUTO_PLACE` is not disabled, the collector may
  attach the far-side adapter's `eth` interface to the switch port where the
  probe interface's MAC was learned. A `declared` placement always wins.
- Prunes/refreshes only its own `source="powerline"` rows, guarded on a
  non-empty adapter listing.

Install into the same environment as patchbay, for example:

```bash
pip install .
```

Build a test image from the published patchbay image:

```bash
podman build -t patchbay-powerline-test .
```
