"""Build a clean, portable ZIP archive for sharing Ozon Notifier."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
OUT_ZIP = BASE_DIR / "OzonNotifier_Для_Друга.zip"
EXE_PATH = BASE_DIR / "dist" / "Ozon Notifier.exe"

CODE_AND_DOC_FILES = [
    "app.py",
    "config_manager.py",
    "ozon_checker.py",
    "telegram_client.py",
    "updater.py",
    "test_checker.py",
    "requirements.txt",
    "run_notifier.bat",
    "run_silent.vbs",
    "README.md",
]

CLEAN_SETTINGS = {
    "bot_token": "",
    "chat_id": "",
    "check_interval_minutes": 15,
    "auto_check_enabled": True,
    "minimize_to_tray": True,
    "close_browser_after_check": True,
    "cdp_port": 9229,
    "excluded_addresses": [],
}

CLEAN_STATE = {
    "last_check": "",
    "last_status": "",
    "items": [],
    "notified_keys": {},
}


def build_zip() -> Path:
    with zipfile.ZipFile(OUT_ZIP, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        if EXE_PATH.exists():
            zf.write(EXE_PATH, arcname="Ozon Notifier/Ozon Notifier.exe")
            zf.write(BASE_DIR / "README.md", arcname="Ozon Notifier/README.md")
        else:
            for rel_name in CODE_AND_DOC_FILES:
                src = BASE_DIR / rel_name
                if not src.exists():
                    raise FileNotFoundError(f"Missing required file for archive: {src}")
                zf.write(src, arcname=f"Ozon Notifier/{rel_name}")

        zf.writestr(
            "Ozon Notifier/settings.json",
            json.dumps(CLEAN_SETTINGS, ensure_ascii=False, indent=2) + "\n",
        )
        zf.writestr(
            "Ozon Notifier/state.json",
            json.dumps(CLEAN_STATE, ensure_ascii=False, indent=2) + "\n",
        )
    return OUT_ZIP


if __name__ == "__main__":
    out = build_zip()
    print(f"ZIP_CREATED: {out}")
    with zipfile.ZipFile(out, "r") as zf:
        for info in zf.infolist():
            print(f"  {info.filename} ({info.file_size} bytes)")
