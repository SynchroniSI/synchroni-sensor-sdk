from __future__ import annotations

import asyncio
import ctypes
import re
import sys
from collections import Counter
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from uuid import UUID

from synchroni_sensor_sdk.async_api.driver.managed_usb.usb_common import (
    MANAGED_USB_ADAPTER_ID_PREFIX,
    VID_PID_RE,
    is_known_usb_bluetooth_adapter,
    list_libusb_managed_usb_adapters,
    looks_like_usb_bluetooth_adapter,
    usb_display_name,
)
from synchroni_sensor_sdk.core.bluetooth import WINDOWS_CLAIM_ACTION_LIBUSBK, BluetoothAdapter
from synchroni_sensor_sdk.core.exceptions import ManagedUsbUnavailableError

WINDOWS_SYSTEM_ADAPTER_ID_PREFIX = "system:windows:"
WINDOWS_OS_BLUETOOTH_SERVICES = {"bthenum", "bthmini", "bthport", "bthusb"}


def encode_windows_adapter_id_token(instance_id: str) -> str:
    """Encode a Windows PnP instance id for use in public adapter ids.

    PnP instance ids contain ``&`` (``VID_xxxx&PID_yyyy``). Raw ``&`` breaks
    ``cmd.exe`` / ``poetry run`` when users paste ids into a shell, so adapter
    ids use ``%26`` instead. :attr:`BluetoothAdapter.device_instance_id` keeps
    the original PnP string for Windows APIs.
    """
    return instance_id.lower().replace("&", "%26")


def normalize_windows_adapter_id(adapter_id: str) -> str:
    """Normalize adapter id spelling so raw ``&`` and ``%26`` compare equal."""
    return encode_windows_adapter_id_token(adapter_id.strip())


@dataclass(frozen=True)
class WindowsPnpCandidate:
    instance_id: str
    name: str
    status: str
    device_class: str
    service: str
    manufacturer: str | None
    driver_name: str | None
    vendor_id: str | None
    product_id: str | None
    removal_policy: int | None = None
    usb_port_path: str | None = None


async def list_windows_managed_usb_adapters(command_timeout_s: float) -> list[BluetoothAdapter]:
    now = datetime.now(UTC)
    libusb_adapters, pnp_candidates = await asyncio.gather(
        list_windows_libusb_adapters(now), list_windows_pnp_candidates(command_timeout_s)
    )
    pnp_adapters = windows_adapters_from_pnp_candidates(pnp_candidates, now)

    return reconcile_windows_adapters(libusb_adapters, pnp_adapters)


async def list_windows_libusb_adapters(now: datetime) -> list[BluetoothAdapter]:
    return await asyncio.to_thread(
        list_libusb_managed_usb_adapters,
        now,
        platform_name="windows",
    )


async def list_windows_pnp_candidates(command_timeout_s: float) -> list[WindowsPnpCandidate]:
    """Keep the Windows inventory off the event loop and bound the whole snapshot."""
    try:
        return await asyncio.wait_for(asyncio.to_thread(_read_usb_devices), timeout=command_timeout_s)
    except asyncio.TimeoutError as exc:  # noqa: UP041 - distinct exception on Python 3.10
        raise ManagedUsbUnavailableError("Windows USB device discovery timed out. Retry Scan.") from exc
    except OSError as exc:
        raise ManagedUsbUnavailableError(f"Windows could not enumerate USB devices: {exc}") from exc


# cfgmgr32.h and devpkey.h. Use the USB enumerator across all driver classes,
# including radios that Windows sees but cannot start alongside another radio.
_CM_GETIDLIST_FILTER_ENUMERATOR = 0x0001
_CM_GETIDLIST_FILTER_PRESENT = 0x0100
_CR_BUFFER_SMALL = 0x1A
_CR_NO_SUCH_DEVNODE = 0x0D
_DEVPROP_TYPE_UINT32 = 0x07
_DEVPROP_TYPE_STRING = 0x12
_DEVPROP_TYPE_STRING_LIST = 0x2012


