"""Out-of-tree patchbay collector for the host powerline probe.

Reads the JSON snapshot from the host probe (GET /adapters) and writes
powerline adapters as patchbay switch-role devices with one synthetic ``plc``
interface each, plus ``source="powerline"`` links between measured adapter
pairs. No patchbay core changes are required: discovery is through the
``patchbay.collectors`` entry-point group.
"""

from __future__ import annotations

import os
import sqlite3
from typing import Any

from patchbay import db, limits  # pyright: ignore[reportMissingImports]
from patchbay.collectors import register  # pyright: ignore[reportMissingImports]
from patchbay.plugin_settings import Address, Switch  # pyright: ignore[reportMissingImports]

NAME = "powerline"
DEFAULT_URL = "http://127.0.0.1:8129"
IFACE = "plc"
ETH_IFACE = "eth"


def _eth_ports(adapter: dict) -> list[str]:
    """Configured Ethernet ports of an adapter, defaulting to one `eth`."""
    raw = adapter.get("eth_ports")
    if isinstance(raw, list):
        ports: list[str] = []
        for port in raw:
            if isinstance(port, str) and port.strip() and port.strip() not in ports:
                ports.append(port.strip())
        if ports:
            return ports
    return [ETH_IFACE]


def _speed_bps(adapter: dict) -> int:
    """The adapter's powerline PHY rate in bit/s: the slower of its transmit
    and receive rates when both are known (probe reports each in Mbit/s), or
    the one direction that is present, or 0 when it is unpaired/offline so a
    stale speed is cleared."""
    rates = []
    for key in ("tx_rate", "rx_rate"):
        try:
            value = float(adapter.get(key) or 0)
        except (TypeError, ValueError):
            value = 0
        if value > 0:
            rates.append(value)
    if not rates:
        return 0
    return int((min(rates) if len(rates) > 1 else rates[0]) * 1_000_000)

def _settings_values(settings: Any) -> Any:
    getter = getattr(settings, "values_for", None)
    if not callable(getter):
        return {}
    try:
        values = getter(NAME) or {}
    except Exception:
        return {}
    return values if hasattr(values, "get") else {}

def _url(settings: Any = None) -> str:
    configured = _settings_values(settings).get("url")
    if isinstance(configured, str) and configured.strip():
        return configured.strip().rstrip("/")
    return (os.environ.get("POWERLINE_URL") or DEFAULT_URL).rstrip("/")

def _auto_place(settings: Any = None) -> bool:
    values = _settings_values(settings)
    if isinstance(values.get("auto_place"), bool):
        return bool(values["auto_place"])
    return (os.environ.get("POWERLINE_AUTO_PLACE", "1").strip().lower()
            not in ("0", "false", "off", "no"))


def _device_name(mac: str) -> str:
    return f"plc-{mac.strip().lower()}"


def _mac(value: Any) -> str:
    return str(value or "").strip().lower()


def _local_adapter(payload: dict, names: dict[str, str]) -> str:
    """Which adapter the probing host itself hangs behind, from BDA."""
    local = _mac(payload.get("local_adapter_mac"))
    if local in names:
        return local
    iface_mac = _mac(payload.get("interface_mac"))
    if not iface_mac:
        return ""
    matches = {
        _mac(st.get("peer"))
        for st in (payload.get("stations") or [])
        if isinstance(st, dict) and _mac(st.get("bda")) == iface_mac
        and _mac(st.get("peer")) in names
    }
    return next(iter(matches)) if len(matches) == 1 else ""


def _auto_placement(conn: sqlite3.Connection, payload: dict,
                    names: dict[str, str], settings: Any = None) -> dict[str, str] | None:
    """Derive where the far-side adapter is plugged in, without operator input.

    BDA in the probe's QCA station records names the adapter behind which the
    probing host sits; the FDB row for the probe interface's MAC names the
    upstream port. The collector then attaches the *other* (far-side) adapter
    to that port; normalize puts the entities learned on that port behind the
    local adapter. A Settings cable wins over this link on its own.
    """
    if not _auto_place(settings):
        return None
    iface_mac = _mac(payload.get("interface_mac"))
    if not iface_mac:
        return None
    local = _local_adapter(payload, names)
    if not local:
        return None

    peers: set[str] = set()
    for link in payload.get("links") or []:
        if not isinstance(link, dict):
            continue
        a, b = _mac(link.get("a_mac")), _mac(link.get("b_mac"))
        if a == local and b in names:
            peers.add(b)
        elif b == local and a in names:
            peers.add(a)
    if len(peers) != 1:
        if len(names) == 2:
            peers = {m for m in names if m != local}
        else:
            return None
    far = next(iter(peers))

    adapter_names = set(names.values())

    def fdb_ports(mac: str) -> set[tuple[str, str]]:
        return {
            (r["device"], r["interface"])
            for r in conn.execute(
                "SELECT DISTINCT device, interface FROM fdb WHERE lower(mac) = ?",
                (mac,))
            if r["device"] and r["interface"] and r["device"] not in adapter_names
        }

    # the adapter's own management MAC is learned on the port where the PLC
    # segment attaches; prefer it over a host MAC, whose FDB port can move
    # upstream through another bridge
    ports: set[tuple[str, str]] = set()
    for candidate in (far, local, iface_mac):
        found = fdb_ports(candidate)
        if len(found) == 1:
            ports = found
            break
    if len(ports) != 1:
        return None
    port_dev, port_iface = next(iter(ports))
    return {"local": local, "far": far,
            "port_device": port_dev, "port_interface": port_iface}


