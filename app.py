"""PyQt5 Windows desktop & tray application: Ozon Ready-for-Pickup -> Telegram Notifier."""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta
from typing import Any

from PyQt5.QtCore import QObject, Qt, QThread, QTimer, QUrl, pyqtSignal
from PyQt5.QtGui import QColor, QDesktopServices, QFont, QIcon, QPainter, QPixmap
from PyQt5.QtWidgets import (
    QAction,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSystemTrayIcon,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from config_manager import (
    BROWSER_PROFILE_DIR,
    get_telegram_credentials,
    is_autostart_enabled,
    load_settings,
    load_state,
    save_settings,
    save_state,
    set_autostart,
)
from ozon_checker import CheckResult, open_ozon_for_user, run_ozon_check
from telegram_client import (
    fetch_latest_chat_id,
    format_pickup_alert,
    format_status_summary,
    send_telegram_message,
)
from updater import APP_VERSION, check_github_update, download_and_launch_updater

INTERVAL_OPTIONS = [
    ("5 мин", 5),
    ("15 мин", 15),
    ("30 мин", 30),
    ("60 мин", 60),
]


def create_app_icon() -> QIcon:
    """Render a crisp 64x64 Ozon-blue rounded square icon with white OZ emblem."""
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)

    painter.setBrush(QColor("#005BFF"))
    painter.setPen(Qt.NoPen)
    painter.drawRoundedRect(2, 2, 60, 60, 14, 14)

    # Small emerald delivery dot at top-right
    painter.setBrush(QColor("#10B981"))
    painter.drawEllipse(46, 8, 10, 10)

    painter.setPen(QColor("#FFFFFF"))
    font = QFont("Segoe UI", 22, QFont.Bold)
    painter.setFont(font)
    painter.drawText(pixmap.rect(), Qt.AlignCenter, "OZ")
    painter.end()
    return QIcon(pixmap)


class CheckWorker(QObject):
    """Background worker executing Ozon check off the UI thread."""

    finished = pyqtSignal(object, list)  # CheckResult, new_ready_items_sent_info

    def __init__(self, port: int, excluded: list[str], close_after: bool, notified_keys: dict[str, str]):
        super().__init__()
        self.port = port
        self.excluded = excluded
        self.close_after = close_after
        self.notified_keys = dict(notified_keys)

    def run(self) -> None:
        result = run_ozon_check(
            port=self.port,
            profile_dir=BROWSER_PROFILE_DIR,
            excluded_addresses=self.excluded,
            close_after=self.close_after,
        )
        new_ready: list[dict[str, Any]] = []
        if result.status == "OK":
            for item in result.items:
                if item.get("category") == "READY" and item.get("key") not in self.notified_keys:
                    new_ready.append(item)

        tg_outcome: list[dict[str, Any]] = []
        if new_ready:
            token, chat_id = get_telegram_credentials()
            msg = format_pickup_alert(new_ready)
            ok, err = send_telegram_message(token, chat_id, msg)
            tg_outcome.append({"ok": ok, "msg": err, "items": new_ready})

        self.finished.emit(result, tg_outcome)


class TelegramTestWorker(QObject):
    """Background worker for sending immediate summary/test alert to Telegram."""

    finished = pyqtSignal(bool, str)

    def __init__(self, items: list[dict[str, Any]], note: str):
        super().__init__()
        self.items = items
        self.note = note

    def run(self) -> None:
        token, chat_id = get_telegram_credentials()
        text = format_status_summary(self.items, note=self.note)
        ok, info = send_telegram_message(token, chat_id, text)
        self.finished.emit(ok, info)


class UpdateCheckWorker(QObject):
    """Background worker checking GitHub Releases for a newer version."""

    finished = pyqtSignal(dict, bool)  # info, silent

    def __init__(self, silent: bool):
        super().__init__()
        self.silent = silent

    def run(self) -> None:
        info = check_github_update(APP_VERSION)
        self.finished.emit(info, self.silent)


class UpdateApplyWorker(QObject):
    """Background worker downloading and applying a new .exe release."""

    finished = pyqtSignal(bool, str)

    def __init__(self, download_url: str):
        super().__init__()
        self.download_url = download_url

    def run(self) -> None:
        ok, msg = download_and_launch_updater(self.download_url)
        self.finished.emit(ok, msg)