class _PropertyKey(ctypes.Structure):
    _fields_ = [("fmtid", ctypes.c_ubyte * 16), ("pid", ctypes.c_uint32)]


def _property_key(guid: str, pid: int) -> _PropertyKey:
    return _PropertyKey((ctypes.c_ubyte * 16).from_buffer_copy(UUID(guid).bytes_le), pid)


_DEVICE = "a45c254e-df1c-4efd-8020-67d146a850e0"
_DESCRIPTION = _property_key(_DEVICE, 2)
_SERVICE = _property_key(_DEVICE, 6)
_CLASS = _property_key(_DEVICE, 9)
_MANUFACTURER = _property_key(_DEVICE, 13)
_FRIENDLY_NAME = _property_key(_DEVICE, 14)
_REMOVAL_POLICY = _property_key(_DEVICE, 33)
_LOCATION_PATHS = _property_key(_DEVICE, 37)
_DRIVER_INF = _property_key("a8b865dd-2e3d-4094-ad97-e593a70c75d6", 5)
_PROBLEM_CODE = _property_key("4340a6c5-93fa-4706-972c-7b648008a5a7", 3)


def _present_usb_ids(cm: ctypes.CDLL) -> list[str]:
    flags = _CM_GETIDLIST_FILTER_ENUMERATOR | _CM_GETIDLIST_FILTER_PRESENT
    length = ctypes.c_uint32()
    for _ in range(3):
        result = cm.CM_Get_Device_ID_List_SizeW(ctypes.byref(length), "USB", flags)
        if result:
            raise OSError(f"Could not size the USB device list (CONFIGRET {result:#x})")

        # The list length is in wide characters, including the final double NUL.
        buffer = ctypes.create_unicode_buffer(length.value)
        result = cm.CM_Get_Device_ID_ListW("USB", buffer, length, flags)
        if result == _CR_BUFFER_SMALL:
            continue  # A device arrived between the size query and enumeration.
        if result:
            raise OSError(f"Could not read the USB device list (CONFIGRET {result:#x})")
        return [item for item in ctypes.wstring_at(buffer, length.value).split("\0") if item]

    raise OSError("USB device list changed repeatedly during discovery")


def _config_manager() -> ctypes.CDLL:
    if sys.platform != "win32":
        raise OSError("USB device discovery requires Windows")
    return ctypes.WinDLL("cfgmgr32.dll", winmode=0x0800)  # LOAD_LIBRARY_SEARCH_SYSTEM32


def _read_usb_devices() -> list[WindowsPnpCandidate]:
    cm = _config_manager()
    candidates = []
    for instance_id in _present_usb_ids(cm):
        match = VID_PID_RE.search(instance_id)
        if not match:
            continue

        node = ctypes.c_uint32()
        result = cm.CM_Locate_DevNodeW(ctypes.byref(node), instance_id, 0)
        if result == _CR_NO_SUCH_DEVNODE:
            continue  # Unplugged since the snapshot.
        if result:
            raise OSError(f"Could not locate USB device (CONFIGRET {result:#x})")
        candidates.append(_read_candidate(cm, node, instance_id, match[1].lower(), match[2].lower()))

    return candidates


