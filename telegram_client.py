"""Telegram Bot API delivery and message formatting utilities."""

from __future__ import annotations

import html
import requests


def _mask_token(text: str, token: str) -> str:
    """Redact bot token if it appears inside an exception string."""
    if token and token in text:
        return text.replace(token, "***REDACTED***")
    return text


def _split_telegram_chunks(text: str, limit: int = 3900) -> list[str]:
    """Split long Telegram text into chunks within Telegram's 4096-char limit."""
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    current: list[str] = []
    curr_len = 0
    for line in text.splitlines():
        add_len = len(line) + 1
        if current and curr_len + add_len > limit:
            chunks.append("\n".join(current))
            current = [line]
            curr_len = len(line)
        else:
            current.append(line)
            curr_len += add_len
    if current:
        chunks.append("\n".join(current))
    return chunks or [text[:limit]]


def send_telegram_message(
    bot_token: str,
    chat_id: str,
    text: str,
    parse_mode: str | None = "HTML",
) -> tuple[bool, str]:
    """Send a Telegram message cleanly, splitting long text and falling back on HTML errors."""
    if not bot_token or not chat_id:
        return False, "Не задан bot_token или chat_id для Telegram."

    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    for chunk in _split_telegram_chunks(text):
        payload: dict[str, object] = {
            "chat_id": chat_id,
            "text": chunk,
            "disable_web_page_preview": True,
        }
        if parse_mode:
            payload["parse_mode"] = parse_mode

        try:
            resp = requests.post(url, json=payload, timeout=20)
            if resp.status_code == 400 and parse_mode:
                body_lower = resp.text.lower()
                if "can't parse entities" in body_lower or "bad request" in body_lower:
                    payload.pop("parse_mode", None)
                    resp = requests.post(url, json=payload, timeout=20)

            if not resp.ok:
                return False, _mask_token(f"HTTP {resp.status_code}: {resp.text}", bot_token)
        except Exception as exc:
            return False, _mask_token(str(exc), bot_token)
    return True, "Отправлено"


def fetch_latest_chat_id(bot_token: str) -> tuple[bool, str, str]:
    """Poll Telegram getUpdates to auto-detect chat_id of whoever messaged the bot.

    Returns (ok, chat_id, info_message).
    """
    token = (bot_token or "").strip()
    if not token:
        return False, "", "Сначала вставьте Bot Token от @BotFather."

    url = f"https://api.telegram.org/bot{token}/getUpdates"
    try:
        resp = requests.get(url, params={"limit": 10, "timeout": 0}, timeout=15)
        if not resp.ok:
            return False, "", _mask_token(f"Ошибка Telegram API ({resp.status_code}): проверьте токен.", token)
        data = resp.json()
        updates = data.get("result") or []
        for upd in reversed(updates):
            msg = upd.get("message") or upd.get("edited_message") or {}
            chat = msg.get("chat") or {}
            cid = chat.get("id")
            if cid is not None:
                who = chat.get("username") or chat.get("first_name") or "Пользователь"
                return True, str(cid), f"Найден чат: {who} (ID: {cid})"
        return False, "", "Сообщений боту ещё нет. Откройте своего бота в Telegram, нажмите Start (/start) и повторите поиск."
    except Exception as exc:
        return False, "", _mask_token(f"Ошибка сети: {exc}", token)


def _parse_price_rub(price_str: str) -> int:
    digits = "".join(ch for ch in (price_str or "") if ch.isdigit())
    return int(digits) if digits else 0


def _format_rub(amount: int) -> str:
    return f"{amount:,}".replace(",", " ") + " ₽"


def _format_item_lines(item: dict, index: int | None = None, is_ready: bool = False) -> list[str]:
    title = html.escape(str(item.get("title") or "Товар"))
    order_no = html.escape(str(item.get("order_number") or "—"))
    price = html.escape(str(item.get("price") or ""))
    status = html.escape(str(item.get("raw_status") or ""))
    eta = html.escape(str(item.get("eta") or ""))
    address = html.escape(str(item.get("pickup_address") or ""))

    prefix = f"{index}. " if index is not None else ("🎁 " if is_ready else "• ")
    indent = "   " if index is not None else "  "

    lines = [f"{prefix}<b>{title}</b>"]
    meta_parts = [f"🧾 <code>{order_no}</code>"]
    if price:
        meta_parts.append(f"<b>{price}</b>")
    if status:
        status_icon = "🟢" if is_ready else "🔹"
        meta_parts.append(f"{status_icon} {status}")
    lines.append(indent + " · ".join(meta_parts))
    if eta:
        lines.append(f"{indent}🕒 {eta}")
    if address:
        lines.append(f"{indent}📍 {address}")
    return lines


def format_pickup_alert(items: list[dict]) -> str:
    """Build clean, high-visibility HTML notification for newly arrived ready-for-pickup parcels."""
    if len(items) == 1:
        header = "📦 <b>Ozon Notifier · Посылка ждёт в ПВЗ!</b>"
    else:
        header = f"📦 <b>Ozon Notifier · Готово к выдаче: {len(items)} шт.</b>"

    parts = [header, "━━━━━━━━━━━━━━━━━━", ""]
    for idx, item in enumerate(items, start=1):
        parts.extend(_format_item_lines(item, index=idx if len(items) > 1 else None, is_ready=True))
        parts.append("")
    parts.append("━━━━━━━━━━━━━━━━━━")
    parts.append("✨ <i>Открой штрихкод в Ozon — можно идти забирать!</i>")
    return "\n".join(parts)


def format_status_summary(items: list[dict], note: str = "") -> str:
    """Build a clean, structured status summary of ready-for-pickup and in-transit parcels."""
    ready = [x for x in items if x.get("category") == "READY"]
    transit = [x for x in items if x.get("category") == "IN_TRANSIT"]

    parts = ["🛒 <b>Ozon Notifier · Сводка посылок</b>", "━━━━━━━━━━━━━━━━━━", ""]
    if ready:
        parts.append(f"✅ <b>Можно забирать ({len(ready)}):</b>")
        parts.append("")
        for idx, item in enumerate(ready, start=1):
            parts.extend(_format_item_lines(item, index=idx, is_ready=True))
            parts.append("")
    else:
        parts.append("📭 <b>Готовых к выдаче прямо сейчас:</b> <i>нет</i>")
        parts.append("")

    if transit:
        parts.append(f"🚚 <b>В пути и в сборке ({len(transit)}):</b>")
        parts.append("")
        for idx, item in enumerate(transit, start=1):
            parts.extend(_format_item_lines(item, index=idx, is_ready=False))
            parts.append("")

    active = ready + transit
    if active:
        total_sum = sum(_parse_price_rub(str(x.get("price") or "")) for x in active)
        parts.append("━━━━━━━━━━━━━━━━━━")
        if total_sum > 0:
            parts.append(f"📊 <b>Итого активных:</b> {len(active)} шт. на сумму <b>{_format_rub(total_sum)}</b>")
        else:
            parts.append(f"📊 <b>Итого активных:</b> {len(active)} шт.")

    if note:
        parts.append("")
        parts.append(f"ℹ️ <i>{html.escape(note)}</i>")

    return "\n".join(parts).strip()
