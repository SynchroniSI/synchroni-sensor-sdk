import hashlib
import json
from io import BytesIO
from unittest.mock import Mock
from urllib.response import addinfourl

import pytest

from synchroni_sensor_sdk import ensure_libusbk_source_archive
from synchroni_sensor_sdk.async_api.driver.managed_usb import windows_installer as wi
from synchroni_sensor_sdk.core.exceptions import WindowsClaimUnavailableError as Unavailable

BODY = b"pinned"
DIGEST = hashlib.sha256(BODY).hexdigest()


@pytest.fixture
def helper(tmp_path, monkeypatch):
    monkeypatch.setattr(wi, "libusbk_installer_cache_dir", lambda: tmp_path)
    monkeypatch.delenv(wi.LIBUSBK_INSTALLER_ENV, raising=False)
    monkeypatch.setattr(wi, "_machine_installer", lambda: None)
    monkeypatch.setattr("urllib.request.urlopen", Mock(side_effect=[]))
    for pin in ("_SOURCE_HELPER", "_SOURCE_ARCHIVE"):
        monkeypatch.setattr(wi, pin + "_SIZE", len(BODY))
        monkeypatch.setattr(wi, pin + "_SHA256", DIGEST)
    return tmp_path / wi.INSTALLER_NAME


def test_manual_claim_replaces_corrupt_cache_then_works_offline(helper, monkeypatch):
    helper.write_bytes(b"corrupt")
    helper.with_suffix(".exe.sha256").write_text(DIGEST)
    artifact = {"id": wi.LIBUSBK_ARTIFACT_ID, "url": "https://test/helper.exe", "sha256": DIGEST}
    monkeypatch.setattr(wi, "_http_get_bytes", lambda _url: json.dumps({"artifacts": [artifact]}).encode())
    monkeypatch.setattr("urllib.request.urlopen", Mock(side_effect=[BytesIO(BODY)]))
    assert wi.ensure_libusbk_installer().read_bytes() == BODY
    assert wi.ensure_libusbk_installer() == helper
    wi.clear_libusbk_installer_cache()
    assert not helper.parent.exists()


def test_manual_and_scan_override_rules(helper, monkeypatch):
    legacy = helper.parent / "winusb-installer.exe"
    legacy.write_bytes(BODY)
    helper.write_bytes(BODY)
    assert wi.default_libusbk_installer_path() is None
    for path in (legacy, helper.parent / "missing" / wi.INSTALLER_NAME):
        with pytest.raises(Unavailable):
            wi.ensure_libusbk_installer(path)
    with pytest.raises(Unavailable, match="libusbk-installer"):
        wi._select_libusbk_artifact({"artifacts": [{"id": "winusb-installer", "url": "https://old", "sha256": DIGEST}]})
    monkeypatch.setenv(wi.LIBUSBK_INSTALLER_ENV, str(helper))
    with pytest.raises(Unavailable):
        wi.ensure_libusbk_installer(for_scan=True)
    monkeypatch.setattr(wi.sys, "frozen", True, raising=False)
    with pytest.raises(Unavailable):
        wi.ensure_libusbk_installer(helper, for_scan=True)
    monkeypatch.setattr(wi, "_machine_installer", lambda: helper)
    assert wi.ensure_libusbk_installer(for_scan=True) == helper


@pytest.mark.parametrize("archive", [True, False])
def test_pinned_asset_retry_and_offline_use(helper, monkeypatch, archive):
    path = helper.parent / "build" / ("Source.zip" if archive else wi.INSTALLER_NAME)

    def prepare():
        return ensure_libusbk_source_archive(path) if archive else wi.ensure_libusbk_installer(path, for_scan=True)

    payloads = (b"short", b"longer!", b"forged", BODY)
    network = Mock(side_effect=[addinfourl(BytesIO(data), {}, "https://cdn.test/asset") for data in payloads])
    monkeypatch.setattr("urllib.request.urlopen", network)
    for error in ("size", "size", "hash"):
        with pytest.raises(Unavailable, match=error):
            prepare()
        assert not list(path.parent.iterdir())
    assert prepare().read_bytes() == BODY
    assert network.call_args.args[0].full_url == f"{wi._SOURCE_ASSETS_URL}/{path.name}"  # noqa: SLF001
    assert prepare() == path
    path.write_bytes(b"forged")
    with pytest.raises(Unavailable, match="checksum"):
        prepare()
    assert network.call_count == 4
