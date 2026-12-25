"""Windows scan setup without loading USB drivers or changing the host."""

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from synchroni_sensor_sdk.async_api.driver.managed_usb import inventory, usb_common, windows_claim, windows_installer
from synchroni_sensor_sdk.async_api.driver.managed_usb.windows import (
    WindowsPnpCandidate,
    windows_adapters_from_pnp_candidates,
)
from synchroni_sensor_sdk.async_api.multi_adapter.controller import MultiAdapterController
from synchroni_sensor_sdk.core.exceptions import BluetoothAdapterBusyError, ClaimFailedError

NOW = datetime.now(UTC)


HELPER = Path("Drivers") / windows_installer.INSTALLER_NAME


def installer(monkeypatch, code=0):
    run = Mock(return_value=Mock(returncode=code))
    monkeypatch.setattr(windows_claim.platform, "system", lambda: "Windows")
    monkeypatch.setattr(windows_installer, "_machine_installer", lambda: HELPER)
    monkeypatch.setattr(windows_claim.subprocess, "run", run)
    return run


def radio(**changes):
    candidate = WindowsPnpCandidate(
        instance_id=r"USB\VID_2357&PID_0604\01",
        name="TP-Link",
        status="OK",
        device_class="Bluetooth",
        service="BTHUSB",
        manufacturer=None,
        driver_name=None,
        vendor_id="2357",
        product_id="0604",
        removal_policy=3,
    )
    return windows_adapters_from_pnp_candidates([replace(candidate, **changes)], NOW)[0]


def test_windows_route_survives_unreadable_serial(monkeypatch):
    device = usb_common.LibusbUsbDevice(
        "USB", None, "2357", "0604", "serial", "1-2.1", "usb:1-2.1", usb_bus=1, usb_port_path="2.1"
    )
    inventory = Mock(side_effect=[[device], [replace(device, serial_number=None)], [device]])
    monkeypatch.setattr(usb_common, "list_libusb_usb_devices", inventory)
    inventory_rows = usb_common.list_libusb_managed_usb_adapters
    first = inventory_rows(NOW, platform_name="windows")[0]
    assert first.id == inventory_rows(NOW, platform_name="windows")[0].id == "usb:windows:1-2.1"
    assert inventory_rows(NOW, platform_name="macos")[0].id.endswith(":serial")


async def test_setup_uses_new_route_and_skips_ready_devices(monkeypatch):
    row = radio()
    ready = replace(
        row, id="usb:windows:1-2", source="managed_usb", connectable=True, usb_transport="usb:1-2", claim_required=False
    )
    run = installer(monkeypatch)
    controller = MultiAdapterController()
    inventory = AsyncMock(side_effect=[[row], [row], [ready], [ready]])
    monkeypatch.setattr(controller, "refresh_adapters", inventory)
    assert (await controller.prepare_windows_dongles())[0].setup_requested
    run.assert_not_called()
    assert await controller.prepare_windows_dongles([row.id]) == [ready]
    assert await controller.prepare_windows_dongles() == [ready]
    run.assert_called_once_with([str(HELPER), "--approved", row.device_instance_id], cwd=HELPER.parent, check=False)


async def test_declining_suppresses_setup_until_detach(monkeypatch):
    row = radio()
    run = installer(monkeypatch, 1223)
    controller = MultiAdapterController()
    monkeypatch.setattr(controller, "refresh_adapters", AsyncMock(side_effect=[[row], [row], [], [row], [row]]))
    assert (await controller.prepare_windows_dongles())[0].setup_requested
    assert await controller.prepare_windows_dongles() == [row]
    run.assert_not_called()
    assert await controller.prepare_windows_dongles() == []
    assert (await controller.prepare_windows_dongles())[0].setup_requested
    await controller.prepare_windows_dongles([row.id])
    run.assert_called_once_with([str(HELPER), "--approved", row.device_instance_id], cwd=HELPER.parent, check=False)


