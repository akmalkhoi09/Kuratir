from __future__ import annotations

import json
import os
import platform
import re
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from sortir_foto.config import open_in_file_manager

GITHUB_REPO = "akmalkhoi09/Kuratir"
LATEST_RELEASE_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_PAGE_URL = f"https://github.com/{GITHUB_REPO}/releases/latest"

_CHUNK_SIZE = 65536
_VERSION_RE = re.compile(r"^[vV]?(\d+(?:\.\d+)*)")


@dataclass(frozen=True)
class UpdateInfo:
    current_version: str
    latest_version: str
    is_newer: bool
    html_url: str
    asset_name: str | None
    asset_url: str | None
    asset_size: int
    release_notes: str = ""


def parse_version(text: str) -> tuple[int, ...]:
    match = _VERSION_RE.match(text.strip())
    if not match:
        return ()
    return tuple(int(part) for part in match.group(1).split("."))


def is_newer_version(current: str, latest: str) -> bool:
    cur = parse_version(current)
    lat = parse_version(latest)
    if not cur or not lat:
        return False
    width = max(len(cur), len(lat))
    cur_pad = cur + (0,) * (width - len(cur))
    lat_pad = lat + (0,) * (width - len(lat))
    return lat_pad > cur_pad


def is_trusted_github_url(url: str) -> bool:
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    return (
        host in ("github.com", "githubusercontent.com")
        or host.endswith(".github.com")
        or host.endswith(".githubusercontent.com")
    )


def select_release_asset(
    assets: list[dict[str, object]],
    plat: str | None = None,
    arch: str | None = None,
) -> tuple[str | None, str | None, int]:
    target_plat = plat or sys.platform
    machine = (arch or platform.machine()).lower()

    candidates: list[tuple[str, str, int]] = []
    for item in assets:
        if not isinstance(item, dict):
            continue
        raw_name = item.get("name")
        raw_url = item.get("browser_download_url")
        if not isinstance(raw_name, str) or not isinstance(raw_url, str):
            continue
        safe_name = Path(raw_name).name
        if safe_name in ("", ".", ".."):
            continue
        if not is_trusted_github_url(raw_url):
            continue
        raw_size = item.get("size")
        size = int(raw_size) if isinstance(raw_size, (int, float)) and raw_size >= 0 else 0
        candidates.append((safe_name, raw_url, size))

    if target_plat == "win32":
        exes = [c for c in candidates if c[0].lower().endswith(".exe")]
        setups = [c for c in exes if "setup" in c[0].lower()]
        picked = setups[0] if setups else (exes[0] if exes else None)
    elif target_plat == "darwin":
        dmgs = [c for c in candidates if c[0].lower().endswith(".dmg")]
        if machine in ("arm64", "aarch64"):
            matched = [c for c in dmgs if "arm64" in c[0].lower()]
        else:
            matched = [c for c in dmgs if "x86_64" in c[0].lower() or "intel" in c[0].lower()]
        picked = matched[0] if matched else (dmgs[0] if dmgs else None)
    else:
        debs = [c for c in candidates if c[0].lower().endswith(".deb")]
        appimages = [c for c in candidates if c[0].lower().endswith(".appimage")]
        picked = debs[0] if debs else (appimages[0] if appimages else None)

    return picked if picked is not None else (None, None, 0)


def check_for_update(
    current_version: str,
    api_url: str = LATEST_RELEASE_API,
    timeout: float = 8.0,
    plat: str | None = None,
    arch: str | None = None,
) -> UpdateInfo:
    req = urllib.request.Request(
        api_url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"Kuratir/{current_version}",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    tag_name = str(data.get("tag_name") or "").strip()
    latest_version = tag_name.lstrip("vV") or current_version
    raw_html = str(data.get("html_url") or "")
    html_url = raw_html if is_trusted_github_url(raw_html) else RELEASES_PAGE_URL
    raw_assets = data.get("assets")
    assets = raw_assets if isinstance(raw_assets, list) else []
    asset_name, asset_url, asset_size = select_release_asset(assets, plat=plat, arch=arch)
    notes = str(data.get("body") or "").strip()

    return UpdateInfo(
        current_version=current_version,
        latest_version=latest_version,
        is_newer=is_newer_version(current_version, latest_version),
        html_url=html_url,
        asset_name=asset_name,
        asset_url=asset_url,
        asset_size=asset_size,
        release_notes=notes,
    )


def _default_download_dir(plat: str | None = None) -> Path:
    target_plat = plat or sys.platform
    if target_plat != "win32":
        downloads = Path.home() / "Downloads"
        if downloads.is_dir():
            return downloads
    return Path(tempfile.gettempdir()) / "KuratirUpdate"


def download_update_asset(
    url: str,
    filename: str,
    dest_dir: Path | None = None,
    on_progress: Callable[[int, int], None] | None = None,
    timeout: float = 30.0,
) -> Path:
    if not is_trusted_github_url(url):
        raise ValueError(f"URL unduhan tidak dipercaya: {url}")

    safe_name = Path(filename).name
    if safe_name in ("", ".", ".."):
        raise ValueError(f"Nama file pembaruan tidak valid: {filename}")

    target_dir = Path(dest_dir) if dest_dir is not None else _default_download_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    dst = target_dir / safe_name
    part = target_dir / f".{safe_name}.part"

    req = urllib.request.Request(url, headers={"User-Agent": "Kuratir-Updater"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            final_url = resp.geturl()
            if not is_trusted_github_url(final_url):
                raise ValueError(f"Redirect URL tidak dipercaya: {final_url}")
            header_len = resp.headers.get("Content-Length")
            total = int(header_len) if header_len and header_len.isdigit() else 0
            downloaded = 0
            with part.open("wb") as handle:
                while True:
                    chunk = resp.read(_CHUNK_SIZE)
                    if not chunk:
                        break
                    handle.write(chunk)
                    downloaded += len(chunk)
                    if on_progress is not None:
                        on_progress(downloaded, total)
        os.replace(part, dst)
        return dst
    except Exception:
        if part.exists():
            try:
                part.unlink()
            except OSError:
                pass
        raise


def launch_installer(installer_path: Path, plat: str | None = None) -> bool:
    """Open downloaded installer; returns True when the caller should exit (Windows setup)."""
    target_plat = plat or sys.platform
    path = Path(installer_path)
    if target_plat == "win32":
        subprocess.Popen([str(path)])
        return True
    if target_plat == "darwin":
        subprocess.Popen(["open", str(path)])
        return False
    if path.suffix.lower() == ".appimage":
        os.chmod(path, 0o755)
        open_in_file_manager(path.parent, platform=target_plat)
        return False
    subprocess.Popen(["xdg-open", str(path)])
    return False