class PowerlineCollector:
    name = NAME
    kind = "cable"
    title = "Powerline"
    contract_version = 3
    settings_fields = (
        Address("url", "Probe address", default=DEFAULT_URL,
                example="http://127.0.0.1:8129",
                help="HTTP address of the host powerline probe."),
        Switch("auto_place", "Auto-place far adapter", default=True,
               help="Link the far adapter's Ethernet port to the switch port "
                    "the probe is behind."),
    )

    def configured(self, settings: Any) -> bool:
        return bool(_url(settings))

    def _read(self, settings: Any) -> dict:
        with limits.poll_client(settings, NAME, timeout=20) as client:
            r = client.get(f"{_url(settings)}/adapters")
            r.raise_for_status()
            payload = r.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("adapters"), list):
            raise RuntimeError("powerline probe returned no adapters list")
        return payload

    def test_connection(self, settings: Any) -> None:
        self._read(settings)

    def collect(self, settings: Any, conn: sqlite3.Connection) -> str:
        # Fetch first: the caller's transaction takes SQLite's write lock at
        # the first write.
        payload = self._read(settings)
        adapters = [a for a in payload["adapters"] if isinstance(a, dict) and a.get("mac")]
        links = [l for l in payload.get("links") or [] if isinstance(l, dict)]

        db.save_raw(conn, source=NAME, endpoint="adapters", payload=payload)
        seen: dict[str, str] = {}
        eth_ports: dict[str, list[str]] = {}
        for adapter in adapters:
            mac = _mac(adapter.get("mac"))
            if not mac:
                continue
            name = _device_name(mac)
            seen[mac] = name
            ports = _eth_ports(adapter)
            eth_ports[mac] = ports
            online = adapter.get("online")
            status = "up" if online is not False else "down"
            chipset = str(adapter.get("chipset") or "").strip()
            vendor = "Qualcomm" if chipset.lower() == "qualcomm" else (chipset or None)
            model = (adapter.get("model") or adapter.get("firmware") or None)
            dev_id = db.upsert_device(
                conn, name=name, source=NAME, role="switch", status=status,
                vendor=vendor, model=model,
                os=adapter.get("firmware") or None,
            )
            db.upsert_interface(
                conn, device_id=dev_id, name=IFACE, source=NAME,
                mac=mac, oper_status=status,
                speed_bps=_speed_bps(adapter),
                description=f"powerline {adapter.get('role') or 'adapter'}",
            )
            for port in ports:
                db.upsert_interface(
                    conn, device_id=dev_id, name=port, source=NAME,
                    oper_status=status, description="powerline ethernet",
                )

        # Own rows only: retire forgotten adapters and refresh our links after
        # a successful non-empty adapter listing.
        placement: dict[str, str] | None = None
        if adapters:
            names = set(seen.values())
            marks = ",".join("?" * len(names))
            gone = [r[0] for r in conn.execute(
                f"SELECT name FROM devices WHERE source = ? AND name NOT IN ({marks})",
                (NAME, *sorted(names)))]
            for old in gone:
                conn.execute(
                    "DELETE FROM interfaces WHERE device_id IN "
                    "(SELECT id FROM devices WHERE name = ?)", (old,))
                conn.execute("DELETE FROM devices WHERE name = ?", (old,))
            if gone:
                try:
                    from patchbay.normalize import forget_links  # pyright: ignore[reportMissingImports]
                    forget_links(conn, gone)
                except Exception:
                    pass
            placement = _auto_placement(conn, payload, seen, settings)
            conn.execute("DELETE FROM links WHERE source = ?", (NAME,))
            peers: dict[str, set[str]] = {}
            for link in links:
                a_mac, b_mac = _mac(link.get("a_mac")), _mac(link.get("b_mac"))
                a = seen.get(a_mac)
                b = seen.get(b_mac)
                if not a or not b or a == b:
                    continue
                db.upsert_link(conn, a_device=a, a_interface=IFACE,
                               b_device=b, b_interface=IFACE, source=NAME)
                peers.setdefault(a_mac, set()).add(b_mac)
                peers.setdefault(b_mac, set()).add(a_mac)
            if placement:
                far_eth = eth_ports.get(placement["far"], [ETH_IFACE])
                if len(far_eth) == 1:
                    db.upsert_link(
                        conn,
                        a_device=seen[placement["far"]], a_interface=far_eth[0],
                        b_device=placement["port_device"],
                        b_interface=placement["port_interface"],
                        source=NAME,
                    )
                else:
                    placement = None
        else:
            peers = {}

        # Pass-throughs: one row for each measured pair where both adapters
        # have exactly one peer and one Ethernet port. More than one eth port
        # has no single end yet, so leave it unplaced (core places neither).
        passthroughs: list[tuple[str, str, str, str]] = []
        for a_mac in sorted(peers):
            for b_mac in sorted(peers[a_mac]):
                if a_mac >= b_mac:
                    continue
                if len(peers[a_mac]) != 1 or len(peers[b_mac]) != 1:
                    continue
                a_eth = eth_ports.get(a_mac, [ETH_IFACE])
                b_eth = eth_ports.get(b_mac, [ETH_IFACE])
                if len(a_eth) != 1 or len(b_eth) != 1:
                    continue
                passthroughs.append(
                    (seen[a_mac], a_eth[0], seen[b_mac], b_eth[0]))
        db.save_passthroughs(conn, source=NAME, rows=passthroughs)

        summary = f"{len(seen)} adapters, {len(links)} links"
        if adapters and placement:
            summary += (f", placed {seen[placement['far']]} at "
                        f"{placement['port_device']}:{placement['port_interface']}")
        return summary


collector = PowerlineCollector()
register(collector)
