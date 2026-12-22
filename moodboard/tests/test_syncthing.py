"""DDR-002 F5 — Syncthing capture folder: additive, idempotent plan; never touches global options."""

from __future__ import annotations

from pathlib import Path

import pytest

from mb import syncthing

ME, PHONE, OTHER = "MAC0000-AAAAAAA", "IPHONE0-BBBBBBB", "LAPTOP0-CCCCCCC"


class FakeAPI:
    def __init__(self, folders: dict | None = None, devices: dict | None = None) -> None:
        self.folders = folders or {}
        self.devices = devices or {
            ME: {"deviceID": ME, "addresses": ["dynamic"]},
            PHONE: {"deviceID": PHONE, "addresses": ["dynamic"]},
        }
        self.calls: list[tuple[str, str]] = []
        self.options = {"globalAnnounceEnabled": True, "relaysEnabled": True}

    def get(self, path: str):
        if path == "/rest/system/status":
            return {"myID": ME}
        if path == "/rest/config/defaults/folder":
            return {"id": "", "path": "~", "type": "sendreceive", "devices": [], "ignorePerms": False}
        if path == "/rest/config/folders":
            return list(self.folders.values())
        if path.startswith("/rest/config/devices/"):
            return self.devices.get(path.rsplit("/", 1)[1])
        raise AssertionError(path)

    def put(self, path: str, body: dict) -> None:
        self.calls.append(("PUT", path))
        self.folders[body["id"]] = body

    def patch(self, path: str, body: dict) -> None:
        self.calls.append(("PATCH", path))
        self.devices[path.rsplit("/", 1)[1]].update(body)


def test_plan_creates_folder_shared_only_with_the_phone_and_pins_lan_address(tmp_path: Path) -> None:
    api = FakeAPI()
    plan = syncthing.plan(api, tmp_path / "capture" / "inbox", PHONE, "192.168.1.60")
    assert [a.kind for a in plan.actions] == ["create-folder", "pin-device"]
    syncthing.apply(api, plan)
    f = api.folders[syncthing.FOLDER_ID]
    assert f["path"] == str(tmp_path / "capture" / "inbox") and f["type"] == "sendreceive"
    assert sorted(d["deviceID"] for d in f["devices"]) == sorted([ME, PHONE])
    assert f["ignorePerms"] is True
    assert api.devices[PHONE]["addresses"] == ["tcp://192.168.1.60:22000"]
    assert api.options == {"globalAnnounceEnabled": True, "relaysEnabled": True}, "global options untouched"


def test_plan_is_idempotent(tmp_path: Path) -> None:
    api = FakeAPI()
    syncthing.apply(api, syncthing.plan(api, tmp_path, PHONE, "192.168.1.60"))
    api.calls.clear()
    assert syncthing.plan(api, tmp_path, PHONE, "192.168.1.60").actions == []


def test_refuses_to_pin_a_device_that_syncs_other_folders(tmp_path: Path) -> None:
    keepass = {
        "id": "3rscx-abx4w",
        "label": "KeePassSync",
        "devices": [{"deviceID": ME}, {"deviceID": PHONE}],
    }
    api = FakeAPI(folders={"3rscx-abx4w": keepass})
    plan = syncthing.plan(api, tmp_path, PHONE, "192.168.1.60")
    assert [a.kind for a in plan.actions] == ["create-folder"]
    assert any("KeePassSync" in w for w in plan.warnings)
    forced = syncthing.plan(api, tmp_path, PHONE, "192.168.1.60", force_pin=True)
    assert "pin-device" in [a.kind for a in forced.actions]


def test_unknown_phone_device_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(syncthing.SetupError, match="not paired"):
        syncthing.plan(FakeAPI(), tmp_path, OTHER, "192.168.1.60")


def test_rejects_non_lan_address(tmp_path: Path) -> None:
    with pytest.raises(syncthing.SetupError, match="private LAN"):
        syncthing.plan(FakeAPI(), tmp_path, PHONE, "8.8.8.8")


def test_api_key_is_read_from_local_config(tmp_path: Path) -> None:
    cfg = tmp_path / "config.xml"
    cfg.write_text(
        "<configuration><gui><address>127.0.0.1:8384</address><apikey>k3y</apikey></gui></configuration>"
    )
    assert syncthing.local_gui(cfg) == ("http://127.0.0.1:8384", "k3y")
