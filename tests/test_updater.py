from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import pytest

from sortir_foto.updater import (
    RELEASES_PAGE_URL,
    check_for_update,
    download_update_asset,
    is_newer_version,
    is_trusted_github_url,
    launch_installer,
    parse_version,
    select_release_asset,
)


class _FakeHTTPResponse:
    def __init__(self, body: bytes, final_url: str, headers: dict[str, str] | None = None) -> None:
        self._buf = BytesIO(body)
        self._final_url = final_url
        self.headers = headers or {"Content-Length": str(len(body))}

    def read(self, size: int = -1) -> bytes:
        return self._buf.read(size)

    def geturl(self) -> str:
        return self._final_url

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, *_args: object) -> None:
        pass


def test_parse_and_compare_versions():
    assert parse_version("v1.0.1") == (1, 0, 1)
    assert parse_version("1.2") == (1, 2)
    assert parse_version("V2.10.3") == (2, 10, 3)
    assert parse_version("invalid") == ()

    assert is_newer_version("1.0.1", "v1.0.2") is True
    assert is_newer_version("1.0.1", "v1.1.0") is True
    assert is_newer_version("1.0", "1.0.1") is True
    assert is_newer_version("1.0.1", "v1.0.1") is False
    assert is_newer_version("1.2.0", "v1.1.9") is False
    assert is_newer_version("1.0.1", "bad") is False


def test_trusted_github_url_validation():
    assert is_trusted_github_url("https://github.com/akmalkhoi09/Kuratir/releases/download/v1.0.2/KuratirSetup.exe")
    assert is_trusted_github_url("https://objects.githubusercontent.com/releases/file.exe")
    assert is_trusted_github_url("http://github.com/akmalkhoi09/Kuratir") is False
    assert is_trusted_github_url("https://evil-github.com/file.exe") is False
    assert is_trusted_github_url("https://example.com/KuratirSetup.exe") is False


def test_select_release_asset_per_os_and_safety():
    assets = [
        {"name": "KuratirSetup-1.2.0.exe", "browser_download_url": "https://github.com/akmalkhoi09/Kuratir/releases/download/v1.2.0/KuratirSetup-1.2.0.exe", "size": 1000},
        {"name": "Kuratir-1.2.0-macOS-arm64.dmg", "browser_download_url": "https://github.com/akmalkhoi09/Kuratir/releases/download/v1.2.0/Kuratir-1.2.0-macOS-arm64.dmg", "size": 2000},
        {"name": "Kuratir-1.2.0-macOS-x86_64.dmg", "browser_download_url": "https://github.com/akmalkhoi09/Kuratir/releases/download/v1.2.0/Kuratir-1.2.0-macOS-x86_64.dmg", "size": 2100},
        {"name": "kuratir_1.2.0_amd64.deb", "browser_download_url": "https://github.com/akmalkhoi09/Kuratir/releases/download/v1.2.0/kuratir_1.2.0_amd64.deb", "size": 3000},
        {"name": "Kuratir-1.2.0-x86_64.AppImage", "browser_download_url": "https://github.com/akmalkhoi09/Kuratir/releases/download/v1.2.0/Kuratir-1.2.0-x86_64.AppImage", "size": 4000},
        {"name": "../evil.exe", "browser_download_url": "https://evil.example/evil.exe", "size": 9},
    ]
    assert select_release_asset(assets, plat="win32")[0] == "KuratirSetup-1.2.0.exe"
    assert select_release_asset(assets, plat="darwin", arch="arm64")[0] == "Kuratir-1.2.0-macOS-arm64.dmg"
    assert select_release_asset(assets, plat="darwin", arch="x86_64")[0] == "Kuratir-1.2.0-macOS-x86_64.dmg"
    assert select_release_asset(assets, plat="linux")[0] == "kuratir_1.2.0_amd64.deb"

    only_untrusted = [{"name": "KuratirSetup-2.0.0.exe", "browser_download_url": "https://evil.example/a.exe", "size": 5}]
    assert select_release_asset(only_untrusted, plat="win32") == (None, None, 0)


