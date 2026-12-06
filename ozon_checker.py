"""Local Chrome CDP Ozon checker and pure-Python order parser (strictly read-only)."""

from __future__ import annotations

import asyncio
import ctypes
import json
import os
import re
import subprocess
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

import aiohttp
import requests

from config_manager import BROWSER_BIN_DIR

OZON_ORDERS_URL = "https://www.ozon.ru/my/orderlist/"

CHALLENGE_MARKERS = (
    "antibot",
    "доступ ограничен",
    "подтвердите, что вы не бот",
    "проверяем, что вы не робот",
    "вы не робот",
    "cloudflare",
    "captcha",
)

AUTH_MARKERS = (
    "войдите или зарегистрируйтесь",
    "войти по номеру телефона",
    "вход в аккаунт",
    "войдите, чтобы",
)

READY_STATUS_MARKERS = (
    "ожидает в пункте выдачи",
    "ожидает в пвз",
    "ожидает получения",
    "готов к выдаче",
    "готово к выдаче",
    "готов к получению",
    "готово к получению",
    "можно забирать",
    "прибыл в пункт выдачи",
    "доставлен в пункт выдачи",
    "доставлено в пункт выдачи",
    "ожидает в постамате",
)

RECEIVED_STATUS_MARKERS = (
    "получен",
    "получено",
    "доставлен",
    "доставлено",
    "вручен",
    "вручено",
)

CANCELLED_STATUS_MARKERS = (
    "отменён",
    "отменен",
    "отменено",
    "возврат",
    "аннулирован",
)

TRANSIT_STATUS_MARKERS = (
    "в пути",
    "в сборке",
    "передаётся в доставку",
    "передается в доставку",
    "передан в доставку",
    "в службе доставки",
    "собирается",
    "ожидает отправки",
    "создан",
    "оформлен",
)

NOISE_LINES = {
    "назад",
    "в корзину",
    "оценить пункт выдачи",
    "оценить пункт",
    "оставить чаевые",
    "связаться с продавцом",
    "отменить заказ",
    "повторить заказ",
    "изменить",
    "получатель",
    "поблагодарите продавца",
    "смотреть все",
    "скрыть",
}


@dataclass
class CheckResult:
    """Structured outcome of a single Ozon check pass."""

    status: str  # OK | AUTH_REQUIRED | CHALLENGE | ERROR
    message: str
    items: list[dict[str, Any]] = field(default_factory=list)


CHROME_FOR_TESTING_API = "https://googlechromelabs.github.io/chrome-for-testing/last-known-good-versions-with-downloads.json"