def _read_candidate(
    cm: ctypes.CDLL, node: ctypes.c_uint32, instance_id: str, vendor_id: str, product_id: str
) -> WindowsPnpCandidate:
    def text(key: _PropertyKey, expected: int = _DEVPROP_TYPE_STRING) -> str | None:
        buffer = ctypes.create_unicode_buffer(1024)
        size = ctypes.c_uint32(ctypes.sizeof(buffer))
        kind = ctypes.c_uint32()
        result = cm.CM_Get_DevNode_PropertyW(node, ctypes.byref(key), ctypes.byref(kind), buffer, ctypes.byref(size), 0)
        if result or kind.value != expected:
            return None
        return buffer.value.strip() or None

    def number(key: _PropertyKey) -> int | None:
        value = ctypes.c_uint32()
        size = ctypes.c_uint32(ctypes.sizeof(value))
        kind = ctypes.c_uint32()
        result = cm.CM_Get_DevNode_PropertyW(
            node, ctypes.byref(key), ctypes.byref(kind), ctypes.byref(value), ctypes.byref(size), 0
        )
        if result or kind.value != _DEVPROP_TYPE_UINT32 or size.value != ctypes.sizeof(value):
            return None
        return value.value

    manufacturer = text(_MANUFACTURER)
    problem = number(_PROBLEM_CODE)
    return WindowsPnpCandidate(
        instance_id=instance_id,
        name=usb_display_name(text(_FRIENDLY_NAME) or text(_DESCRIPTION), manufacturer),
        status="Unknown" if problem is None else ("Problem" if problem else "OK"),
        device_class=text(_CLASS) or "",
        service=text(_SERVICE) or "",
        manufacturer=manufacturer,
        driver_name=text(_DRIVER_INF),
        vendor_id=vendor_id,
        product_id=product_id,
        removal_policy=number(_REMOVAL_POLICY),
        usb_port_path=_port_path(text(_LOCATION_PATHS, _DEVPROP_TYPE_STRING_LIST)),
    )


def _port_path(location: str | None) -> str | None:
    # The first location path contains the full USB hub chain. USBROOT is not a libusb bus number.
    if not location or not re.search(r"#USBROOT\(\d+\)(?:#USB\([1-9]\d*\))+(?:#USBMI\(\d+\))?$", location):
        return None
    return ".".join(re.findall(r"#USB\((\d+)\)", location))


def windows_adapters_from_pnp_candidates(
    candidates: list[WindowsPnpCandidate],
    now: datetime,
) -> list[BluetoothAdapter]:
    adapters: list[BluetoothAdapter] = []

    for candidate in candidates:
        service = candidate.service.strip().lower()
        known = is_known_usb_bluetooth_adapter(candidate.vendor_id, candidate.product_id)
        managed = service == "libusbk" and (
            known or looks_like_usb_bluetooth_adapter(windows_row_searchable_text(candidate))
        )
        if not (managed or known or windows_row_looks_like_os_bluetooth(candidate)):
            continue

        # WinUSB may appear in libusb. Keep its PnP identity for setup until libusbK is active.
        external = managed or windows_row_is_removable(candidate)
        claim_required = known and external and service in {"bthusb", "winusb"}
        message = windows_claim_message(candidate) if claim_required else None
        prefix = f"{MANAGED_USB_ADAPTER_ID_PREFIX}windows:" if managed else WINDOWS_SYSTEM_ADAPTER_ID_PREFIX
        adapters.append(
            BluetoothAdapter(
                id=f"{prefix}{encode_windows_adapter_id_token(candidate.instance_id)}",
                source="managed_usb" if managed else "system",
                platform="windows",
                transport="libusbk" if managed else "os",
                name=candidate.name,
                vendor_id=candidate.vendor_id,
                product_id=candidate.product_id,
                device_instance_id=candidate.instance_id,
                usb_port_path=candidate.usb_port_path,
                driver_name=candidate.driver_name or candidate.service or None,
                connectable=False,
                last_seen_at=now,
                is_external=external,
                claim_required=claim_required,
                claim_action=WINDOWS_CLAIM_ACTION_LIBUSBK if claim_required else None,
                claim_message=message,
                unavailable_reason=(
                    "Cannot verify the USB bus and port for this dongle. Reconnect it directly to a USB port and retry."
                    if managed
                    else message or "This controller is not eligible for automatic libusbK setup."
                ),
            )
        )

    return adapters


