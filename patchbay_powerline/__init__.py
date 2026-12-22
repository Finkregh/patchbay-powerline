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

from patchbay import db, limits
from patchbay.collectors import register

NAME = "powerline"
DEFAULT_URL = "http://127.0.0.1:8129"
IFACE = "plc"
ETH_IFACE = "eth"


def _url() -> str:
    return (os.environ.get("POWERLINE_URL") or DEFAULT_URL).rstrip("/")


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


def _declared_placement(conn: sqlite3.Connection,
                        names: dict[str, str]) -> bool:
    adapter_names = sorted(set(names.values()))
    if not adapter_names:
        return False
    marks = ",".join("?" * len(adapter_names))
    return conn.execute(
        f"SELECT 1 FROM links WHERE source = 'declared' AND "
        f"((a_device IN ({marks}) AND lower(a_interface) = ?) OR "
        f" (b_device IN ({marks}) AND lower(b_interface) = ?)) LIMIT 1",
        (*adapter_names, ETH_IFACE, *adapter_names, ETH_IFACE)).fetchone() is not None


def _auto_placement(conn: sqlite3.Connection, payload: dict,
                    names: dict[str, str]) -> dict[str, str] | None:
    """Derive where the far-side adapter is plugged in, without operator input.

    BDA in the probe's QCA station records names the adapter behind which the
    probing host sits; the FDB row for the probe interface's MAC names the
    upstream port. The collector then attaches the *other* (far-side) adapter
    to that port; normalize puts the entities learned on that port behind the
    local adapter. An operator-declared placement link always wins.
    """
    if (os.environ.get("POWERLINE_AUTO_PLACE", "1").strip().lower()
            in ("0", "false", "off", "no")):
        return None
    if _declared_placement(conn, names):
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

    def configured(self, settings: Any) -> bool:
        return bool(_url())

    def collect(self, settings: Any, conn: sqlite3.Connection) -> str:
        # Fetch first: the caller's transaction takes SQLite's write lock at
        # the first write.
        with limits.poll_client(settings, NAME, timeout=20) as client:
            r = client.get(f"{_url()}/adapters")
            r.raise_for_status()
            payload = r.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("adapters"), list):
            raise RuntimeError("powerline probe returned no adapters list")
        adapters = [a for a in payload["adapters"] if isinstance(a, dict) and a.get("mac")]
        links = [l for l in payload.get("links") or [] if isinstance(l, dict)]

        db.save_raw(conn, source=NAME, endpoint="adapters", payload=payload)
        seen: dict[str, str] = {}
        for adapter in adapters:
            mac = _mac(adapter.get("mac"))
            if not mac:
                continue
            name = _device_name(mac)
            seen[mac] = name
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
                description=f"powerline {adapter.get('role') or 'adapter'}",
            )
            db.upsert_interface(
                conn, device_id=dev_id, name=ETH_IFACE, source=NAME,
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
                    from patchbay.normalize import forget_links
                    forget_links(conn, gone)
                except Exception:
                    pass
            placement = _auto_placement(conn, payload, seen)
            conn.execute("DELETE FROM links WHERE source = ?", (NAME,))
            for link in links:
                a = seen.get(_mac(link.get("a_mac")))
                b = seen.get(_mac(link.get("b_mac")))
                if not a or not b or a == b:
                    continue
                db.upsert_link(conn, a_device=a, a_interface=IFACE,
                               b_device=b, b_interface=IFACE, source=NAME)
            if placement:
                db.upsert_link(
                    conn,
                    a_device=seen[placement["far"]], a_interface=ETH_IFACE,
                    b_device=placement["port_device"],
                    b_interface=placement["port_interface"],
                    source=NAME,
                )
            local_mac = _local_adapter(payload, seen)
            iface_mac = _mac(payload.get("interface_mac"))
            if (iface_mac and local_mac in seen
                    and (placement or _declared_placement(conn, seen))):
                db.upsert_endpoint(
                    conn, mac=iface_mac, source=NAME,
                    device=seen[local_mac], interface=ETH_IFACE,
                )

        summary = f"{len(seen)} adapters, {len(links)} links"
        if adapters and placement:
            summary += (f", placed {seen[placement['far']]} at "
                        f"{placement['port_device']}:{placement['port_interface']}")
        return summary


collector = PowerlineCollector()
register(collector)
