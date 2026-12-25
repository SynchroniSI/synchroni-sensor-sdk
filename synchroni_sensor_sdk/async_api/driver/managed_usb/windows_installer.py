"""Find the SDK libusbK helper for Windows claims and approved scans."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import shutil
import sys
import urllib.error
import urllib.request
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


def ensure_libusbk_installer(override: str | Path | None = None, *, machine_only: bool = False) -> Path:
    """Resolve one helper. Scan requires the machine installation."""
    if override is not None and not machine_only:
        return _explicit_installer(override)
    installed = _machine_installer()
    if installed is not None:
        return installed
    if machine_only:
        raise WindowsClaimUnavailableError(f"Install the signed {INSTALLER_NAME} package before scanning.")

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


def _download_file_verified(url: str, dest: Path, expected_sha256: str) -> None:
    partial = dest.with_name(f"{dest.name}.partial")
    if partial.exists():
        partial.unlink()
    request = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    digest = hashlib.sha256()
    try:
        with (
            urllib.request.urlopen(request, timeout=_DOWNLOAD_TIMEOUT_S) as response,
            partial.open("wb") as handle,
        ):
            while True:
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
                handle.write(chunk)
        actual = digest.hexdigest().lower()
        if actual != expected_sha256.lower():
            raise WindowsClaimUnavailableError(
                f"libusbK installer hash mismatch after download: expected {expected_sha256}, got {actual}"
            )
        partial.replace(dest)
    except Exception:
        if partial.exists():
            with contextlib.suppress(OSError):
                partial.unlink()
        raise


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(256 * 1024)
            if not chunk:
                break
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