def find_browser_exe() -> str | None:
    """Locate portable Chromium or any installed Chromium-based browser on Windows."""
    local_app = os.environ.get("LOCALAPPDATA", "")
    program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    program_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")

    candidates = [
        str(BROWSER_BIN_DIR / "chrome-win64" / "chrome.exe"),
        str(BROWSER_BIN_DIR / "chrome.exe"),
        os.path.join(program_files, r"Google\Chrome\Application\chrome.exe"),
        os.path.join(program_files_x86, r"Google\Chrome\Application\chrome.exe"),
        os.path.join(local_app, r"Google\Chrome\Application\chrome.exe"),
        os.path.join(program_files_x86, r"Microsoft\Edge\Application\msedge.exe"),
        os.path.join(program_files, r"Microsoft\Edge\Application\msedge.exe"),
        os.path.join(local_app, r"Microsoft\Edge\Application\msedge.exe"),
        os.path.join(local_app, r"Yandex\YandexBrowser\Application\browser.exe"),
        os.path.join(program_files, r"BraveSoftware\Brave-Browser\Application\brave.exe"),
        os.path.join(local_app, r"BraveSoftware\Brave-Browser\Application\brave.exe"),
        os.path.join(local_app, r"Programs\Opera\opera.exe"),
        os.path.join(local_app, r"Vivaldi\Application\vivaldi.exe"),
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def ensure_portable_browser() -> tuple[str | None, str]:
    """Download portable Google Chrome for Testing into browser_bin/ if no browser exists on the PC."""
    existing = find_browser_exe()
    if existing:
        return existing, "OK"

    zip_path = BROWSER_BIN_DIR / "chrome-win64.zip"
    try:
        BROWSER_BIN_DIR.mkdir(parents=True, exist_ok=True)
        meta = requests.get(CHROME_FOR_TESTING_API, timeout=15)
        if not meta.ok:
            return None, f"Не удалось получить ссылку на портативный Chromium (HTTP {meta.status_code})."
        downloads = meta.json().get("channels", {}).get("Stable", {}).get("downloads", {}).get("chrome", [])
        win64_url = next((d.get("url") for d in downloads if d.get("platform") == "win64"), "")
        if not win64_url:
            return None, "Не найдена сборка win64 в Chrome for Testing."

        with requests.get(win64_url, stream=True, timeout=180) as resp:
            if not resp.ok:
                return None, f"Ошибка загрузки портативного Chromium (HTTP {resp.status_code})."
            with zip_path.open("wb") as f:
                for chunk in resp.iter_content(chunk_size=1024 * 256):
                    if chunk:
                        f.write(chunk)

        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(BROWSER_BIN_DIR)
        try:
            zip_path.unlink()
        except Exception:
            pass

        exe = find_browser_exe()
        if exe:
            return exe, "OK"
        return None, "Портативный Chromium скачан, но chrome.exe не найден."
    except Exception as exc:
        try:
            if zip_path.exists():
                zip_path.unlink()
        except Exception:
            pass
        return None, f"Не удалось скачать портативный браузер: {exc}"


def is_cdp_alive(port: int) -> bool:
    """Return True if Chrome remote debugging HTTP endpoint responds."""
    try:
        resp = requests.get(f"http://127.0.0.1:{port}/json/version", timeout=1.5)
        return resp.ok
    except Exception:
        return False


_HIDDEN_DESKTOP_NAME = "OzonHiddenDesktop"
_HIDDEN_DESKTOP_HANDLE: int = 0
_STARTED_ON_HIDDEN_DESKTOP: bool = False


def _ensure_hidden_desktop() -> bool:
    """Create (or keep open) an isolated invisible Win32 desktop for background browser runs."""
    global _HIDDEN_DESKTOP_HANDLE
    if _HIDDEN_DESKTOP_HANDLE:
        return True
    try:
        user32 = ctypes.windll.user32
        desktop_all = 0x000F01FF
        hdesk = user32.CreateDesktopW(_HIDDEN_DESKTOP_NAME, None, None, 0, desktop_all, None)
        if hdesk:
            _HIDDEN_DESKTOP_HANDLE = int(hdesk)
            return True
    except Exception:
        pass
    return False


def _close_cdp_browser(port: int) -> None:
    """Gracefully close an existing CDP-controlled browser instance."""
    try:
        tabs = requests.get(f"http://127.0.0.1:{port}/json/list", timeout=1.5).json()
        ws_url = next((t.get("webSocketDebuggerUrl") for t in tabs if t.get("webSocketDebuggerUrl")), None)
        if not ws_url:
            return

        async def _close() -> None:
            async with aiohttp.ClientSession() as s:
                async with s.ws_connect(ws_url, timeout=5) as ws:
                    c = _CDPClient(ws)
                    try:
                        await c.call("Browser.close")
                    finally:
                        await c.close()

        asyncio.run(_close())
        time.sleep(1.0)
    except Exception:
        pass


def ensure_browser_running(
    port: int,
    profile_dir: Path,
    interactive: bool = False,
) -> tuple[bool, str, bool]:
    """Ensure dedicated browser instance with CDP is running.

    Returns (ok, error_message, started_new_process).
    When interactive=False, launches Chrome on an isolated hidden Win32 desktop so it never steals focus.
    """
    global _STARTED_ON_HIDDEN_DESKTOP

    if is_cdp_alive(port):
        if interactive and _STARTED_ON_HIDDEN_DESKTOP:
            _close_cdp_browser(port)
            _STARTED_ON_HIDDEN_DESKTOP = False
        else:
            if interactive:
                try:
                    encoded = quote(OZON_ORDERS_URL, safe="")
                    requests.put(f"http://127.0.0.1:{port}/json/new?{encoded}", timeout=2.0)
                except Exception:
                    pass
            return True, "OK", False

    exe = find_browser_exe()
    if not exe:
        exe, dl_err = ensure_portable_browser()
        if not exe:
            return False, dl_err, False

    profile_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        exe,
        f"--user-data-dir={profile_dir}",
        f"--remote-debugging-port={port}",
        "--remote-allow-origins=*",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-timer-throttling",
        "--disable-backgrounding-occluded-windows",
    ]
    startupinfo = subprocess.STARTUPINFO()
    if interactive:
        cmd.extend(["--window-position=80,80", "--window-size=1180,860", OZON_ORDERS_URL])
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = 1
        _STARTED_ON_HIDDEN_DESKTOP = False
    else:
        cmd.extend(["--window-size=1280,900", "about:blank"])
        if _ensure_hidden_desktop():
            startupinfo.lpDesktop = _HIDDEN_DESKTOP_NAME
            _STARTED_ON_HIDDEN_DESKTOP = True
        else:
            cmd.extend(["--window-position=-32000,-32000"])
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startupinfo.wShowWindow = 7
            _STARTED_ON_HIDDEN_DESKTOP = False

    try:
        subprocess.Popen(
            cmd,
            startupinfo=startupinfo,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception as exc:
        return False, f"Ошибка запуска браузера: {exc}", False

    deadline = time.monotonic() + 12.0
    while time.monotonic() < deadline:
        if is_cdp_alive(port):
            return True, "OK", True
        time.sleep(0.35)

    return False, "Браузер запустился, но порт отладки не ответил вовремя.", True


def open_ozon_for_user(port: int, profile_dir: Path) -> tuple[bool, str]:
    """Open visible Chrome window at Ozon orders page for login or manual verification."""
    ok, msg, started = ensure_browser_running(port, profile_dir, interactive=True)
    if not ok:
        return False, msg
    if not started:
        try:
            resp = requests.get(f"http://127.0.0.1:{port}/json/list", timeout=2.0)
            tabs = resp.json() if resp.ok else []
            for tab in tabs:
                if tab.get("type") == "page" and "ozon.ru" in str(tab.get("url", "")):
                    requests.get(f"http://127.0.0.1:{port}/json/activate/{tab['id']}", timeout=1.5)
                    ws_url = tab.get("webSocketDebuggerUrl")
                    if ws_url:
                        async def _restore_win(u: str, tid: str) -> None:
                            async with aiohttp.ClientSession() as s:
                                async with s.ws_connect(u) as ws:
                                    c = _CDPClient(ws)
                                    try:
                                        w = await c.call("Browser.getWindowForTarget", {"targetId": tid})
                                        wid = (w.get("result") or {}).get("windowId")
                                        if wid is not None:
                                            await c.call(
                                                "Browser.setWindowBounds",
                                                {"windowId": wid, "bounds": {"windowState": "normal", "left": 80, "top": 80, "width": 1180, "height": 860}},
                                            )
                                    finally:
                                        await c.close()
                        try:
                            asyncio.run(_restore_win(ws_url, tab["id"]))
                        except Exception:
                            pass
                    break
        except Exception:
            pass
    return True, "Окно Ozon открыто в браузере."


def classify_status(raw_status: str) -> str:
    """Normalize Russian Ozon shipment status string into READY/RECEIVED/CANCELLED/IN_TRANSIT."""
    low = re.sub(r"\s+", " ", (raw_status or "").strip().lower())
    if not low:
        return "IN_TRANSIT"
    if any(m in low for m in READY_STATUS_MARKERS):
        return "READY"
    if any(m in low for m in CANCELLED_STATUS_MARKERS):
        return "CANCELLED"
    if any(m in low for m in RECEIVED_STATUS_MARKERS):
        return "RECEIVED"
    if any(m in low for m in TRANSIT_STATUS_MARKERS):
        return "IN_TRANSIT"
    return "IN_TRANSIT"


def detect_page_gate(url: str, title: str, body_text: str) -> str | None:
    """Detect anti-bot challenge or login wall cleanly without bypassing anything."""
    combined = f"{url}\n{title}\n{body_text[:2500]}".lower()
    if any(marker in combined for marker in CHALLENGE_MARKERS):
        return "CHALLENGE"
    if "/my/login" in url.lower():
        return "AUTH_REQUIRED"
    has_orders_tabs = "актуальные" in body_text.lower() or "завершённые" in body_text.lower() or "заказ" in body_text.lower()
    if not has_orders_tabs and any(marker in body_text.lower() for marker in AUTH_MARKERS):
        return "AUTH_REQUIRED"
    if "мой озон" not in combined and "актуальные" not in combined and "войти" in body_text[:1200].lower():
        if "заказ" not in title.lower():
            return "AUTH_REQUIRED"
    return None


def _normalize_ozon_lines(page_text: str) -> list[str]:
    """Split orderdetails body text into clean lines and merge split two-line statuses."""
    raw_lines = [re.sub(r"\s+", " ", ln).strip() for ln in page_text.splitlines()]
    raw_lines = [ln for ln in raw_lines if ln]

    merged: list[str] = []
    i = 0
    while i < len(raw_lines):
        curr = raw_lines[i]
        nxt = raw_lines[i + 1] if i + 1 < len(raw_lines) else ""
        if nxt and len(curr) <= 35 and len(nxt) <= 35:
            combined = f"{curr} {nxt}"
            if _is_status_heading(combined):
                merged.append(combined)
                i += 2
                continue
        merged.append(curr)
        i += 1
    return merged


def _extract_pickup_address(lines: list[str]) -> str:
    """Find delivery destination address from orderdetails text."""
    for idx, line in enumerate(lines):
        low = line.lower()
        if any(tag in low for tag in ("доставка в пункт выдачи", "доставка курьером", "доставка в постамат")):
            for lookahead in range(1, 4):
                if idx + lookahead < len(lines):
                    cand = lines[idx + lookahead]
                    c_low = cand.lower()
                    if cand and c_low not in NOISE_LINES and not c_low.startswith("получатель"):
                        return cand
    return ""


def _is_status_heading(line: str) -> bool:
    """Return True if a standalone line represents an Ozon shipment status banner."""
    low = line.lower().strip()
    if len(low) > 60:
        return False
    all_markers = (
        READY_STATUS_MARKERS
        + RECEIVED_STATUS_MARKERS
        + CANCELLED_STATUS_MARKERS
        + TRANSIT_STATUS_MARKERS
    )
    return any(low == m or low.startswith(m + " ") for m in all_markers)


def _is_eta_line(line: str) -> bool:
    low = line.lower()
    return low.startswith(("ожидаем ", "доставим ", "хранение до ", "срок хранения", "заберите до "))


def _is_price_line(line: str) -> bool:
    return bool(re.match(r"^\d[\d\s\u00a0]*₽$", line.strip()))


def parse_orderdetails_snapshot(
    order_number: str,
    page_text: str,
    dom_items: list[dict[str, Any]] | None = None,
    excluded_addresses: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Parse an Ozon orderdetails snapshot into normalized tracked item dicts."""
    lines = _normalize_ozon_lines(page_text)
    pickup_address = _extract_pickup_address(lines)

    excluded = [addr.strip().lower() for addr in (excluded_addresses or []) if addr.strip()]
    is_ignored_address = bool(pickup_address and any(ex in pickup_address.lower() for ex in excluded))

    items: list[dict[str, Any]] = []
    seen_titles_in_order: set[tuple[str, str]] = set()

    # Scan main order body (start after 'Назад' or 'Заказ от ...' to skip top nav bar; stop before 'Ваш заказ')
    start_idx = 0
    end_idx = len(lines)
    for i, ln in enumerate(lines):
        if ln.lower().startswith("заказ от ") or ln == "Назад":
            start_idx = i
            break
    for i in range(start_idx, len(lines)):
        if lines[i].lower() == "ваш заказ":
            end_idx = i
            break

    body_lines = lines[start_idx:end_idx]

    curr_status = ""
    curr_eta = ""
    curr_category = "IN_TRANSIT"
    i = 0
    while i < len(body_lines):
        line = body_lines[i]
        low = line.lower()

        if _is_status_heading(line):
            curr_status = line
            curr_category = classify_status(line)
            curr_eta = ""
            i += 1
            continue

        if _is_eta_line(line) and curr_status:
            curr_eta = line
            i += 1
            continue

        if _is_price_line(line) and curr_status:
            price = line.replace("\u00a0", " ")
            # Next meaningful line(s) after price is the product title
            title = ""
            j = i + 1
            while j < len(body_lines):
                cand = body_lines[j]
                cand_low = cand.lower()
                if (
                    cand_low in NOISE_LINES
                    or _is_status_heading(cand)
                    or _is_price_line(cand)
                    or _is_eta_line(cand)
                ):
                    break
                if not title:
                    title = cand
                else:
                    # Include size/color line if concise variant tag (contains '/' or '・')
                    if "・" in cand or re.search(r"\b(RU|XL|L|M|S|мл|шт|г|кг)\b", cand):
                        clean_var = cand.replace("・Цвет товара", "").strip("・ ")
                        if clean_var and clean_var not in title:
                            title = f"{title} ({clean_var})"
                    break
                j += 1

            if title:
                category = "IGNORED" if is_ignored_address else curr_category
                dedup_key = (order_number, title)
                if dedup_key not in seen_titles_in_order:
                    seen_titles_in_order.add(dedup_key)
                    items.append(
                        {
                            "key": f"{order_number}::{title}",
                            "order_number": order_number,
                            "title": title,
                            "price": price,
                            "raw_status": curr_status,
                            "category": category,
                            "eta": curr_eta,
                            "pickup_address": pickup_address,
                        }
                    )
            i = max(i + 1, j)
            continue

        i += 1

    return items


class _CDPClient:
    """Minimal async WebSocket Chrome DevTools Protocol client built on aiohttp."""

    def __init__(self, ws: aiohttp.ClientWebSocketResponse):
        self._ws = ws
        self._msg_id = 0
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._reader_task = asyncio.create_task(self._read_loop())

    async def _read_loop(self) -> None:
        async for msg in self._ws:
            if msg.type == aiohttp.WSMsgType.TEXT:
                data = json.loads(msg.data)
                req_id = data.get("id")
                if req_id is not None and req_id in self._pending:
                    fut = self._pending.pop(req_id)
                    if not fut.done():
                        fut.set_result(data)
            elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                break

    async def call(self, method: str, params: dict[str, Any] | None = None, timeout: float = 20.0) -> dict[str, Any]:
        self._msg_id += 1
        req_id = self._msg_id
        fut: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[req_id] = fut
        await self._ws.send_json({"id": req_id, "method": method, "params": params or {}})
        return await asyncio.wait_for(fut, timeout=timeout)

    async def eval_js(self, expr: str) -> Any:
        res = await self.call(
            "Runtime.evaluate",
            {"expression": expr, "returnByValue": True, "awaitPromise": True},
        )
        return res.get("result", {}).get("result", {}).get("value")

    async def navigate_and_wait(self, url: str, settle_seconds: float = 2.6) -> None:
        await self.call("Page.navigate", {"url": url})
        await asyncio.sleep(settle_seconds)
        # Wait briefly if document is still loading
        for _ in range(10):
            ready = await self.eval_js("document.readyState")
            if ready in ("interactive", "complete"):
                break
            await asyncio.sleep(0.35)

    async def close(self) -> None:
        self._reader_task.cancel()
        try:
            await self._reader_task
        except asyncio.CancelledError:
            pass


_EXTRACT_ORDER_NUMBERS_JS = r"""
(() => {
  const nums = new Set();
  for (const a of document.querySelectorAll('a[href*="orderdetails"]')) {
    const href = a.getAttribute('href') || '';
    if (href.includes('selectedTab=archive')) continue;
    try {
      const u = new URL(href, location.origin);
      const n = u.searchParams.get('orderNumber');
      if (n) nums.add(n);
    } catch (_) {}
  }
  return {
    url: location.href,
    title: document.title,
    bodyText: document.body ? document.body.innerText : '',
    orderNumbers: Array.from(nums)
  };
})()
"""

_EXTRACT_ORDERDETAILS_JS = r"""
(() => {
  const domItems = [];
  for (const a of document.querySelectorAll('a[href*="/product/"]')) {
    const title = (a.innerText || '').trim();
    if (title && title.length > 2) {
      domItems.push({ title, href: a.getAttribute('href') || '' });
    }
  }
  return {
    url: location.href,
    title: document.title,
    bodyText: document.body ? document.body.innerText : '',
    domItems
  };
})()
"""


async def _run_check_async(
    port: int,
    profile_dir: Path,
    excluded_addresses: list[str],
    close_after: bool,
) -> CheckResult:
    ok, msg, started_new = ensure_browser_running(port, profile_dir, interactive=False)
    if not ok:
        return CheckResult(status="ERROR", message=msg)

    async with aiohttp.ClientSession() as session:
        async with session.get(f"http://127.0.0.1:{port}/json/list", timeout=aiohttp.ClientTimeout(total=5)) as resp:
            targets = await resp.json()

        page_target = next((t for t in targets if t.get("type") == "page"), None)
        if not page_target or not page_target.get("webSocketDebuggerUrl"):
            async with session.put(f"http://127.0.0.1:{port}/json/new?about:blank") as new_resp:
                page_target = await new_resp.json()

        ws_url = page_target["webSocketDebuggerUrl"]
        async with session.ws_connect(ws_url, max_msg_size=16 * 1024 * 1024) as ws:
            cdp = _CDPClient(ws)
            try:
                await cdp.call("Page.enable")
                await cdp.call("Runtime.enable")
                await cdp.navigate_and_wait(OZON_ORDERS_URL, settle_seconds=3.0)

                overview = await cdp.eval_js(_EXTRACT_ORDER_NUMBERS_JS)
                if not isinstance(overview, dict):
                    return CheckResult(status="ERROR", message="Не удалось прочитать страницу заказов Ozon.")

                gate = detect_page_gate(
                    str(overview.get("url") or ""),
                    str(overview.get("title") or ""),
                    str(overview.get("bodyText") or ""),
                )
                if gate == "CHALLENGE":
                    return CheckResult(
                        status="CHALLENGE",
                        message="Ozon показал проверку от ботов. Нажмите «🔑 Открыть Ozon (Вход)» и пройдите её вручную.",
                    )
                if gate == "AUTH_REQUIRED":
                    return CheckResult(
                        status="AUTH_REQUIRED",
                        message="Требуется вход в Ozon. Нажмите «🔑 Открыть Ozon (Вход)» и авторизуйтесь один раз.",
                    )

                order_numbers: list[str] = overview.get("orderNumbers") or []
                all_items: list[dict[str, Any]] = []

                for order_no in order_numbers[:15]:
                    detail_url = f"https://www.ozon.ru/my/orderdetails/?orderNumber={order_no}"
                    await cdp.navigate_and_wait(detail_url, settle_seconds=2.4)
                    detail = await cdp.eval_js(_EXTRACT_ORDERDETAILS_JS)
                    if not isinstance(detail, dict):
                        continue

                    detail_gate = detect_page_gate(
                        str(detail.get("url") or ""),
                        str(detail.get("title") or ""),
                        str(detail.get("bodyText") or ""),
                    )
                    if detail_gate == "CHALLENGE":
                        return CheckResult(
                            status="CHALLENGE",
                            message="Ozon запросил проверку при открытии заказа. Откройте Ozon вручную.",
                        )

                    parsed = parse_orderdetails_snapshot(
                        order_number=order_no,
                        page_text=str(detail.get("bodyText") or ""),
                        dom_items=detail.get("domItems") or [],
                        excluded_addresses=excluded_addresses,
                    )
                    # Track only active/ready items in main list (ignore already completed/cancelled/excluded)
                    for item in parsed:
                        if item["category"] in ("READY", "IN_TRANSIT"):
                            all_items.append(item)

                # Return tab quietly to blank/orderlist without leaving clutter
                if close_after and started_new:
                    try:
                        await cdp.call("Browser.close")
                    except Exception:
                        pass

                ready_cnt = sum(1 for x in all_items if x["category"] == "READY")
                transit_cnt = sum(1 for x in all_items if x["category"] == "IN_TRANSIT")
                return CheckResult(
                    status="OK",
                    message=f"Проверено заказов: {len(order_numbers)}. Готово к выдаче: {ready_cnt}, в пути: {transit_cnt}.",
                    items=all_items,
                )
            finally:
                if close_after and started_new:
                    try:
                        await cdp.call("Browser.close")
                    except Exception:
                        pass
                await cdp.close()


def run_ozon_check(
    port: int,
    profile_dir: Path,
    excluded_addresses: list[str],
    close_after: bool = False,
) -> CheckResult:
    """Synchronous entry point for QThread worker to poll active Ozon orders."""
    try:
        return asyncio.run(_run_check_async(port, profile_dir, excluded_addresses, close_after))
    except Exception as exc:
        return CheckResult(status="ERROR", message=f"Ошибка проверки Ozon: {exc}")
