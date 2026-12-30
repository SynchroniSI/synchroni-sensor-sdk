import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from threading import Event
from unittest.mock import AsyncMock, Mock

import pytest

from synchroni_sensor_sdk.async_api.driver.managed_usb import usb_common, windows, windows_claim, windows_installer
from synchroni_sensor_sdk.async_api.multi_adapter.controller import MultiAdapterController
from synchroni_sensor_sdk.core.exceptions import BluetoothAdapterBusyError, ClaimFailedError

NOW = datetime.now(UTC)
HELPER = Path("Drivers") / windows_installer.INSTALLER_NAME


def radio(service="BTHUSB", serial="01", **changes):
    candidate = windows.WindowsPnpCandidate(
        rf"USB\VID_2357&PID_0604\{serial}", "TP-Link", "OK", "USBDevice", service, None, None, "2357", "0604", 3
    )
    return windows.windows_adapters_from_pnp_candidates([replace(candidate, **changes)], NOW)[0]


def test_windows_routes_require_libusbk_and_survive_unreadable_serial(monkeypatch):
    device = usb_common.LibusbUsbDevice(
        "USB", None, "2357", "0604", "serial", "1-2.1", "usb:1-2.1", usb_bus=1, usb_port_path="2.1"
    )
    peer = replace(device, serial_number=None, usb_port_path="2.2", usb_transport="usb:1-2.2", identity="1-2.2")
    missing = [replace(device, usb_bus=None), replace(peer, usb_port_path=None)]
    scans = Mock(side_effect=[[device, peer], [peer, replace(device, serial_number=None)], missing, [device]])
    monkeypatch.setattr(usb_common, "list_libusb_usb_devices", scans)
    discover = usb_common.list_libusb_managed_usb_adapters
    routes = discover(NOW, platform_name="windows")
    assert [row.id for row in routes] == ["usb:windows:1-2.1", "usb:windows:1-2.2"]
    assert [row.id for row in discover(NOW, platform_name="windows")] == [routes[1].id, routes[0].id]
    assert discover(NOW, platform_name="windows") == []
    assert discover(NOW, platform_name="macos")[0].id.endswith(":serial")
    old, ready = radio("WinUSB"), radio("libusbK")
    reconcile = windows.reconcile_windows_adapters
    assert reconcile(routes[:1], [old]) == [old] and reconcile(routes, []) == []
    unavailable, blocked = reconcile(routes, [ready, old])
    assert not unavailable.connectable and not blocked.claim_required and "Unplug" in blocked.unavailable_reason
    active = replace(ready, usb_port_path="2.2")
    blocked, usable = reconcile(routes, [replace(old, usb_port_path="2.1"), active])
    assert usable.id == routes[1].id and usable.connectable and not blocked.claim_required
    assert not reconcile(routes, [active, replace(old, usb_port_path="2.2")])[0].connectable
    pair = [ready, radio("libusbK", "02")]
    assert reconcile(routes, pair) == routes and reconcile([], pair) == pair


@pytest.fixture
def run(monkeypatch):
    command = Mock(return_value=Mock(returncode=0))
    monkeypatch.setattr(windows_claim.platform, "system", lambda: "Windows")
    monkeypatch.setattr(windows_installer, "_machine_installer", lambda: HELPER)
    monkeypatch.setattr(windows_claim.subprocess, "run", command)
    monkeypatch.setattr("asyncio.sleep", AsyncMock())
    return command


def scan(monkeypatch, *snapshots):
    source = "synchroni_sensor_sdk.async_api.driver.managed_usb.inventory.list_all_adapters"
    monkeypatch.setattr(source, AsyncMock(side_effect=snapshots))
    return MultiAdapterController()


@pytest.mark.parametrize("usable", [True, False])
async def test_setup_rechecks_every_route_before_scanning(monkeypatch, run, usable):
    rows = [radio(), radio("WinUSB", "02")]
    ready = [replace(radio("libusbK", key), connectable=True, usb_transport=key) for key in ("01", "02")]
    resolve = Mock(wraps=windows_claim.ensure_libusbk_installer)
    monkeypatch.setattr(windows_claim, "ensure_libusbk_installer", resolve)
    prepare = scan(monkeypatch, rows, rows, [], ready if usable else [], [], []).prepare_windows_dongles
    assert all(row.setup_requested for row in await prepare())
    assert await prepare([rows[1].id, rows[0].id]) == (ready if usable else [])
    resolve.assert_called_once_with(None, for_scan=True)
    ids = [row.device_instance_id for row in rows]
    run.assert_called_once_with([str(HELPER), "--approved", *ids], cwd=HELPER.parent, check=False)


async def test_approval_cannot_expand_or_be_replayed(monkeypatch, run):
    row = radio()
    other = replace(radio("libusbK"), vendor_id="0a12", connectable=True, usb_transport="usb:3-4")
    for changed in ([other], [row, radio(serial="02")], [row, other]):
        prepare = scan(monkeypatch, [row], changed, [other]).prepare_windows_dongles
        assert (await prepare())[0].setup_requested
        assert await prepare([row.id] * len(changed)) == []
        assert await prepare([row.id]) == []
    run.assert_not_called()


async def test_cancellation_requires_explicit_retry_or_detach(monkeypatch, run):
    row = radio()
    run.return_value.returncode = 1223
    prepare = scan(monkeypatch, [row], [row], [row], [row], [row], [], [row]).prepare_windows_dongles
    assert (await prepare())[0].setup_requested
    assert await prepare([row.id]) == []
    assert await prepare() == [row]
    assert (await prepare([]))[0].setup_requested
    assert await prepare([row.id]) == []
    assert run.call_count == 2
    assert await prepare() == []
    assert (await prepare())[0].setup_requested


async def test_cancelled_task_cannot_launch_another_installer(run):
    started, finish = Event(), Event()

    def block(*_args, **_kwargs):
        started.set()
        finish.wait(5)
        return Mock(returncode=0)

    run.side_effect = block
    task = asyncio.create_task(windows_claim.claim_windows_adapter(radio()))
    try:
        assert await asyncio.to_thread(started.wait, 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        with pytest.raises(ClaimFailedError, match="already running"):
            await windows_claim.claim_windows_adapter(radio())
    finally:
        finish.set()
        with windows_claim._installer_lock:
            run.assert_called_once()


async def test_ineligible_radios_block_their_model(monkeypatch, run):
    ready, row = radio("libusbK", "02"), radio()
    blocked = [ready, radio(removal_policy=1), radio(vendor_id="ffff")]
    controller = scan(monkeypatch, blocked, [row, ready], [row])
    assert await controller.prepare_windows_dongles() == blocked
    assert await controller.prepare_windows_dongles() == [row, ready]
    await controller.reserve(row.id, "MAC")
    assert (await controller.prepare_windows_dongles())[0].is_in_use
    run.assert_not_called()


async def test_manual_claim_requires_a_single_radio(monkeypatch, run):
    row, ready = radio("WinUSB"), radio("libusbK")
    controller = scan(monkeypatch, [row, radio(serial="02")], [row], [ready], [ready])
    with pytest.raises(BluetoothAdapterBusyError):
        await controller.claim_adapter(row.id)
    assert (await controller.claim_adapter(row.id)).success
    assert (await controller.claim_adapter(ready.id)).success
    run.assert_called_once_with([str(HELPER), "--approved", row.device_instance_id], cwd=HELPER.parent, check=False)
