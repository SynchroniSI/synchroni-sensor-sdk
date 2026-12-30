from datetime import UTC, datetime

import pytest

from synchroni_sensor_sdk.async_api.driver.managed_usb import windows
from synchroni_sensor_sdk.core.exceptions import ManagedUsbUnavailableError


class ConfigManager:
    ids = [rf"USB\VID_2357&PID_0604\{i}" for i in range(4)] + [r"USB\VID_8087&PID_0AAA\internal"]
    data = "\0".join([*ids, r"USB\VID_2357&PID_0604\unplugged"]) + "\0\0"
    hotplugs = 1

    def CM_Get_Device_ID_List_SizeW(self, size, bus, flags):
        assert bus == "USB" and flags == 0x101
        size._obj.value = len(self.data)
        return 0

    def CM_Get_Device_ID_ListW(self, bus, buf, length, flags):
        assert bus == "USB" and flags == 0x101 and length.value == len(self.data)
        buf[:] = self.data
        self.hotplugs -= 1
        return 0x1A if self.hotplugs >= 0 else 0  # CR_BUFFER_SMALL after a hotplug

    def CM_Locate_DevNodeW(self, node, instance, _flags):
        node._obj.value = self.ids.index(instance) if instance in self.ids else 0
        return 0x0D if instance.endswith("unplugged") else 0

    def CM_Get_DevNode_PropertyW(self, node, key, kind, buf, size, _flags):
        value = (self.props if node.value < 4 else {6: "BTHUSB", 33: 1}).get(key._obj.pid)
        if value is None:
            return 0x25  # CR_NO_SUCH_VALUE
        if isinstance(value, str):
            kind._obj.value = 0x2012 if key._obj.pid == 37 else 0x12
            if key._obj.pid != 33:  # A wrong-type policy must be ignored before interpreting its bytes.
                buf.value = value
        else:
            assert size._obj.value == 4
            kind._obj.value, buf._obj.value = 0x07, value
        return 0


@pytest.mark.parametrize(
    "service,policy",
    [("WinUSB", 3), ("BTHUSB", 3), ("libusbK", 3), (None, 3), ("WinUSB", None), ("WinUSB", "3"), ("BTHUSB", 1)],
)
async def test_usb_snapshot_across_drivers_and_removal_policies(monkeypatch, service, policy):
    cm = ConfigManager()
    cm.props = {6: service, 14: "藍牙 USB", 33: policy, 3: 31, 37: "PCIROOT(B2)#USBROOT(0)#USB(2)#USB(1)"}
    monkeypatch.setattr(windows, "_config_manager", lambda: cm)
    candidates = await windows.list_windows_pnp_candidates(1)
    assert [c.instance_id for c in candidates] == cm.ids
    assert candidates[0].name == "藍牙 USB" and candidates[0].status == "Problem"
    rows = windows.windows_adapters_from_pnp_candidates(candidates, datetime.now(UTC))
    eligible = service in {"WinUSB", "BTHUSB"} and policy == 3
    assert len(rows) == 5 and rows[0].usb_port_path == "2.1"
    assert all(row.claim_required == eligible for row in rows[:4])
    assert all((row.source == "managed_usb") == (service == "libusbK") for row in rows[:4])
    assert not rows[-1].is_external and not rows[-1].claim_required


@pytest.mark.parametrize("timeout,reason", [(1, "changed repeatedly"), (0, "timed out")])
async def test_discovery_failure_is_distinct_from_empty_inventory(monkeypatch, timeout, reason):
    cm = ConfigManager()
    cm.hotplugs = 3
    monkeypatch.setattr(windows, "_config_manager", lambda: cm)
    with pytest.raises(ManagedUsbUnavailableError, match=reason):
        await windows.list_windows_pnp_candidates(timeout)
    if timeout:
        assert cm.hotplugs == 0