def test_check_for_update_parses_release_and_sanitizes_html_url():
    payload = json.dumps({
        "tag_name": "v1.2.0",
        "html_url": "https://evil.example/fake",
        "body": "Perbaikan UI",
        "assets": [
            {
                "name": "KuratirSetup-1.2.0.exe",
                "browser_download_url": "https://github.com/akmalkhoi09/Kuratir/releases/download/v1.2.0/KuratirSetup-1.2.0.exe",
                "size": 12345,
            }
        ],
    }).encode("utf-8")

    with patch("sortir_foto.updater.urllib.request.urlopen", return_value=_FakeHTTPResponse(payload, "https://api.github.com/repos/akmalkhoi09/Kuratir/releases/latest")):
        info = check_for_update("1.0.1", plat="win32")

    assert info.is_newer is True
    assert info.latest_version == "1.2.0"
    assert info.html_url == RELEASES_PAGE_URL
    assert info.asset_name == "KuratirSetup-1.2.0.exe"
    assert info.asset_size == 12345


def test_download_update_asset_streams_and_rejects_untrusted_redirects(tmp_path: Path):
    data = b"kuratir-installer-bytes" * 10
    progress_calls: list[tuple[int, int]] = []
    url = "https://github.com/akmalkhoi09/Kuratir/releases/download/v1.2.0/KuratirSetup-1.2.0.exe"
    cdn_url = "https://objects.githubusercontent.com/github-production-release-asset/123"

    with patch("sortir_foto.updater.urllib.request.urlopen", return_value=_FakeHTTPResponse(data, cdn_url)):
        out = download_update_asset(url, "KuratirSetup-1.2.0.exe", dest_dir=tmp_path, on_progress=lambda d, t: progress_calls.append((d, t)))
    assert out == tmp_path / "KuratirSetup-1.2.0.exe"
    assert out.read_bytes() == data
    assert not (tmp_path / ".KuratirSetup-1.2.0.exe.part").exists()
    assert progress_calls[-1] == (len(data), len(data))

    with pytest.raises(ValueError):
        download_update_asset("https://evil.example/setup.exe", "setup.exe", dest_dir=tmp_path)

    with patch("sortir_foto.updater.urllib.request.urlopen", return_value=_FakeHTTPResponse(data, "https://evil.example/redirect.exe")):
        with pytest.raises(ValueError):
            download_update_asset(url, "bad.exe", dest_dir=tmp_path)
    assert not (tmp_path / "bad.exe").exists()
    assert not (tmp_path / ".bad.exe.part").exists()


def test_launch_installer_dispatches_per_platform(tmp_path: Path, monkeypatch):
    calls: list[object] = []
    monkeypatch.setattr("sortir_foto.updater.subprocess.Popen", lambda cmd: calls.append(("popen", cmd)))
    monkeypatch.setattr("sortir_foto.updater.open_in_file_manager", lambda p, platform=None: calls.append(("fm", p, platform)))
    monkeypatch.setattr("sortir_foto.updater.os.chmod", lambda p, m: calls.append(("chmod", p, m)))

    exe = tmp_path / "KuratirSetup.exe"
    dmg = tmp_path / "Kuratir.dmg"
    deb = tmp_path / "kuratir.deb"
    appimage = tmp_path / "Kuratir.AppImage"
    for f in (exe, dmg, deb, appimage):
        f.write_bytes(b"bin")

    assert launch_installer(exe, plat="win32") is True
    assert launch_installer(dmg, plat="darwin") is False
    assert launch_installer(deb, plat="linux") is False
    assert launch_installer(appimage, plat="linux") is False
    assert calls == [
        ("popen", [str(exe)]),
        ("popen", ["open", str(dmg)]),
        ("popen", ["xdg-open", str(deb)]),
        ("chmod", appimage, 0o755),
        ("fm", tmp_path, "linux"),
    ]