async def test_approval_cannot_expand_to_another_dongle_or_be_replayed(monkeypatch):
    row = radio()
    extra = replace(row, id="new", device_instance_id="new")
    install = AsyncMock()
    monkeypatch.setattr(windows_claim, "claim_windows_adapter", install)
    controller = MultiAdapterController()
    inventory = AsyncMock(side_effect=[[row], [row], [row, extra], [row]])
    monkeypatch.setattr(controller, "refresh_adapters", inventory)
    await controller.prepare_windows_dongles([row.id])
    assert (await controller.prepare_windows_dongles())[0].setup_requested
    await controller.prepare_windows_dongles([row.id])
    await controller.prepare_windows_dongles([row.id])
    install.assert_not_awaited()


async def test_install_gets_each_approved_instance_in_one_model_specific_call(monkeypatch):
    one = radio()
    two = radio(instance_id=one.device_instance_id + "2")
    run = installer(monkeypatch, 1223)
    controller = MultiAdapterController()
    monkeypatch.setattr(controller, "refresh_adapters", AsyncMock(return_value=[one, two]))
    preview = await controller.prepare_windows_dongles()
    assert [row.id for row in preview if row.setup_requested] == [one.id, two.id]
    await controller.prepare_windows_dongles([two.id, one.id])
    run.assert_called_once_with(
        [str(HELPER), "--approved", one.device_instance_id, two.device_instance_id], cwd=HELPER.parent, check=False
    )


async def test_internal_unknown_busy_and_mixed_driver_radios_are_skipped(monkeypatch):
    row = radio()
    install = AsyncMock()
    monkeypatch.setattr(windows_claim, "claim_windows_adapter", install)
    controller = MultiAdapterController()
    for rows in (
        [radio(removal_policy=1)],
        [radio(vendor_id="ffff")],
        [replace(row, is_in_use=True)],
        [row, replace(row, id="usb:other", source="managed_usb", claim_required=False)],
    ):
        monkeypatch.setattr(controller, "refresh_adapters", AsyncMock(return_value=rows))
        assert await controller.prepare_windows_dongles() == rows
    install.assert_not_awaited()


async def test_setup_waits_for_a_usable_route_and_preserves_failure(monkeypatch):
    row = radio()
    controller = MultiAdapterController()
    monkeypatch.setattr(windows_claim, "claim_windows_adapter", AsyncMock())
    monkeypatch.setattr("asyncio.sleep", AsyncMock())
    inventory = AsyncMock(side_effect=[[row], [row], [], [], [], []])
    monkeypatch.setattr(controller, "refresh_adapters", inventory)
    await controller.prepare_windows_dongles()
    assert await controller.prepare_windows_dongles([row.id]) == [row]
    assert inventory.await_count == 6


async def test_manual_claim_uses_the_scan_installer_and_leaves_existing_winusb_alone(monkeypatch):
    row = radio()
    ready = replace(
        row, id="usb:ready", claim_required=False, claim_action=None, driver_name="WinUSB", source="managed_usb"
    )
    run = installer(monkeypatch)
    controller = MultiAdapterController()
    monkeypatch.setattr(inventory, "list_all_adapters", AsyncMock(side_effect=[[row], [ready], [ready]]))
    result = await controller.claim_adapter(row.id)
    assert result.success and "libusbK" in result.message and result.adapter_id == row.id
    assert (await controller.claim_adapter(ready.id)).success
    run.assert_called_once_with([str(HELPER), "--approved", row.device_instance_id], cwd=HELPER.parent, check=False)


async def test_manual_claim_rejects_an_unapproved_sibling(monkeypatch):
    row = radio()
    run = installer(monkeypatch)
    controller = MultiAdapterController()
    other = replace(row, id="other", device_instance_id="other")
    monkeypatch.setattr(inventory, "list_all_adapters", AsyncMock(return_value=[row, other]))
    with pytest.raises(BluetoothAdapterBusyError):
        await controller.claim_adapter(row.id)
    run.assert_not_called()


async def test_user_cancels_manual_claim(monkeypatch):
    installer(monkeypatch, 1223)
    with pytest.raises(ClaimFailedError, match="cancelled"):
        await windows_claim.claim_windows_adapter(radio())
