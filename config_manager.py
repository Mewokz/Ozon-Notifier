"""Configuration, persistent state, and Windows autostart helpers for Ozon TG Notifier."""

from __future__ import annotations

import json
import os
import sys
import winreg
from pathlib import Path
from typing import Any

if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).resolve().parent
else:
    APP_DIR = Path(__file__).resolve().parent
SETTINGS_FILE = APP_DIR / "settings.json"
STATE_FILE = APP_DIR / "state.json"
BROWSER_PROFILE_DIR = APP_DIR / "browser_profile"
BROWSER_BIN_DIR = APP_DIR / "browser_bin"
ANTIGRAVITY_TG_CONFIG = Path.home() / ".gemini" / "config" / "plugins" / "telegram" / "config.json"

AUTOSTART_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_VALUE_NAME = "OzonNotifier"

DEFAULT_SETTINGS: dict[str, Any] = {
    "check_interval_minutes": 15,
    "auto_check_enabled": True,
    "cdp_port": 9229,
    "close_browser_after_check": True,
    "minimize_to_tray": True,
    "excluded_addresses": [],
    "bot_token": "",
    "chat_id": "",
}

DEFAULT_STATE: dict[str, Any] = {
    "notified_keys": {},
    "last_check": "",
    "last_status": "Инициализация",
    "items": [],
}


def load_json(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    """Load JSON dictionary merged with default keys."""
    result = dict(default)
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                result.update(loaded)
        except Exception:
            pass
    return result


def save_json(path: Path, data: dict[str, Any]) -> None:
    """Persist dictionary cleanly as formatted UTF-8 JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def load_settings() -> dict[str, Any]:
    """Load application settings with defaults."""
    return load_json(SETTINGS_FILE, DEFAULT_SETTINGS)


def save_settings(settings: dict[str, Any]) -> None:
    """Save application settings without altering fallback behavior."""
    save_json(SETTINGS_FILE, settings)


def load_state() -> dict[str, Any]:
    """Load persisted tracked order items and sent notification keys."""
    return load_json(STATE_FILE, DEFAULT_STATE)


def save_state(state: dict[str, Any]) -> None:
    """Persist tracked order items and sent notification keys."""
    save_json(STATE_FILE, state)


def get_telegram_credentials(settings: dict[str, Any] | None = None) -> tuple[str, str]:
    """Return (bot_token, chat_id) from local settings or Antigravity Telegram config."""
    cfg = settings if settings is not None else load_settings()
    token = str(cfg.get("bot_token") or "").strip()
    chat_id = str(cfg.get("chat_id") or "").strip()

    if (not token or not chat_id) and ANTIGRAVITY_TG_CONFIG.exists():
        try:
            ag_data = json.loads(ANTIGRAVITY_TG_CONFIG.read_text(encoding="utf-8"))
            if not token:
                token = str(ag_data.get("bot_token") or "").strip()
            if not chat_id:
                chat_id = str(ag_data.get("chat_id") or "").strip()
        except Exception:
            pass

    return token, chat_id


def is_autostart_enabled() -> bool:
    """Check whether Windows HKCU Run entry is configured."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, AUTOSTART_VALUE_NAME)
            low = str(val).lower()
            return bool(val and ("ozon" in low))
    except OSError:
        return False


def set_autostart(enabled: bool) -> tuple[bool, str]:
    """Enable or disable silent Windows autostart via HKCU Run registry key."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, AUTOSTART_REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                if getattr(sys, "frozen", False):
                    cmd = f'"{sys.executable}" --minimized'
                else:
                    vbs_path = APP_DIR / "run_silent.vbs"
                    wscript = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "wscript.exe")
                    cmd = f'"{wscript}" "{vbs_path}"'
                winreg.SetValueEx(key, AUTOSTART_VALUE_NAME, 0, winreg.REG_SZ, cmd)
            else:
                for name in (AUTOSTART_VALUE_NAME, "OzonTelegramNotifier"):
                    try:
                        winreg.DeleteValue(key, name)
                    except FileNotFoundError:
                        pass
        return True, "OK"
    except OSError as exc:
        return False, str(exc)
