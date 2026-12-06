"""GitHub Releases self-updater for Ozon Notifier."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import requests

APP_VERSION = "1.3.0"
GITHUB_REPO = "Mewokz/Ozon-Notifier"
LATEST_RELEASE_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_PAGE_URL = f"https://github.com/{GITHUB_REPO}/releases"


def parse_version(tag: str) -> tuple[int, ...]:
    """Parse tag like 'v1.1.0' into a comparable integer tuple (1, 1, 0)."""
    nums = [int(x) for x in re.findall(r"\d+", str(tag or ""))]
    return tuple(nums) if nums else (0,)


def is_newer_version(latest_tag: str, current_version: str = APP_VERSION) -> bool:
    """Return True if latest_tag is strictly newer than current_version."""
    latest = parse_version(latest_tag)
    current = parse_version(current_version)
    max_len = max(len(latest), len(current))
    latest_padded = latest + (0,) * (max_len - len(latest))
    current_padded = current + (0,) * (max_len - len(current))
    return latest_padded > current_padded


def check_github_update(current_version: str = APP_VERSION) -> dict[str, Any]:
    """Query GitHub Releases API for the latest release metadata."""
    try:
        resp = requests.get(
            LATEST_RELEASE_API,
            headers={"Accept": "application/vnd.github+json", "User-Agent": f"OzonNotifier/{current_version}"},
            timeout=10,
        )
        if not resp.ok:
            return {
                "ok": False,
                "has_update": False,
                "error": f"GitHub API вернул HTTP {resp.status_code}",
            }
        data = resp.json()
        tag = str(data.get("tag_name") or "").strip()
        if not tag:
            return {"ok": False, "has_update": False, "error": "У релиза не указан тег версии."}

        exe_url = ""
        exe_name = ""
        for asset in data.get("assets") or []:
            name = str(asset.get("name") or "")
            if name.lower().endswith(".exe"):
                exe_url = str(asset.get("browser_download_url") or "")
                exe_name = name
                break

        return {
            "ok": True,
            "has_update": is_newer_version(tag, current_version),
            "current_version": current_version,
            "latest_version": tag.lstrip("vV"),
            "tag_name": tag,
            "release_name": str(data.get("name") or tag),
            "release_notes": str(data.get("body") or "").strip(),
            "release_url": str(data.get("html_url") or RELEASES_PAGE_URL),
            "exe_download_url": exe_url,
            "exe_name": exe_name,
            "is_frozen": bool(getattr(sys, "frozen", False)),
        }
    except Exception as exc:
        return {"ok": False, "has_update": False, "error": f"Ошибка проверки обновлений: {exc}"}


def download_and_launch_updater(download_url: str) -> tuple[bool, str]:
    """Download new .exe next to current executable and spawn a silent swap script."""
    if not getattr(sys, "frozen", False):
        return False, "Автозамена файла работает только в .exe-версии."
    if not download_url:
        return False, "В релизе не найден файл .exe для скачивания."

    current_exe = Path(sys.executable).resolve()
    new_exe = current_exe.with_suffix(".exe.new")
    bat_path = current_exe.parent / "_apply_ozon_update.bat"

    try:
        with requests.get(download_url, stream=True, timeout=120) as resp:
            if not resp.ok:
                return False, f"Ошибка скачивания обновления: HTTP {resp.status_code}"
            with new_exe.open("wb") as f:
                for chunk in resp.iter_content(chunk_size=1024 * 128):
                    if chunk:
                        f.write(chunk)

        if not new_exe.exists() or new_exe.stat().st_size < 1_000_000:
            return False, "Скачанный файл обновления повреждён или слишком мал."

        bat_script = (
            "@echo off\r\n"
            "ping -n 3 127.0.0.1 >nul\r\n"
            f'move /y "{new_exe}" "{current_exe}" >nul\r\n'
            f'if errorlevel 1 (\r\n'
            f'    ping -n 3 127.0.0.1 >nul\r\n'
            f'    move /y "{new_exe}" "{current_exe}" >nul\r\n'
            f')\r\n'
            f'start "" "{current_exe}"\r\n'
            'del "%~f0"\r\n'
        )
        bat_path.write_bytes(bat_script.encode("mbcs", errors="replace"))

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.Popen(
            ["cmd", "/c", str(bat_path)],
            cwd=str(current_exe.parent),
            creationflags=creationflags,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return True, "Обновление скачано. Перезапускаю Ozon Notifier..."
    except Exception as exc:
        try:
            if new_exe.exists():
                new_exe.unlink()
        except Exception:
            pass
        return False, f"Не удалось установить обновление: {exc}"
