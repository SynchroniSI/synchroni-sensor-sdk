"""Find the SDK libusbK helper for Windows claims and approved scans."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import sys
import tempfile
import urllib.error
import urllib.request
from http.client import HTTPException
from pathlib import Path
from typing import Any, cast

from synchroni_sensor_sdk.core.exceptions import WindowsClaimUnavailableError

logger = logging.getLogger(__name__)

LIBUSBK_INSTALLER_ENV = "SYNCHRONI_LIBUSBK_INSTALLER"
MANIFEST_URL_ENV = "SYNCHRONI_SDK_ASSETS_MANIFEST_URL"

DEFAULT_SDK_ASSETS_MANIFEST_URL = "https://synchroni-sdk-assets-654654390239.s3.us-east-2.amazonaws.com/manifest.json"
"""Public registry URL for SDK-distributed installers and related assets."""

LIBUSBK_ARTIFACT_ID = "libusbk-installer"
"""Stable ``id`` field for the libusbK claim helper in ``manifest.json``."""

INSTALLER_NAME = "Synchroni-libusbK.exe"
# Exact x64 helper built from windows/Synchroni-libusbK.cpp for the ENG-486 source checkout.
_SOURCE_HELPER_SHA256 = "c2817059dbdd2052ac4c817b2dbb740e58d88d61692159daee1bddaa2912e01c"
_SOURCE_ARCHIVE_SHA256 = "d24b82b3ff86ad5eea55b63e89d6fc693c77548a07bdbb1fe7aac24df75eb288"
_SOURCE_HELPER_SIZE = 2_729_984
_SOURCE_ARCHIVE_SIZE = 11_023_171
_SOURCE_ASSETS_URL = "https://github.com/SynchroniSI/synchroni-sensor-sdk/releases/download/eng-486-usb-test-1"
_CACHE_DIR_NAME = "synchroni-sensor-sdk"
_CACHE_SUBDIR = "libusbk"
_DOWNLOAD_TIMEOUT_S = 120
_USER_AGENT = "synchroni-sensor-sdk"

__all__ = [
    "DEFAULT_SDK_ASSETS_MANIFEST_URL",
    "MANIFEST_URL_ENV",
    "INSTALLER_NAME",
    "LIBUSBK_ARTIFACT_ID",
    "LIBUSBK_INSTALLER_ENV",
    "clear_libusbk_installer_cache",
    "default_libusbk_installer_path",
    "ensure_libusbk_installer",
    "ensure_libusbk_source_archive",
    "libusbk_installer_cache_dir",
]


def libusbk_installer_cache_dir() -> Path:
    """Return the directory used to cache the downloaded libusbK installer."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA")
        root = Path(base) if base else Path.home() / "AppData" / "Local"
    else:
        base = os.environ.get("XDG_CACHE_HOME")
        root = Path(base) if base else Path.home() / ".cache"
    return root / _CACHE_DIR_NAME / _CACHE_SUBDIR


def clear_libusbk_installer_cache() -> Path:
    """Delete the on-disk libusbK installer cache, if present.

    Returns
    -------
    Path
        The cache directory that was cleared (may not exist after this call).
    """
    cache_dir = libusbk_installer_cache_dir()
    if cache_dir.is_dir():
        shutil.rmtree(cache_dir)
        logger.info("Cleared libusbK installer cache at %s", cache_dir)
    return cache_dir


def _machine_installer() -> Path | None:
    """Look up Program Files independently of the caller's PATH and environment."""
    if sys.platform != "win32":
        return None
    import ctypes

    folder = ctypes.create_unicode_buffer(260)
    if ctypes.windll.shell32.SHGetFolderPathW(None, 0x26, None, 0, folder) != 0:  # CSIDL_PROGRAM_FILES
        raise WindowsClaimUnavailableError("Cannot locate Program Files.")
    helper = Path(folder.value) / "Synchroni" / "Drivers" / INSTALLER_NAME
    return helper if helper.is_file() else None


