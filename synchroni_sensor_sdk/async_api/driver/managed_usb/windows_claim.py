"""Claim dedicated Windows USB radios through one libusbK installer."""

from __future__ import annotations

import asyncio
import platform
import subprocess
import threading
from collections.abc import Sequence
from pathlib import Path

from synchroni_sensor_sdk.async_api.driver.managed_usb.usb_common import is_known_usb_bluetooth_adapter
from synchroni_sensor_sdk.async_api.driver.managed_usb.windows_installer import ensure_libusbk_installer
from synchroni_sensor_sdk.core.bluetooth import (
    WINDOWS_CLAIM_ACTION_LIBUSBK,
    BluetoothAdapter,
    ClaimResult,
)
from synchroni_sensor_sdk.core.exceptions import (
    BluetoothAdapterClaimRequiredError,
    ClaimFailedError,
    WindowsClaimUnavailableError,
)


def usb_model(row: BluetoothAdapter) -> tuple[str | None, str | None]:
    return row.vendor_id, row.product_id


def setup_instance(row: BluetoothAdapter) -> str | None:
    """Return the PnP instance eligible for setup at preview and again at launch."""
    if row.claim_required and row.is_external and not row.is_in_use:
        return row.device_instance_id
    return None


_installer_lock = threading.Lock()


def _install(instances: list[str], installer_path: str | Path | None, *, for_scan: bool) -> int:
    # Cancelling the awaiting task does not stop this worker or its elevated child.
    if not _installer_lock.acquire(blocking=False):
        raise ClaimFailedError("Windows dongle setup is already running. Wait for it to finish and retry.")
    try:
        helper = ensure_libusbk_installer(installer_path, for_scan=for_scan)
        return subprocess.run([str(helper), "--approved", *instances], cwd=helper.parent, check=False).returncode
    finally:
        _installer_lock.release()


async def claim_windows_adapter(
    adapter: BluetoothAdapter,
    *,
    approved_peers: Sequence[BluetoothAdapter] = (),
    installer_path: str | Path | None = None,
    for_scan: bool = False,
) -> ClaimResult:
    """Bind only the approved instances of one supported model. The helper owns UAC."""
    if platform.system().lower() != "windows":
        raise WindowsClaimUnavailableError("libusbK claim is only supported on Windows.")

    if not adapter.claim_required and not approved_peers:
        return ClaimResult(
            adapter_id=adapter.id,
            success=True,
            message="Adapter does not require a libusbK claim.",
        )

    instances: list[str] = []
    for row in (adapter, *approved_peers):
        instance = setup_instance(row)
        if (
            row.platform != "windows"
            or row.source != "system"
            or usb_model(row) != usb_model(adapter)
            or row.claim_action != WINDOWS_CLAIM_ACTION_LIBUSBK
            or not is_known_usb_bluetooth_adapter(row.vendor_id, row.product_id)
            or not instance
        ):
            raise ClaimFailedError("This adapter is not eligible for dedicated dongle setup.")
        instances.append(instance)

    try:
        code = await asyncio.to_thread(_install, instances, installer_path, for_scan=for_scan)
    except OSError as exc:
        raise ClaimFailedError(f"Could not launch the libusbK installer: {exc}") from exc
    if code == 1223:
        raise ClaimFailedError("Windows dongle setup was cancelled.")
    if code:
        raise ClaimFailedError(f"Windows dongle setup exited with code {code}.")

    return ClaimResult(
        adapter_id=adapter.id,
        success=True,
        message="libusbK setup completed. Reconnect the dongle if it does not appear as managed USB.",
    )


def require_claimable(adapter: BluetoothAdapter) -> None:
    """Raise if adapter explicitly needs claim before managed connect."""
    if adapter.claim_required:
        raise BluetoothAdapterClaimRequiredError(
            adapter.claim_message or f"Adapter {adapter.id} requires claim_adapter() before managed USB use."
        )
