"""Claim dedicated Windows USB radios through one libusbK installer."""

from __future__ import annotations

import asyncio
import platform
import subprocess
from collections.abc import Sequence
from pathlib import Path

from synchroni_sensor_sdk.async_api.driver.managed_usb.windows_installer import ensure_libusbk_installer
from synchroni_sensor_sdk.core.bluetooth import (
    KNOWN_EEG_USB_DONGLES,
    WINDOWS_CLAIM_ACTION_LIBUSBK,
    BluetoothAdapter,
    ClaimResult,
)
from synchroni_sensor_sdk.core.exceptions import (
    BluetoothAdapterClaimRequiredError,
    ClaimFailedError,
    WindowsClaimUnavailableError,
)


def _install(instances: list[str], installer_path: str | Path | None, *, machine_only: bool) -> int:
    helper = ensure_libusbk_installer(installer_path, machine_only=machine_only)
    return subprocess.run([str(helper), "--approved", *instances], cwd=helper.parent, check=False).returncode


async def claim_windows_adapter(
    adapter: BluetoothAdapter,
    *,
    approved_peers: Sequence[BluetoothAdapter] = (),
    installer_path: str | Path | None = None,
    machine_only: bool = False,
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
        if (
            row.platform != "windows"
            or row.source != "system"
            or (row.vendor_id, row.product_id) != (adapter.vendor_id, adapter.product_id)
            or not row.claim_required
            or not row.is_external
            or row.is_in_use
            or row.claim_action != WINDOWS_CLAIM_ACTION_LIBUSBK
            or (row.vendor_id, row.product_id) not in KNOWN_EEG_USB_DONGLES
            or not row.device_instance_id
        ):
            raise ClaimFailedError("This adapter is not eligible for dedicated dongle setup.")
        instances.append(row.device_instance_id)

    try:
        code = await asyncio.to_thread(_install, instances, installer_path, machine_only=machine_only)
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
