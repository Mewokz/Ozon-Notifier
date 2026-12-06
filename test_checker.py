"""Unit tests for Ozon order parser, exclusion filter, gate detection, and deduplication."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ozon_checker import detect_page_gate, parse_orderdetails_snapshot
from telegram_client import format_pickup_alert, format_status_summary


SAMPLE_MIXED_ORDER = """
Назад
Заказ от 25 ноября

Доставка в пункт выдачи
обл. Ростовская, Пункт Партнёра 2633489
Получатель
Забрать заказ может любой человек по вашему штрихкоду или коду получения

В

пути

Ожидаем 23 декабря – 2 января

Связаться с продавцом
Льготный
888 ₽
Куртка
48 RU / L・Цвет товара
В корзину

Получен

Оценить пункт выдачи
Оставить чаевые
Связаться с продавцом
KAILASH
441 ₽
Благовония, набор аромапалочки для дома, 120 палочек, 6 вкусов
Разноцветный
В корзину

Ваш заказ
№ 0131122543-0060 • 5 товаров
"""

SAMPLE_READY_ORDER = """
Назад
Заказ от 4 декабря

Доставка в пункт выдачи
обл. Ростовская, Пункт Партнёра 2633489
Получатель

Ожидает в пункте выдачи

Хранение до 12 декабря

Связаться с продавцом
CLothing2
542 ₽
Толстовка-худи на молнии оверсайз с капюшоном
58 RU / 3XL・Цвет товара
В корзину

Ваш заказ
№ 0131122543-0065 • 1 товар
"""

SAMPLE_EXCLUDED_ORDER = """
Назад
Заказ от 20 ноября

Доставка в пункт выдачи
ул. Адмирала Жильцова, 5
Получатель

Ожидает в пункте выдачи

Хранение до 10 декабря

RusVibe
3 006 ₽
Куртка Massimo Dutti
48 RU / XL・Цвет товара
В корзину

Ваш заказ
№ 0131122543-0053 • 1 товар
"""


def test_mixed_order_in_transit_vs_received() -> None:
    items = parse_orderdetails_snapshot(
        order_number="0131122543-0060",
        page_text=SAMPLE_MIXED_ORDER,
        excluded_addresses=["Адмирала Жильцова"],
    )
    assert len(items) == 2, f"Expected 2 items parsed, got {items}"
    jacket = next(x for x in items if "Куртка" in x["title"])
    incense = next(x for x in items if "Благовония" in x["title"])

    assert jacket["category"] == "IN_TRANSIT", f"Unexpected jacket category: {jacket}"
    assert jacket["price"] == "888 ₽"
    assert "23 декабря" in jacket["eta"]
    assert "2633489" in jacket["pickup_address"]
    assert incense["category"] == "RECEIVED", f"Unexpected incense category: {incense}"


def test_ready_detection_and_deduplication() -> None:
    items = parse_orderdetails_snapshot(
        order_number="0131122543-0065",
        page_text=SAMPLE_READY_ORDER,
        excluded_addresses=["Адмирала Жильцова"],
    )
    assert len(items) == 1
    hoodie = items[0]
    assert hoodie["category"] == "READY", f"Expected READY, got {hoodie}"
    assert "58 RU / 3XL" in hoodie["title"]

    notified_keys: dict[str, str] = {}
    first_pass = [x for x in items if x["category"] == "READY" and x["key"] not in notified_keys]
    assert len(first_pass) == 1
    alert_text = format_pickup_alert(first_pass)
    assert "Ozon Notifier" in alert_text
    assert "Посылка ждёт в ПВЗ" in alert_text
    assert "0131122543-0065" in alert_text

    # Simulate marked notified -> second pass must not duplicate
    notified_keys[first_pass[0]["key"]] = "2026-12-06T13:15:00"
    second_pass = [x for x in items if x["category"] == "READY" and x["key"] not in notified_keys]
    assert len(second_pass) == 0, "Deduplication failed on repeat pass"


def test_excluded_address_ignored() -> None:
    items = parse_orderdetails_snapshot(
        order_number="0131122543-0053",
        page_text=SAMPLE_EXCLUDED_ORDER,
        excluded_addresses=["Адмирала Жильцова"],
    )
    assert len(items) == 1
    assert items[0]["category"] == "IGNORED", f"Expected IGNORED for excluded address, got {items[0]}"


def test_challenge_and_summary() -> None:
    gate = detect_page_gate(
        url="https://www.ozon.ru/my/orderlist/?__rr=1",
        title="Antibot Challenge Page",
        body_text="Access restricted. Verify you are human.",
    )
    assert gate == "CHALLENGE", f"Expected CHALLENGE, got {gate}"

    summary = format_status_summary(
        [
            {
                "order_number": "0131122543-0065",
                "title": "Толстовка-худи",
                "price": "542 ₽",
                "raw_status": "В сборке",
                "category": "IN_TRANSIT",
                "eta": "Ожидаем 26 декабря – 5 января",
                "pickup_address": "обл. Ростовская, Пункт Партнёра 2633489",
            }
        ],
        note="Тест сводки",
    )
    assert "В пути и в сборке (1)" in summary
    assert "Толстовка-худи" in summary


def test_version_comparison() -> None:
    from updater import is_newer_version, parse_version

    assert parse_version("v1.1.0") == (1, 1, 0)
    assert is_newer_version("v1.1.0", "1.0.0") is True
    assert is_newer_version("v1.1.0", "1.1.0") is False
    assert is_newer_version("v1.2.0", "1.1.9") is True
    assert is_newer_version("v1.0.5", "1.1.0") is False


def main() -> int:
    test_mixed_order_in_transit_vs_received()
    test_ready_detection_and_deduplication()
    test_excluded_address_ignored()
    test_challenge_and_summary()
    test_version_comparison()
    print("ALL TESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
