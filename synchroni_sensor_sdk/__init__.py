"""Synchroni sensor SDK v2."""

import os

from synchroni_sensor_sdk.async_api.driver.gforce.bleak_no_ack_patch import (
    apply as _apply_bleak_no_ack_patch,
)
from synchroni_sensor_sdk.async_api.driver.gforce.winrt_high_throughput import (
    apply as _apply_winrt_high_throughput_patch,
)
from synchroni_sensor_sdk.async_api.driver.managed_usb.windows_installer import (
    clear_libusbk_installer_cache,
    ensure_libusbk_installer,
    libusbk_installer_cache_dir,
)
from synchroni_sensor_sdk.async_api.sensor_hub import ScanResult
from synchroni_sensor_sdk.async_api.sensor_hub import SensorHub as AsyncSensorHub
from synchroni_sensor_sdk.core.bluetooth import (
    SYSTEM_DEFAULT_ADAPTER_ID,
    BluetoothAdapter,
    BluetoothCapability,
    ClaimResult,
    SensorRoute,
)
from synchroni_sensor_sdk.core.device import (
    BREATHE_PRODUCT_SPECIFICATION,
    GFORCE_OCT_PRODUCT_SPECIFICATION,
    GFORCE_PRO_PRODUCT_SPECIFICATION,
    NATIVE_DEVICE_PROFILES,
    NURA_NEO_PRODUCT_SPECIFICATION,
    NURA_OCTO_PRODUCT_SPECIFICATION,
    NURA_PENTO_PRODUCT_SPECIFICATION,
    NURA_PRODUCT_SPECIFICATION,
    NURA_TRIO_PRODUCT_SPECIFICATION,
    NURA_UNO_PRODUCT_SPECIFICATION,
    OB3000_PRODUCT_SPECIFICATION,
    ORION_A_PRODUCT_SPECIFICATION,
    ORION_B_PRODUCT_SPECIFICATION,
    ORION_C_PRODUCT_SPECIFICATION,
    ORION_PRODUCT_SPECIFICATION,
    OYWW1000_PRODUCT_SPECIFICATION,
    NativeDeviceProfile,
    ProductSpecification,
    SignalAcquisitionMode,
    native_device_profile,
    native_device_profile_by_id,
    published_product_specification,
)
from synchroni_sensor_sdk.core.exceptions import (
    AdapterFirmwareError,
    BluetoothAdapterBusyError,
    BluetoothAdapterClaimRequiredError,
    BluetoothAdapterNotFoundError,
    ClaimFailedError,
    DataContextInitError,
    DataContextInitInProgressError,
    DataContextNotTransferringError,
    DataContextReadSamplesError,
    DataContextStopStreamingError,
    DataNotificationInProgressError,
    InvalidDeviceServiceError,
    ManagedUsbUnavailableError,
    MultiAdapterDisabledError,
    SensorError,
    SensorNotConnectedError,
    SensorNotInitializedError,
    SensorNotReadyError,
    SensorTerminatedError,
    StartDataNotificationError,
    StopDataNotificationError,
    WindowsClaimUnavailableError,
)
from synchroni_sensor_sdk.core.logging_config import configure_logging
from synchroni_sensor_sdk.sync_api.sensor_hub import SensorHub, sensor_hub

# Windows: prefer high-throughput BLE connection parameters when available.
_apply_winrt_high_throughput_patch()

# Optional: force write-without-response on known command characteristic UUIDs.
if os.environ.get("SENSOR_SDK_FORCE_NO_ACK", "0") == "1":
    _apply_bleak_no_ack_patch()

__all__ = [
    "clear_winusb_installer_cache",
    "ensure_winusb_installer",
    "winusb_installer_cache_dir",
    "AdapterFirmwareError",
    "AsyncSensorHub",
    "BluetoothAdapter",
    "BluetoothAdapterBusyError",
    "BluetoothAdapterClaimRequiredError",
    "BluetoothAdapterNotFoundError",
    "BluetoothCapability",
    "BREATHE_PRODUCT_SPECIFICATION",
    "ClaimFailedError",
    "ClaimResult",
    "clear_libusbk_installer_cache",
    "DataContextInitError",
    "DataContextInitInProgressError",
    "DataContextNotTransferringError",
    "DataContextReadSamplesError",
    "DataContextStopStreamingError",
    "DataNotificationInProgressError",
    "ensure_libusbk_installer",
    "GFORCE_OCT_PRODUCT_SPECIFICATION",
    "GFORCE_PRO_PRODUCT_SPECIFICATION",
    "InvalidDeviceServiceError",
    "ManagedUsbUnavailableError",
    "MultiAdapterDisabledError",
    "NATIVE_DEVICE_PROFILES",
    "NURA_NEO_PRODUCT_SPECIFICATION",
    "NURA_OCTO_PRODUCT_SPECIFICATION",
    "NURA_PENTO_PRODUCT_SPECIFICATION",
    "NURA_PRODUCT_SPECIFICATION",
    "NURA_TRIO_PRODUCT_SPECIFICATION",
    "NURA_UNO_PRODUCT_SPECIFICATION",
    "NativeDeviceProfile",
    "ORION_A_PRODUCT_SPECIFICATION",
    "ORION_B_PRODUCT_SPECIFICATION",
    "ORION_C_PRODUCT_SPECIFICATION",
    "ORION_PRODUCT_SPECIFICATION",
    "OYWW1000_PRODUCT_SPECIFICATION",
    "OB3000_PRODUCT_SPECIFICATION",
    "ProductSpecification",
    "SignalAcquisitionMode",
    "SYSTEM_DEFAULT_ADAPTER_ID",
    "ScanResult",
    "SensorError",
    "SensorHub",
    "SensorNotConnectedError",
    "SensorNotInitializedError",
    "SensorNotReadyError",
    "SensorRoute",
    "SensorTerminatedError",
    "StartDataNotificationError",
    "StopDataNotificationError",
    "WindowsClaimUnavailableError",
    "configure_logging",
    "native_device_profile",
    "native_device_profile_by_id",
    "published_product_specification",
    "sensor_hub",
    "libusbk_installer_cache_dir",
]


# SDK 3.x imports resolve to the same libusbK helper.
clear_winusb_installer_cache = clear_libusbk_installer_cache
ensure_winusb_installer = ensure_libusbk_installer
winusb_installer_cache_dir = libusbk_installer_cache_dir