DARK_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #121318;
    color: #E8EAF0;
    font-family: "Segoe UI", sans-serif;
    font-size: 13px;
}
QFrame#Card {
    background-color: #1C1E26;
    border: 1px solid #2A2D39;
    border-radius: 10px;
}
QPushButton {
    background-color: #252834;
    border: 1px solid #353949;
    border-radius: 7px;
    padding: 8px 14px;
    color: #FFFFFF;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #2F3342;
    border-color: #4A5066;
}
QPushButton:disabled {
    color: #777D91;
    background-color: #1B1D25;
}
QPushButton#PrimaryBtn {
    background-color: #005BFF;
    border: 1px solid #1E6EFF;
}
QPushButton#PrimaryBtn:hover {
    background-color: #176BFF;
}
QComboBox, QLineEdit {
    background-color: #15171F;
    border: 1px solid #303443;
    border-radius: 6px;
    padding: 5px 9px;
    color: #E8EAF0;
}
QTableWidget {
    background-color: #171921;
    alternate-background-color: #1B1E28;
    border: 1px solid #2A2D39;
    border-radius: 8px;
    gridline-color: #252836;
}
QHeaderView::section {
    background-color: #212430;
    color: #A8B0C2;
    border: none;
    border-bottom: 1px solid #2E3242;
    padding: 7px 10px;
    font-weight: 600;
}
QPlainTextEdit {
    background-color: #15171F;
    border: 1px solid #2A2D39;
    border-radius: 8px;
    color: #BAC1D1;
    font-family: "Consolas", "Segoe UI", monospace;
    font-size: 12px;
    padding: 6px;
}
QCheckBox {
    spacing: 7px;
}
"""


class TelegramSetupDialog(QDialog):
    """Dialog allowing any user to configure their own Telegram Bot Token and Chat ID."""

    def __init__(self, settings: dict[str, Any], parent: QWidget | None = None):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("Настройка Telegram-бота")
        self.setMinimumWidth(520)
        self.setStyleSheet(DARK_STYLESHEET)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        guide = QLabel(
            "<b>Как подключить своего Telegram-бота за 1 минуту:</b><br>"
            "1. Открой в Telegram <b>@BotFather</b> → отправь <code>/newbot</code> → придумай имя и username бота → скопируй <b>Bot Token</b>.<br>"
            "2. Открой своего нового бота в Telegram и нажми <b>Start</b> (или отправь любое сообщение).<br>"
            "3. Вставь Bot Token ниже и нажми <b>«🔍 Найти мой Chat ID»</b>."
        )
        guide.setWordWrap(True)
        guide.setStyleSheet("color: #CBD5E1; font-size: 12px; line-height: 1.4;")
        layout.addWidget(guide)

        lbl_token = QLabel("Bot Token (от @BotFather):")
        lbl_token.setStyleSheet("color: #9BA3B5; font-size: 12px;")
        layout.addWidget(lbl_token)

        token_row = QHBoxLayout()
        self.edt_token = QLineEdit()
        self.edt_token.setEchoMode(QLineEdit.Password)
        self.edt_token.setPlaceholderText("123456789:ABCdefGHIjklMNOpqrsTUVwxyz...")
        self.edt_token.setText(str(settings.get("bot_token", "") or ""))

        self.btn_toggle_token = QPushButton("👁")
        self.btn_toggle_token.setFixedWidth(40)
        self.btn_toggle_token.setToolTip("Показать / скрыть токен")
        self.btn_toggle_token.clicked.connect(self._toggle_token_visibility)

        token_row.addWidget(self.edt_token, 1)
        token_row.addWidget(self.btn_toggle_token)
        layout.addLayout(token_row)

        lbl_chat = QLabel("Chat ID (куда слать уведомления):")
        lbl_chat.setStyleSheet("color: #9BA3B5; font-size: 12px;")
        layout.addWidget(lbl_chat)

        chat_row = QHBoxLayout()
        self.edt_chat = QLineEdit()
        self.edt_chat.setPlaceholderText("Например: 123456789")
        self.edt_chat.setText(str(settings.get("chat_id", "") or ""))

        self.btn_detect_chat = QPushButton("🔍 Найти мой Chat ID")
        self.btn_detect_chat.clicked.connect(self._on_detect_chat)

        chat_row.addWidget(self.edt_chat, 1)
        chat_row.addWidget(self.btn_detect_chat)
        layout.addLayout(chat_row)

        self.lbl_status = QLabel("")
        self.lbl_status.setWordWrap(True)
        self.lbl_status.setStyleSheet("color: #9BA3B5; font-size: 12px;")
        layout.addWidget(self.lbl_status)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.btn_cancel = QPushButton("Отмена")
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_save = QPushButton("💾 Сохранить")
        self.btn_save.setObjectName("PrimaryBtn")
        self.btn_save.clicked.connect(self._on_save)
        btn_row.addWidget(self.btn_cancel)
        btn_row.addWidget(self.btn_save)
        layout.addLayout(btn_row)

    def _toggle_token_visibility(self) -> None:
        if self.edt_token.echoMode() == QLineEdit.Password:
            self.edt_token.setEchoMode(QLineEdit.Normal)
        else:
            self.edt_token.setEchoMode(QLineEdit.Password)

    def _on_detect_chat(self) -> None:
        token = self.edt_token.text().strip()
        if not token:
            self.lbl_status.setStyleSheet("color: #F59E0B; font-size: 12px;")
            self.lbl_status.setText("Сначала вставь Bot Token.")
            return

        self.btn_detect_chat.setEnabled(False)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            ok, chat_id, info = fetch_latest_chat_id(token)
        finally:
            QApplication.restoreOverrideCursor()
            self.btn_detect_chat.setEnabled(True)

        if ok and chat_id:
            self.edt_chat.setText(chat_id)
            self.lbl_status.setStyleSheet("color: #10B981; font-size: 12px;")
            self.lbl_status.setText(info)
        else:
            self.lbl_status.setStyleSheet("color: #EF4444; font-size: 12px;")
            self.lbl_status.setText(info)

    def _on_save(self) -> None:
        token = self.edt_token.text().strip()
        chat_id = self.edt_chat.text().strip()
        if not token or not chat_id:
            QMessageBox.warning(
                self,
                "Неполные данные",
                "Укажи оба поля: Bot Token и Chat ID (или нажми «Найти мой Chat ID»).",
            )
            return
        self.settings["bot_token"] = token
        self.settings["chat_id"] = chat_id
        save_settings(self.settings)
        self.accept()


class MainWindow(QMainWindow):
    """Main desktop window with tray icon integration and periodic monitoring."""

    def __init__(self, start_minimized: bool = False):
        super().__init__()
        self.settings = load_settings()
        self.state = load_state()
        self._force_quit = False
        self._check_in_progress = False
        self._worker_thread: QThread | None = None
        self._worker: QObject | None = None
        self._tg_thread: QThread | None = None
        self._tg_worker: QObject | None = None
        self._upd_thread: QThread | None = None
        self._upd_worker: QObject | None = None
        self._latest_update_info: dict[str, Any] | None = None
        self._last_gate_alert: str = ""
        self._next_check_at: datetime | None = None

        self.icon = create_app_icon()
        self.setWindowIcon(self.icon)
        self.setWindowTitle(f"Ozon Notifier v{APP_VERSION}")
        self.resize(920, 660)
        self.setStyleSheet(DARK_STYLESHEET)

        self._build_ui()
        self._setup_tray()
        self._populate_table(self.state.get("items", []))
        self._append_log("Приложение запущено. Загружен актуальный кэш посылок.")
        tg_token, tg_chat = get_telegram_credentials(self.settings)
        if not tg_token or not tg_chat:
            self._append_log("⚠️ Telegram не настроен! Нажми «⚙️ Telegram», чтобы подключить своего бота.")
            self._set_badge("Нужен Telegram", "#F59E0B")

        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self._on_auto_timer)

        self._ui_tick_timer = QTimer(self)
        self._ui_tick_timer.timeout.connect(self._update_countdown)
        self._ui_tick_timer.start(1000)

        self._sync_timer_interval()

        if start_minimized:
            QTimer.singleShot(0, self.hide)
        else:
            self.show()

    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        main_layout = QVBoxLayout(root)
        main_layout.setContentsMargins(14, 14, 14, 14)
        main_layout.setSpacing(10)

        # 1. Header card
        header_card = QFrame()
        header_card.setObjectName("Card")
        header_layout = QHBoxLayout(header_card)
        header_layout.setContentsMargins(14, 12, 14, 12)

        title_col = QVBoxLayout()
        title_lbl = QLabel(f"Ozon Notifier v{APP_VERSION}")
        title_lbl.setFont(QFont("Segoe UI", 15, QFont.Bold))
        self.meta_lbl = QLabel(self._format_meta_text())
        self.meta_lbl.setStyleSheet("color: #9BA3B5; font-size: 12px;")
        title_col.addWidget(title_lbl)
        title_col.addWidget(self.meta_lbl)

        self.status_badge = QLabel("Готов к работе")
        self.status_badge.setAlignment(Qt.AlignCenter)
        self._set_badge("Мониторинг активен" if self.settings.get("auto_check_enabled") else "Пауза", "#10B981")

        header_layout.addLayout(title_col, 1)
        header_layout.addWidget(self.status_badge)
        main_layout.addWidget(header_card)

        # 2. Controls bar
        controls_layout = QHBoxLayout()
        controls_layout.setSpacing(8)

        self.btn_open_ozon = QPushButton("🔑 Открыть Ozon (Вход)")
        self.btn_open_ozon.clicked.connect(self.on_open_ozon)

        self.btn_check_now = QPushButton("🔄 Проверить сейчас")
        self.btn_check_now.setObjectName("PrimaryBtn")
        self.btn_check_now.clicked.connect(self.start_check)

        self.btn_tg_setup = QPushButton("⚙️ Telegram")
        self.btn_tg_setup.clicked.connect(self.on_setup_telegram)

        self.btn_test_tg = QPushButton("📨 Сводка / Тест в ТГ")
        self.btn_test_tg.clicked.connect(self.on_send_test_summary)

        self.btn_update = QPushButton("⬆️ Обновления")
        self.btn_update.clicked.connect(self.on_check_updates_clicked)

        controls_layout.addWidget(self.btn_open_ozon)
        controls_layout.addWidget(self.btn_check_now)
        controls_layout.addWidget(self.btn_tg_setup)
        controls_layout.addWidget(self.btn_test_tg)
        controls_layout.addWidget(self.btn_update)
        controls_layout.addStretch(1)
        main_layout.addLayout(controls_layout)

        # 3. Settings card
        settings_card = QFrame()
        settings_card.setObjectName("Card")
        s_layout = QVBoxLayout(settings_card)
        s_layout.setContentsMargins(14, 10, 14, 10)
        s_layout.setSpacing(8)

        row1 = QHBoxLayout()
        self.chk_auto = QCheckBox("Автопроверка каждые:")
        self.chk_auto.setChecked(bool(self.settings.get("auto_check_enabled", True)))
        self.chk_auto.stateChanged.connect(self._on_settings_changed)

        self.cmb_interval = QComboBox()
        for label, mins in INTERVAL_OPTIONS:
            self.cmb_interval.addItem(label, mins)
        saved_mins = int(self.settings.get("check_interval_minutes", 15))
        idx = next((i for i, (_, m) in enumerate(INTERVAL_OPTIONS) if m == saved_mins), 1)
        self.cmb_interval.setCurrentIndex(idx)
        self.cmb_interval.currentIndexChanged.connect(self._on_settings_changed)

        self.chk_tray = QCheckBox("Сворачивать в трей при закрытии")
        self.chk_tray.setChecked(bool(self.settings.get("minimize_to_tray", True)))
        self.chk_tray.stateChanged.connect(self._on_settings_changed)

        self.chk_autostart = QCheckBox("Автозапуск с Windows")
        self.chk_autostart.setChecked(is_autostart_enabled())
        self.chk_autostart.stateChanged.connect(self._on_autostart_toggled)

        row1.addWidget(self.chk_auto)
        row1.addWidget(self.cmb_interval)
        row1.addSpacing(18)
        row1.addWidget(self.chk_tray)
        row1.addSpacing(12)
        row1.addWidget(self.chk_autostart)
        row1.addStretch(1)

        row2 = QHBoxLayout()
        addr_lbl = QLabel("Игнорировать адреса (через запятую):")
        self.edt_excluded = QLineEdit(", ".join(self.settings.get("excluded_addresses", [])))
        self.edt_excluded.editingFinished.connect(self._on_settings_changed)
        row2.addWidget(addr_lbl)
        row2.addWidget(self.edt_excluded, 1)

        s_layout.addLayout(row1)
        s_layout.addLayout(row2)
        main_layout.addWidget(settings_card)

        # 4. Orders table
        table_lbl = QLabel("Отслеживаемые посылки")
        table_lbl.setStyleSheet("font-weight: 600; color: #C6CDDC;")
        main_layout.addWidget(table_lbl)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Заказ", "Товар", "Цена", "Статус", "Срок / ПВЗ"])
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.verticalHeader().setVisible(False)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.Stretch)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        main_layout.addWidget(self.table, 2)

        # 5. Log viewer
        log_lbl = QLabel("Журнал событий")
        log_lbl.setStyleSheet("font-weight: 600; color: #C6CDDC;")
        main_layout.addWidget(log_lbl)

        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumHeight(135)
        main_layout.addWidget(self.log_box, 1)

    def _setup_tray(self) -> None:
        self.tray = QSystemTrayIcon(self.icon, self)
        self.tray.setToolTip("Ozon Notifier")

        menu = QMenu()
        act_open = QAction("Открыть окно", self)
        act_open.triggered.connect(self._restore_from_tray)
        act_check = QAction("Проверить сейчас", self)
        act_check.triggered.connect(self.start_check)
        act_exit = QAction("Выход", self)
        act_exit.triggered.connect(self._quit_app)

        menu.addAction(act_open)
        menu.addAction(act_check)
        menu.addSeparator()
        menu.addAction(act_exit)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.DoubleClick, QSystemTrayIcon.Trigger):
            self._restore_from_tray()

    def _restore_from_tray(self) -> None:
        self.showNormal()
        self.activateWindow()
        self.raise_()

    def _quit_app(self) -> None:
        self._force_quit = True
        self.tray.hide()
        QApplication.quit()

    def closeEvent(self, event) -> None:  # noqa: N802
        if not self._force_quit and self.chk_tray.isChecked():
            event.ignore()
            self.hide()
            self.tray.showMessage(
                "Ozon Notifier",
                "Свернуто в трей. Проверка посылок продолжается в фоне.",
                QSystemTrayIcon.Information,
                2500,
            )
            return
        super().closeEvent(event)

    def _set_badge(self, text: str, color_hex: str) -> None:
        self.status_badge.setText(text)
        self.status_badge.setStyleSheet(
            f"background-color: {color_hex}22; color: {color_hex}; "
            f"border: 1px solid {color_hex}; border-radius: 14px; "
            "padding: 5px 12px; font-weight: 700;"
        )

    def _format_meta_text(self) -> str:
        last_check = self.state.get("last_check") or "ещё не выполнялась"
        countdown = ""
        if self._next_check_at and self.chk_auto.isChecked() if hasattr(self, "chk_auto") else False:
            secs = max(0, int((self._next_check_at - datetime.now()).total_seconds()))
            mins, rem = divmod(secs, 60)
            countdown = f" · след. через {mins:02d}:{rem:02d}"
        return f"Последняя проверка: {last_check}{countdown}"

    def _update_countdown(self) -> None:
        self.meta_lbl.setText(self._format_meta_text())

    def _append_log(self, text: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self.log_box.appendPlainText(f"[{ts}] {text}")

    def _populate_table(self, items: list[dict[str, Any]]) -> None:
        visible = [x for x in items if x.get("category") in ("READY", "IN_TRANSIT")]
        self.table.setRowCount(len(visible))
        for row, item in enumerate(visible):
            order_item = QTableWidgetItem(str(item.get("order_number", "")))
            title_item = QTableWidgetItem(str(item.get("title", "")))
            price_item = QTableWidgetItem(str(item.get("price", "")))
            status_item = QTableWidgetItem(str(item.get("raw_status", "")))
            eta_parts = [x for x in (item.get("eta", ""), item.get("pickup_address", "")) if x]
            eta_item = QTableWidgetItem(" · ".join(eta_parts))

            if item.get("category") == "READY":
                status_item.setForeground(QColor("#10B981"))
                font = status_item.font()
                font.setBold(True)
                status_item.setFont(font)
            else:
                status_item.setForeground(QColor("#60A5FA"))

            for col, cell in enumerate((order_item, title_item, price_item, status_item, eta_item)):
                self.table.setItem(row, col, cell)

    def _sync_timer_interval(self) -> None:
        enabled = self.chk_auto.isChecked()
        mins = int(self.cmb_interval.currentData() or 15)
        if enabled:
            self._poll_timer.start(mins * 60 * 1000)
            self._next_check_at = datetime.now() + timedelta(minutes=mins)
        else:
            self._poll_timer.stop()
            self._next_check_at = None
        self._update_countdown()

    def _on_settings_changed(self) -> None:
        raw_excluded = self.edt_excluded.text()
        excluded = [x.strip() for x in raw_excluded.split(",") if x.strip()]
        self.settings["auto_check_enabled"] = self.chk_auto.isChecked()
        self.settings["check_interval_minutes"] = int(self.cmb_interval.currentData() or 15)
        self.settings["minimize_to_tray"] = self.chk_tray.isChecked()
        self.settings["excluded_addresses"] = excluded
        save_settings(self.settings)
        self._sync_timer_interval()
        if self.chk_auto.isChecked():
            self._set_badge("Мониторинг активен", "#10B981")
        else:
            self._set_badge("Автопроверка на паузе", "#9BA3B5")

    def _on_autostart_toggled(self) -> None:
        want = self.chk_autostart.isChecked()
        ok, err = set_autostart(want)
        if ok:
            self._append_log("Автозапуск с Windows " + ("включён." if want else "отключён."))
        else:
            self._append_log(f"Не удалось обновить автозапуск: {err}")
            self.chk_autostart.blockSignals(True)
            self.chk_autostart.setChecked(not want)
            self.chk_autostart.blockSignals(False)

    def on_open_ozon(self) -> None:
        port = int(self.settings.get("cdp_port", 9229))
        ok, msg = open_ozon_for_user(port, BROWSER_PROFILE_DIR)
        self._append_log(msg)
        if not ok:
            QMessageBox.warning(self, "Ошибка запуска браузера", msg)

    def on_setup_telegram(self) -> None:
        dlg = TelegramSetupDialog(self.settings, self)
        if dlg.exec_() == QDialog.Accepted:
            self._append_log("Настройки Telegram-бота сохранены. Можно нажать «📨 Сводка / Тест в ТГ».")
            if self.settings.get("auto_check_enabled", True):
                self._set_badge("Мониторинг активен", "#10B981")
            else:
                self._set_badge("Пауза", "#9BA3B5")

    def _on_auto_timer(self) -> None:
        self._sync_timer_interval()
        self.start_check()

    def start_check(self) -> None:
        if self._check_in_progress:
            return
        self._check_in_progress = True
        self.btn_check_now.setEnabled(False)
        self._set_badge("Проверяю Ozon...", "#005BFF")
        self._append_log("Запущена проверка заказов на Ozon...")

        port = int(self.settings.get("cdp_port", 9229))
        excluded = list(self.settings.get("excluded_addresses", []))
        close_after = bool(self.settings.get("close_browser_after_check", False))
        notified = dict(self.state.get("notified_keys", {}))

        self._worker_thread = QThread()
        self._worker = CheckWorker(port, excluded, close_after, notified)
        self._worker.moveToThread(self._worker_thread)
        self._worker_thread.started.connect(self._worker.run)
        self._worker.finished.connect(self._on_check_finished)
        self._worker.finished.connect(self._worker_thread.quit)
        self._worker.finished.connect(self._worker.deleteLater)
        self._worker_thread.finished.connect(self._worker_thread.deleteLater)
        self._worker_thread.start()

    def _on_check_finished(self, result: CheckResult, tg_outcome: list[dict[str, Any]]) -> None:
        self._check_in_progress = False
        self.btn_check_now.setEnabled(True)
        now_str = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        self.state["last_check"] = now_str
        self.state["last_status"] = result.status

        if result.status == "OK":
            self._last_gate_alert = ""
            self.state["items"] = result.items
            self._populate_table(result.items)
            self._set_badge("Мониторинг активен", "#10B981")
            self._append_log(result.message)

            for batch in tg_outcome:
                new_items = batch["items"]
                if batch["ok"]:
                    for item in new_items:
                        self.state.setdefault("notified_keys", {})[item["key"]] = datetime.now().isoformat()
                    names = ", ".join(x["title"] for x in new_items)
                    self._append_log(f"УВЕДОМЛЕНИЕ В ТГ ОТПРАВЛЕНО: {names}")
                    self.tray.showMessage(
                        "Посылка Ozon готова к выдаче!",
                        names,
                        QSystemTrayIcon.Information,
                        6000,
                    )
                else:
                    self._append_log(f"Ошибка отправки в Telegram: {batch['msg']}")
        elif result.status in ("AUTH_REQUIRED", "CHALLENGE"):
            self._set_badge("Нужен вход в Ozon" if result.status == "AUTH_REQUIRED" else "Нужна проверка", "#F59E0B")
            self._append_log(result.message)
            if self._last_gate_alert != result.status:
                self._last_gate_alert = result.status
                self.tray.showMessage("Ozon Notifier", result.message, QSystemTrayIcon.Warning, 5000)
        else:
            self._set_badge("Ошибка проверки", "#EF4444")
            self._append_log(result.message)

        save_state(self.state)
        self._sync_timer_interval()

    def on_send_test_summary(self) -> None:
        self.btn_test_tg.setEnabled(False)
        self._append_log("Отправляю текущую сводку в Telegram...")
        items = list(self.state.get("items", []))
        last_chk = self.state.get("last_check") or "кэш"
        note = f"Статус актуален на: {last_chk}"

        self._tg_thread = QThread()
        self._tg_worker = TelegramTestWorker(items, note)
        self._tg_worker.moveToThread(self._tg_thread)
        self._tg_thread.started.connect(self._tg_worker.run)
        self._tg_worker.finished.connect(self._on_test_summary_done)
        self._tg_worker.finished.connect(self._tg_thread.quit)
        self._tg_worker.finished.connect(self._tg_worker.deleteLater)
        self._tg_thread.finished.connect(self._tg_thread.deleteLater)
        self._tg_thread.start()

    def _on_test_summary_done(self, ok: bool, info: str) -> None:
        self.btn_test_tg.setEnabled(True)
        if ok:
            self._append_log("Тестовая сводка успешно отправлена в Telegram.")
        else:
            self._append_log(f"Не удалось отправить сводку в Telegram: {info}")
            QMessageBox.warning(self, "Telegram", f"Ошибка отправки: {info}")

    def on_check_updates_clicked(self) -> None:
        if self._latest_update_info and self._latest_update_info.get("has_update"):
            self._prompt_install_update(self._latest_update_info)
            return
        self._start_update_check(silent=False)

    def _start_update_check(self, silent: bool = True) -> None:
        if self._upd_thread is not None:
            return
        if not silent:
            self.btn_update.setEnabled(False)
            self._append_log("Проверяю обновления на GitHub...")

        self._upd_thread = QThread()
        self._upd_worker = UpdateCheckWorker(silent=silent)
        self._upd_worker.moveToThread(self._upd_thread)
        self._upd_thread.started.connect(self._upd_worker.run)
        self._upd_worker.finished.connect(self._on_update_check_done)
        self._upd_worker.finished.connect(self._upd_thread.quit)
        self._upd_worker.finished.connect(self._upd_worker.deleteLater)
        self._upd_thread.finished.connect(self._upd_thread.deleteLater)
        self._upd_thread.finished.connect(self._clear_upd_thread)
        self._upd_thread.start()

    def _clear_upd_thread(self) -> None:
        self._upd_thread = None
        self._upd_worker = None

    def _on_update_check_done(self, info: dict[str, Any], silent: bool) -> None:
        self.btn_update.setEnabled(True)
        if not info.get("ok"):
            if not silent:
                err = str(info.get("error") or "Не удалось проверить обновления.")
                self._append_log(err)
                QMessageBox.warning(self, "Обновление", err)
            return

        self._latest_update_info = info
        if info.get("has_update"):
            ver = info.get("latest_version", "")
            self.btn_update.setText(f"⬆️ Обновить до v{ver}")
            self.btn_update.setStyleSheet("background-color: #065F46; border: 1px solid #10B981; color: #ECFDF5;")
            self._append_log(f"Доступна новая версия v{ver} на GitHub! Нажмите «⬆️ Обновить до v{ver}».")
            if not silent:
                self._prompt_install_update(info)
        elif not silent:
            self._append_log(f"Установлена актуальная версия (v{APP_VERSION}).")
            QMessageBox.information(self, "Обновление", f"У тебя уже установлена последняя версия: v{APP_VERSION}.")

    def _prompt_install_update(self, info: dict[str, Any]) -> None:
        ver = info.get("latest_version", "")
        notes = info.get("release_notes") or "Улучшения и исправления."
        is_frozen = bool(info.get("is_frozen"))
        exe_url = str(info.get("exe_download_url") or "")
        release_url = str(info.get("release_url") or "")

        if is_frozen and exe_url:
            ans = QMessageBox.question(
                self,
                f"Доступна версия v{ver}",
                f"Вышла новая версия Ozon Notifier v{ver} (сейчас v{APP_VERSION}).\n\n"
                f"Что нового:\n{notes[:500]}\n\n"
                "Скачать и автоматически обновить программу сейчас?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes,
            )
            if ans == QMessageBox.Yes:
                self._start_update_apply(exe_url)
        else:
            ans = QMessageBox.question(
                self,
                f"Доступна версия v{ver}",
                f"Вышла новая версия Ozon Notifier v{ver} (сейчас v{APP_VERSION}).\n\n"
                f"Что нового:\n{notes[:500]}\n\n"
                "Открыть страницу релиза на GitHub?",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes,
            )
            if ans == QMessageBox.Yes and release_url:
                QDesktopServices.openUrl(QUrl(release_url))

    def _start_update_apply(self, download_url: str) -> None:
        if self._upd_thread is not None:
            return
        self.btn_update.setEnabled(False)
        self.btn_update.setText("⏳ Скачиваю...")
        self._append_log("Скачиваю обновление с GitHub Releases...")

        self._upd_thread = QThread()
        self._upd_worker = UpdateApplyWorker(download_url)
        self._upd_worker.moveToThread(self._upd_thread)
        self._upd_thread.started.connect(self._upd_worker.run)
        self._upd_worker.finished.connect(self._on_update_apply_done)
        self._upd_worker.finished.connect(self._upd_thread.quit)
        self._upd_worker.finished.connect(self._upd_worker.deleteLater)
        self._upd_thread.finished.connect(self._upd_thread.deleteLater)
        self._upd_thread.finished.connect(self._clear_upd_thread)
        self._upd_thread.start()

    def _on_update_apply_done(self, ok: bool, msg: str) -> None:
        self._append_log(msg)
        if ok:
            QTimer.singleShot(300, self._quit_app)
        else:
            self.btn_update.setEnabled(True)
            self.btn_update.setText("⬆️ Обновления")
            QMessageBox.warning(self, "Ошибка обновления", msg)


def main() -> int:
    parser = argparse.ArgumentParser(description="Ozon Notifier")
    parser.add_argument("--minimized", action="store_true", help="Start minimized in system tray")
    parser.add_argument("--smoke-test", action="store_true", help="Initialize GUI/tray and exit cleanly")
    args = parser.parse_args()

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    win = MainWindow(start_minimized=(args.minimized or args.smoke_test))

    if args.smoke_test:
        def _finish_smoke() -> None:
            assert win.tray is not None
            assert win.table is not None
            print("SMOKE_TEST_OK")
            win._quit_app()

        QTimer.singleShot(400, _finish_smoke)
    else:
        QTimer.singleShot(3500, lambda: win._start_update_check(silent=True))

    return app.exec_()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception:
        import traceback
        from config_manager import APP_DIR
        try:
            (APP_DIR / "ozon_notifier_crash.log").write_text(traceback.format_exc(), encoding="utf-8")
        except Exception:
            pass
        raise SystemExit(1)