def reconcile_windows_adapters(
    libusb_adapters: list[BluetoothAdapter],
    pnp_adapters: list[BluetoothAdapter],
) -> list[BluetoothAdapter]:
    by_vid_pid: dict[tuple[str, ...], dict[str, list[BluetoothAdapter]]] = {}
    for source_name, adapters in [("managed", libusb_adapters), ("pnp", pnp_adapters)]:
        for adapter in adapters:
            key = adapter_vid_pid_key(adapter)
            by_vid_pid.setdefault(key, {"managed": [], "pnp": []})[source_name].append(adapter)

    reconciled: list[BluetoothAdapter] = []
    for groups in by_vid_pid.values():
        if groups["pnp"]:
            reconciled.extend(_reconcile_model(groups["managed"], groups["pnp"]))

    return dedupe_adapters_by_id(reconciled)


def _reconcile_model(managed: list[BluetoothAdapter], pnp: list[BluetoothAdapter]) -> list[BluetoothAdapter]:
    managed_count = sum(row.source == "managed_usb" for row in pnp)
    if not managed_count and len({row.claim_required for row in pnp}) == 1:
        return pnp
    routes = dedupe_adapters_by_id(managed)
    if managed_count == len(pnp) == len(routes):
        return routes

    # WinUSB also appears in libusb. Across root hubs the same port chain may repeat.
    # A missing PnP location can alias any sibling, so require complete PnP paths.
    paths = Counter(row.usb_port_path for row in pnp)
    result = []
    for row in pnp:
        path = row.usb_port_path
        if row.source == "managed_usb" and None not in paths and paths[path] == 1:
            matches = [route for route in routes if route.usb_port_path == path]
            if len(matches) == 1:
                result.append(replace(matches[0], device_instance_id=row.device_instance_id))
                continue
        if managed_count < len(pnp) and row.is_external:
            row = replace(
                row,
                claim_required=False,
                claim_action=None,
                claim_message=None,
                unavailable_reason=(
                    "Windows cannot safely use or set up this dongle alongside another of the same model. "
                    "Unplug the other dongles of this model and retry."
                ),
            )
        result.append(row)
    return result


def adapter_vid_pid_key(adapter: BluetoothAdapter) -> tuple[str, ...]:
    if adapter.vendor_id is None or adapter.product_id is None:
        return ("adapter", adapter.id)
    return ("vidpid", adapter.vendor_id.lower(), adapter.product_id.lower())


def dedupe_adapters_by_id(adapters: list[BluetoothAdapter]) -> list[BluetoothAdapter]:
    by_id: dict[str, BluetoothAdapter] = {}
    for adapter in adapters:
        by_id.setdefault(adapter.id, adapter)
    return list(by_id.values())


def windows_row_searchable_text(candidate: WindowsPnpCandidate) -> str:
    return " ".join(
        value
        for value in [
            candidate.name,
            candidate.service,
            candidate.device_class,
            candidate.manufacturer,
            candidate.driver_name,
            candidate.vendor_id,
            candidate.product_id,
        ]
        if value is not None and value != ""
    )


def windows_row_looks_like_os_bluetooth(candidate: WindowsPnpCandidate) -> bool:
    return (
        candidate.device_class.strip().lower() == "bluetooth"
        or candidate.service.strip().lower() in WINDOWS_OS_BLUETOOTH_SERVICES
    )


def windows_row_is_removable(candidate: WindowsPnpCandidate) -> bool:
    # CM_REMOVAL_POLICY_EXPECT_ORDERLY_REMOVAL / EXPECT_SURPRISE_REMOVAL.
    return candidate.removal_policy in {2, 3}


def windows_claim_message(candidate: WindowsPnpCandidate) -> str:
    vendor_id = (candidate.vendor_id or "unknown").upper()
    product_id = (candidate.product_id or "unknown").upper()
    return (
        "This USB dongle requires libusbK. Windows will ask for administrator approval. "
        f"VID:{vendor_id} PID:{product_id}"
    )