def default_libusbk_installer_path() -> Path | None:
    """Find a local SDK helper for a manual claim."""
    override = os.environ.get(LIBUSBK_INSTALLER_ENV)
    if override:
        return _explicit_installer(override)
    packaged = Path(__file__).resolve().parents[3] / "resources" / "windows-driver" / INSTALLER_NAME
    if packaged.is_file():
        return packaged
    return _find_cached_installer()


def _explicit_installer(override: str | Path) -> Path:
    path = Path(override).resolve()
    if not path.is_file() or path.name.casefold() != INSTALLER_NAME.casefold():
        raise WindowsClaimUnavailableError(f"Expected {INSTALLER_NAME}, not found at {path}")
    return path


def ensure_libusbk_installer(override: str | Path | None = None, *, for_scan: bool = False) -> Path:
    """Scan accepts the machine installation or an explicitly pinned development build."""
    if override is not None and not for_scan:
        return _explicit_installer(override)
    installed = _machine_installer()
    if installed is not None:
        return installed
    if for_scan:
        if override is None or getattr(sys, "frozen", False):
            raise WindowsClaimUnavailableError(f"Install the signed {INSTALLER_NAME} package before scanning.")
        return _ensure_pinned_asset(Path(override), INSTALLER_NAME, _SOURCE_HELPER_SIZE, _SOURCE_HELPER_SHA256)

    found = default_libusbk_installer_path()
    if found is not None:
        return found

    try:
        return _download_installer_from_manifest()
    except WindowsClaimUnavailableError:
        raise
    except Exception as exc:
        raise WindowsClaimUnavailableError(
            "libusbK claim helper not available locally and remote download failed. "
            f"Set {LIBUSBK_INSTALLER_ENV} or pass windows_installer_path= to SensorHub. "
            f"Underlying error: {exc}"
        ) from exc


def ensure_libusbk_source_archive(path: Path) -> Path:
    """Prepare the matching Source.zip for development builds and offline notices."""
    return _ensure_pinned_asset(path, "Source.zip", _SOURCE_ARCHIVE_SIZE, _SOURCE_ARCHIVE_SHA256)


def _ensure_pinned_asset(path: Path, name: str, size: int, sha256: str) -> Path:
    path = path.absolute()
    if path.name != name or path.is_symlink():
        raise WindowsClaimUnavailableError(f"Expected a regular file named {name} at {path}.")
    try:
        if path.exists():
            if not path.is_file() or path.stat().st_size != size or _sha256_file(path) != sha256:
                raise WindowsClaimUnavailableError(f"{name} checksum failed. Remove {path} and retry.")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            _download_file_verified(f"{_SOURCE_ASSETS_URL}/{name}", path, sha256, size)
    except (OSError, HTTPException) as exc:
        raise WindowsClaimUnavailableError(f"Failed to prepare {name} at {path}: {exc}. Retry when online.") from exc
    return path


def _find_cached_installer() -> Path | None:
    cache_dir = libusbk_installer_cache_dir()
    path = cache_dir / INSTALLER_NAME
    if path.is_file() and path.stat().st_size and _read_hash_sidecar(path) == _sha256_file(path):
        return path
    return None


def _manifest_url() -> str:
    return os.environ.get(MANIFEST_URL_ENV) or DEFAULT_SDK_ASSETS_MANIFEST_URL


