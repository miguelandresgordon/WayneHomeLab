"""Additive, idempotent setup of the capture folder in the local Syncthing (DDR-002 + ajuste 10).

Never touches global options (another folder relies on global discovery and relays). The folder
is shared only with the phone, and the phone is pinned to its LAN address only when it does not
sync anything else (``force_pin`` overrides, after a warning).
"""

from __future__ import annotations

import ipaddress
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import httpx

FOLDER_ID = "moodboard-capture"
LABEL = "Moodboard · capturas"
DEFAULT_CONFIG = Path.home() / "Library" / "Application Support" / "Syncthing" / "config.xml"


class SetupError(Exception):
    pass


class API(Protocol):
    def get(self, path: str) -> Any: ...
    def put(self, path: str, body: dict) -> None: ...
    def patch(self, path: str, body: dict) -> None: ...


@dataclass
class Action:
    kind: str
    method: str
    path: str
    body: dict

    def describe(self) -> str:
        return f"{self.kind}: {self.method} {self.path} {self.body}"


@dataclass
class Plan:
    actions: list[Action] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def plan(api: API, folder_path: Path, phone_id: str, lan_ip: str, force_pin: bool = False) -> Plan:
    try:
        ip = ipaddress.ip_address(lan_ip)
    except ValueError:
        raise SetupError(f"{lan_ip} is not an IP address") from None
    if not ip.is_private:
        raise SetupError(f"{lan_ip} is not a private LAN address")
    me = api.get("/rest/system/status")["myID"]
    phone = api.get(f"/rest/config/devices/{phone_id}")
    if not phone:
        raise SetupError(f"device {phone_id} is not paired with this Syncthing (pair it in the GUI first)")
    folders = api.get("/rest/config/folders")
    out = Plan()
    want_devices = [{"deviceID": me}, {"deviceID": phone_id}]
    existing = next((f for f in folders if f["id"] == FOLDER_ID), None)
    if existing is None:
        body = api.get("/rest/config/defaults/folder") | {
            "id": FOLDER_ID,
            "label": LABEL,
            "path": str(folder_path),
            "type": "sendreceive",
            "devices": want_devices,
            "ignorePerms": True,
            "fsWatcherEnabled": True,
        }
        out.actions.append(Action("create-folder", "PUT", f"/rest/config/folders/{FOLDER_ID}", body))
    else:
        if Path(existing["path"]).expanduser() != folder_path:
            raise SetupError(f"{FOLDER_ID} already points to {existing['path']}: fix it by hand")
        have = {d["deviceID"] for d in existing.get("devices", [])}
        if not {me, phone_id} <= have:
            merged = existing["devices"] + [d for d in want_devices if d["deviceID"] not in have]
            out.actions.append(
                Action("share-folder", "PATCH", f"/rest/config/folders/{FOLDER_ID}", {"devices": merged})
            )
        extra = have - {me, phone_id}
        if extra:
            out.warnings.append(f"{FOLDER_ID} is also shared with {', '.join(sorted(extra))} (left as is)")

    pinned = [f"tcp://{lan_ip}:22000"]
    if phone.get("addresses") != pinned:
        others = [
            f.get("label") or f["id"]
            for f in folders
            if f["id"] != FOLDER_ID and phone_id in {d["deviceID"] for d in f.get("devices", [])}
        ]
        if others and not force_pin:
            out.warnings.append(
                f"{phone_id} also syncs {', '.join(others)}: pinning it to {pinned[0]} would stop"
                " those folders syncing away from home. Not pinned (use --force-pin to accept that)."
            )
        else:
            out.actions.append(
                Action("pin-device", "PATCH", f"/rest/config/devices/{phone_id}", {"addresses": pinned})
            )
    return out


def apply(api: API, p: Plan) -> None:
    for a in p.actions:
        (api.put if a.method == "PUT" else api.patch)(a.path, a.body)


def local_gui(config_xml: Path = DEFAULT_CONFIG) -> tuple[str, str]:
    gui = ET.parse(config_xml).getroot().find("gui")
    if gui is None or gui.findtext("apikey") is None:
        raise SetupError(f"no GUI/API key in {config_xml}")
    scheme = "https" if gui.get("tls") == "true" else "http"
    return f"{scheme}://{gui.findtext('address')}", gui.findtext("apikey") or ""


class HttpAPI:
    """Talks only to the local GUI address from config.xml (loopback); the key is never printed."""

    def __init__(self, base: str, key: str) -> None:
        self._c = httpx.Client(base_url=base, headers={"X-API-Key": key}, timeout=10, verify=False)

    def get(self, path: str) -> Any:
        r = self._c.get(path)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.json()

    def put(self, path: str, body: dict) -> None:
        self._c.put(path, json=body).raise_for_status()

    def patch(self, path: str, body: dict) -> None:
        self._c.patch(path, json=body).raise_for_status()