def _download_installer_from_manifest() -> Path:
    """Fetch manifest.json, download the libusbK artifact, verify SHA-256, write cache."""
    url = _manifest_url()
    logger.info("Fetching SDK assets manifest from %s", url)
    try:
        payload = _http_get_bytes(url)
    except urllib.error.URLError as exc:
        raise WindowsClaimUnavailableError(f"Failed to download SDK assets manifest from {url}: {exc}") from exc

    try:
        manifest: dict[str, Any] = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise WindowsClaimUnavailableError(f"SDK assets manifest at {url} is not valid JSON: {exc}") from exc

    artifact = _select_libusbk_artifact(manifest)
    artifact_url = str(artifact["url"])
    if not artifact_url.startswith("https://"):
        raise WindowsClaimUnavailableError("The libusbK installer URL must use HTTPS.")
    expected_hash = str(artifact["sha256"]).strip().lower()
    if len(expected_hash) != 64 or any(c not in "0123456789abcdef" for c in expected_hash):
        raise WindowsClaimUnavailableError(
            f"Invalid sha256 in manifest for artifact {LIBUSBK_ARTIFACT_ID!r}: {artifact.get('sha256')!r}"
        )

    cache_dir = libusbk_installer_cache_dir()
    cache_dir.mkdir(parents=True, exist_ok=True)
    dest = cache_dir / INSTALLER_NAME

    logger.info("Downloading libusbK installer %s → %s", artifact_url, dest)
    try:
        _download_file_verified(artifact_url, dest, expected_hash)
    except urllib.error.URLError as exc:
        raise WindowsClaimUnavailableError(f"Failed to download libusbK installer from {artifact_url}: {exc}") from exc

    _write_hash_sidecar(dest, expected_hash)
    logger.info("Cached libusbK installer at %s (sha256=%s)", dest, expected_hash)
    return dest


def _select_libusbk_artifact(manifest: dict[str, Any]) -> dict[str, Any]:
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, list):
        raise WindowsClaimUnavailableError("SDK assets manifest is missing an 'artifacts' array.")

    for item in artifacts:
        if not isinstance(item, dict):
            continue
        if item.get("id") != LIBUSBK_ARTIFACT_ID:
            continue
        platform = str(item.get("platform", "")).lower()
        if platform and platform != "windows":
            continue
        if item.get("name", INSTALLER_NAME) != INSTALLER_NAME:
            raise WindowsClaimUnavailableError(f"Expected {INSTALLER_NAME} for {LIBUSBK_ARTIFACT_ID}.")
        if not item.get("url") or not item.get("sha256"):
            raise WindowsClaimUnavailableError(f"Manifest artifact {LIBUSBK_ARTIFACT_ID!r} is missing url or sha256.")
        return item

    raise WindowsClaimUnavailableError(
        f"SDK assets manifest does not include artifact id {LIBUSBK_ARTIFACT_ID!r} for platform 'windows'."
    )


def _http_get_bytes(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(request, timeout=_DOWNLOAD_TIMEOUT_S) as response:
        return cast(bytes, response.read())


def _download_file_verified(url: str, dest: Path, expected_sha256: str, expected_size: int | None = None) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with tempfile.TemporaryDirectory(dir=dest.parent) as staging:
        partial = Path(staging) / dest.name
        with (
            urllib.request.urlopen(request, timeout=_DOWNLOAD_TIMEOUT_S) as response,
            partial.open("wb") as handle,
        ):
            if expected_size is not None and not response.geturl().startswith("https://"):
                raise WindowsClaimUnavailableError(f"{dest.name} download requires HTTPS.")
            while chunk := response.read(256 * 1024):
                if expected_size is not None and handle.tell() + len(chunk) > expected_size:
                    raise WindowsClaimUnavailableError(f"{dest.name} download exceeds expected size.")
                handle.write(chunk)
        if expected_size is not None and partial.stat().st_size != expected_size:
            raise WindowsClaimUnavailableError(f"{dest.name} download size mismatch.")
        actual = _sha256_file(partial)
        if actual != expected_sha256.lower():
            raise WindowsClaimUnavailableError(
                f"{dest.name} hash mismatch after download: expected {expected_sha256}, got {actual}"
            )
        partial.replace(dest)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(256 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _hash_sidecar_path(installer_path: Path) -> Path:
    return Path(f"{installer_path}.sha256")


def _read_hash_sidecar(installer_path: Path) -> str | None:
    sidecar = _hash_sidecar_path(installer_path)
    if not sidecar.is_file():
        return None
    text = sidecar.read_text(encoding="utf-8").strip().lower()
    return text or None


def _write_hash_sidecar(installer_path: Path, sha256: str) -> None:
    _hash_sidecar_path(installer_path).write_text(f"{sha256.lower()}\n", encoding="utf-8")
