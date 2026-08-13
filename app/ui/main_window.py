from __future__ import annotations

import ctypes
import logging
import os
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QStandardPaths, Qt, QThreadPool, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QCursor,
    QDesktopServices,
    QGuiApplication,
    QIcon,
    QImage,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QStackedWidget,
    QStyle,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from app.api.provider_catalog import profile_value, provider_supports_image_input, provider_template
from app.config.settings import DISPLAY_NAME, Settings
from app.database.database import Database
from app.services.activity_service import ActivityService, foreground_window
from app.services.auto_discussion_service import (
    AutoDiscussionService,
    AutoDiscussionWorker,
    CodexAccountState,
    CodexLoginInfo,
    DiscussionMessage,
    DiscussionRequest,
    DiscussionResult,
)
from app.services.chat_service import CONTENT_DIALOGUE, ChatReply, ChatService
from app.services.emotion_service import ACTION_STATES, PET_STATES
from app.services.file_service import FILE_DIALOG_FILTER, FileContent, FileService, build_file_prompt
from app.services.image_service import IMAGE_DIALOG_FILTER, ImageReadError, ImageService, PreparedImage
from app.services.notification_service import NotificationService
from app.services.presence_service import PRESENCE_HOME, PresenceService
from app.services.scheduler_service import SchedulerService
from app.services.screen_ocr_service import ScreenOcrService
from app.services.tts_service import TTSService
from app.services.workers import FunctionWorker
from app.ui.chat_page import ChatPage
from app.ui.auto_discussion_dialog import AutoDiscussionDialog
from app.ui.desktop_pet import DesktopPet
from app.ui.file_preview_dialog import FilePreviewDialog
from app.ui.image_preview_dialog import ImagePreviewDialog
from app.ui.memory_page import MemoryPage
from app.ui.schedule_page import SchedulePage
from app.ui.screen_preview_dialog import ScreenPreviewDialog
from app.ui.settings_page import SettingsPage
from app.ui.theme import OCEAN_STYLE as DEEP_OCEAN_STYLE, companion_ui_font


LOGGER = logging.getLogger(__name__)


def restore_native_window(window: QMainWindow) -> None:
    """Force Windows to leave its hidden/minimized sentinel coordinates.

    Qt can report a normal, visible geometry while the native HWND is still at
    the off-screen minimized position when the process inherited a hidden
    STARTUPINFO state. Re-applying the Qt frame through Win32 makes tray and
    desktop-pet activation reliable without changing saved geometry.
    """
    if os.name != "nt":
        return
    try:
        from ctypes import wintypes

        hwnd = wintypes.HWND(int(window.winId()))
        frame = window.frameGeometry()
        user32 = ctypes.windll.user32
        user32.ShowWindowAsync.argtypes = (wintypes.HWND, ctypes.c_int)
        user32.ShowWindowAsync.restype = wintypes.BOOL
        user32.SetWindowPos.argtypes = (
            wintypes.HWND,
            wintypes.HWND,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        )
        user32.SetWindowPos.restype = wintypes.BOOL
        user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
        user32.SetForegroundWindow.restype = wintypes.BOOL
        user32.ShowWindowAsync(hwnd, 9)  # SW_RESTORE
        user32.SetWindowPos(
            hwnd,
            wintypes.HWND(0),
            frame.x(),
            frame.y(),
            frame.width(),
            frame.height(),
            0x0004 | 0x0040,  # SWP_NOZORDER | SWP_SHOWWINDOW
        )
        user32.SetForegroundWindow(hwnd)
    except (AttributeError, OSError, TypeError, ValueError):
        LOGGER.exception("無法強制還原 Windows 主視窗")


DARK_STYLE = """
QWidget { background: #161b22; color: #e6edf3; font-family: "Microsoft JhengHei UI"; }
QMainWindow, QStackedWidget { background: #0d1117; }
QListWidget, QTableWidget, QTextEdit, QTextBrowser, QLineEdit, QSpinBox, QDoubleSpinBox,
QTimeEdit, QDateTimeEdit, QComboBox, QTabWidget::pane {
  background: #21262d; border: 1px solid #30363d; border-radius: 5px; padding: 5px;
}
QPushButton { background: #30363d; border: 1px solid #484f58; padding: 7px 12px; border-radius: 5px; }
QPushButton:hover { background: #3b434d; }
QPushButton:disabled { color: #6e7681; }
#primaryButton { background: #1f6feb; border-color: #388bfd; color: white; }
#sectionTitle { font-size: 20px; font-weight: 600; padding: 4px 0; }
#nav { background: #0d1117; border: 0; }
#nav::item { padding: 12px; margin: 2px 4px; border-radius: 6px; }
#nav::item:selected { background: #1f6feb; color: white; }
QHeaderView::section { background: #30363d; color: #e6edf3; padding: 6px; border: 0; }
"""

LIGHT_STYLE = """
QWidget { background: #f6f8fa; color: #24292f; font-family: "Microsoft JhengHei UI"; }
QListWidget, QTableWidget, QTextEdit, QTextBrowser, QLineEdit, QSpinBox, QDoubleSpinBox,
QTimeEdit, QDateTimeEdit, QComboBox, QTabWidget::pane { background: white; border: 1px solid #d0d7de; border-radius: 5px; padding: 5px; }
QPushButton { background: #f3f4f6; border: 1px solid #afb8c1; padding: 7px 12px; border-radius: 5px; }
#primaryButton { background: #0969da; color: white; }
#sectionTitle { font-size: 20px; font-weight: 600; }
#nav { background: #eaeef2; border: 0; }
#nav::item { padding: 12px; margin: 2px 4px; }
#nav::item:selected { background: #0969da; color: white; }
"""


def apply_application_theme(settings: Settings) -> None:
    """Apply the saved font before widgets are created and whenever settings change."""
    app = QApplication.instance()
    if app is None:
        return
    theme = settings.get("general.theme")
    style = DEEP_OCEAN_STYLE if theme == "ocean" else DARK_STYLE if theme == "dark" else LIGHT_STYLE
    app.setFont(companion_ui_font(int(settings.get("general.font_size", 14))))
    app.setStyleSheet(style)

OCEAN_STYLE = """
QWidget {
  background-color: #EEF5F8;
  color: #29485B;
  font-family: "Microsoft JhengHei UI", "Microsoft YaHei UI";
}
QMainWindow, QStackedWidget { background-color: #EEF5F8; }
QToolTip {
  background-color: #F8FBFC; color: #29485B;
  border: 1px solid #BED3DE; padding: 5px; border-radius: 5px;
}
QListWidget, QTableWidget, QTextEdit, QTextBrowser, QLineEdit,
QSpinBox, QDoubleSpinBox, QTimeEdit, QDateTimeEdit, QComboBox {
  background-color: #F9FBFC;
  color: #29485B;
  border: 1px solid #C6D9E2;
  border-radius: 8px;
  padding: 6px;
  selection-background-color: #C8E0EC;
  selection-color: #213E50;
}
QLineEdit:focus, QTextEdit:focus, QComboBox:focus,
QSpinBox:focus, QDoubleSpinBox:focus, QTimeEdit:focus, QDateTimeEdit:focus {
  border: 2px solid #78AAC8;
}
QPushButton {
  background-color: #F8FBFC;
  color: #355A70;
  border: 1px solid #BFD3DE;
  padding: 8px 14px;
  border-radius: 8px;
  font-weight: 500;
}
QPushButton:hover { background-color: #E6F0F5; border-color: #91B6CB; }
QPushButton:pressed { background-color: #D8E8F0; }
QPushButton:disabled { background-color: #EDF2F4; color: #9BAAB2; border-color: #D9E3E8; }
#primaryButton { background-color: #609CC2; border-color: #609CC2; color: #FFFFFF; font-weight: 600; }
#primaryButton:hover { background-color: #4E8EB7; border-color: #4E8EB7; }
#sectionTitle { color: #315B73; font-size: 20px; font-weight: 700; padding: 5px 0; }
#nav {
  background-color: #DDEAF0;
  color: #3B5C6F;
  border: 0;
  border-right: 1px solid #C3D6E0;
  border-radius: 0;
  padding: 10px 7px;
}
#nav::item { padding: 13px 12px; margin: 3px 2px; border-radius: 9px; }
#nav::item:hover { background-color: #CEDFE7; }
#nav::item:selected { background-color: #BCD7E5; color: #294B5E; font-weight: 600; }
QTabWidget::pane { background-color: #F9FBFC; border: 1px solid #C7D9E2; border-radius: 9px; top: -1px; }
QTabBar::tab {
  background-color: #E4EEF3; color: #5A7483;
  border: 1px solid #C7D9E2; padding: 9px 16px;
  margin-right: 3px; border-top-left-radius: 8px; border-top-right-radius: 8px;
}
QTabBar::tab:hover { background-color: #D6E6EE; }
QTabBar::tab:selected { background-color: #F9FBFC; color: #477C9B; font-weight: 600; border-bottom-color: #F9FBFC; }
QHeaderView::section {
  background-color: #DCEAF0; color: #466577;
  padding: 8px; border: 0; border-right: 1px solid #C3D6E0; font-weight: 600;
}
QTableWidget { gridline-color: #DCE7EC; alternate-background-color: #F2F7F9; }
QCheckBox { spacing: 7px; background: transparent; }
QCheckBox::indicator { width: 17px; height: 17px; }
QScrollBar:vertical { background: #E7F0F4; width: 11px; margin: 2px; border-radius: 5px; }
QScrollBar::handle:vertical { background: #AFCAD8; min-height: 28px; border-radius: 5px; }
QScrollBar::handle:vertical:hover { background: #8FB4C8; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QMenu { background-color: #F9FBFC; border: 1px solid #C6D9E2; padding: 6px; }
QMenu::item { padding: 8px 24px 8px 12px; border-radius: 6px; }
QMenu::item:selected { background-color: #D7E7EE; color: #31566C; }
QStatusBar { background-color: #E1EDF2; color: #607985; border-top: 1px solid #CBDDE5; }
"""


class MainWindow(QMainWindow):
    def __init__(self, database: Database, settings: Settings) -> None:
        super().__init__()
        self.database = database
        self.settings = settings
        self.presence = PresenceService(settings)
        self.activity = ActivityService(settings)
        self.chat_service = ChatService(database, settings, self.activity, self.presence)
        self.auto_discussion = AutoDiscussionService(self.chat_service, settings)
        self.screen_ocr = ScreenOcrService()
        self.files = FileService()
        self.images = ImageService()
        self.tts = TTSService(settings)
        self.pool = QThreadPool.globalInstance()
        self._workers: set[FunctionWorker] = set()
        self._dialogs: set[QMessageBox] = set()
        self._request_generation = 0
        self._really_quit = False
        self._screen_preview: ScreenPreviewDialog | None = None
        self._file_preview: FilePreviewDialog | None = None
        self._image_preview: ImagePreviewDialog | None = None
        self._capture_window_was_visible = False
        self._capture_pet_was_visible = False
        self._discussion_running = False
        self._game_chat_last: dict[str, float] = {}
        self._auto_discussion_dialog: AutoDiscussionDialog | None = None
        self.setWindowTitle(f"{settings.get('persona.name')} · {DISPLAY_NAME}")
        self.resize(int(settings.get("general.window_width")), int(settings.get("general.window_height")))
        self.setMinimumSize(880, 600)
        self._build_ui()
        self.observation_indicator = QLabel("安全观察：已关闭")
        self.observation_indicator.setStyleSheet(
            "padding: 3px 8px; color: #607985; background: rgba(255,255,255,0.35); border-radius: 7px;"
        )
        self.statusBar().addPermanentWidget(self.observation_indicator)
        self.tts.status.connect(self.statusBar().showMessage)
        self.tts.error.connect(self._show_error)
        self._build_tray()
        self.pet = DesktopPet(settings)
        self.pet.open_chat_requested.connect(self.show_from_tray)
        self.pet.hidden_by_user.connect(self._pet_hidden)
        if self.settings.get("desktop_pet.enabled", True):
            self.pet.show_pet()
        self.notification = NotificationService(self.tray)
        self.scheduler = SchedulerService(database, settings, self.chat_service)
        self.scheduler.proactive_ready.connect(self._proactive_ready)
        self.scheduler.error.connect(self._show_error)
        self.scheduler.status.connect(
            lambda message: self.statusBar().showMessage(message, 5000)
        )
        self.activity.changed.connect(self._activity_changed)
        self.activity.game_changed.connect(self._game_changed)
        self._activity_changed(self.activity.state or "安全观察：已关闭")
        self.scheduler.start()
        self.activity.start()
        self.apply_theme()

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        self.nav = QListWidget()
        self.nav.setObjectName("nav")
        self.nav.setFixedWidth(170)
        self.pages = QStackedWidget()
        self.chat_page = ChatPage(self.database, self.settings)
        self.schedule_page = SchedulePage(self.database)
        self.memory_page = MemoryPage(self.database)
        self.settings_page = SettingsPage(self.settings)
        for label, page in (
            ("💬  聊天", self.chat_page),
            ("⏰  排程管理", self.schedule_page),
            ("🧠  記憶管理", self.memory_page),
            ("⚙  設定", self.settings_page),
        ):
            self.nav.addItem(QListWidgetItem(label))
            self.pages.addWidget(page)
        self.nav.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.nav.setCurrentRow(0)
        layout.addWidget(self.nav)
        layout.addWidget(self.pages, 1)
        self.chat_page.send_message.connect(self.send_message)
        self.chat_page.new_conversation.connect(self.new_conversation)
        self.chat_page.delete_conversation.connect(self.delete_conversation)
        self.chat_page.clear_conversation.connect(self.clear_conversation)
        self.chat_page.regenerate.connect(self.regenerate)
        self.chat_page.stop_generation.connect(self.stop_generation)
        self.chat_page.screen_capture_requested.connect(self.capture_screen)
        self.chat_page.image_select_requested.connect(self.select_image_for_chat)
        self.chat_page.image_clipboard_received.connect(self.receive_clipboard_image)
        self.chat_page.image_paths_received.connect(self.receive_image_paths)
        self.chat_page.provider_changed.connect(self.switch_provider)
        self.chat_page.model_changed.connect(self.switch_model)
        self.chat_page.file_read_requested.connect(self.select_file_for_chat)
        self.chat_page.save_reply_requested.connect(self.save_latest_reply)
        self.chat_page.auto_discussion_requested.connect(self.open_auto_discussion)
        self.settings_page.saved.connect(self._settings_saved)
        self.settings_page.test_requested.connect(self.test_connection)
        self.settings_page.speak_test_requested.connect(self.speak)
        self.settings_page.observation_pick_requested.connect(self.pick_observation_target)

    def _build_tray(self) -> None:
        icon_path = Path(__file__).resolve().parents[1] / "resources" / "whale-icon.ico"
        icon = QIcon(str(icon_path))
        if icon.isNull():
            icon = self.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon)
        self.setWindowIcon(icon)
        self.tray = QSystemTrayIcon(icon, self)
        self.tray.setToolTip(DISPLAY_NAME)
        menu = QMenu()
        open_action = menu.addAction("開啟主視窗")
        self.pause_action = menu.addAction("暫停主動訊息")
        self.quiet_action = menu.addAction("開啟勿擾模式")
        self.activity_action = menu.addAction("暫停活動感知")
        self.pet_action = menu.addAction(
            "隱藏桌寵" if self.settings.get("desktop_pet.enabled", True) else "顯示桌寵"
        )
        if self.settings.get("proactive.paused", False):
            self.pause_action.setText("恢復主動訊息")
        if self.settings.get("quiet.manual", False):
            self.quiet_action.setText("關閉勿擾模式")
        if not self.settings.get("activity.enabled", False):
            self.activity_action.setText("開啟活動感知")
        menu.addSeparator()
        speak_action = menu.addAction("立即讓 AI 主動說一句話")
        settings_action = menu.addAction("設定")
        menu.addSeparator()
        quit_action = menu.addAction("完全退出")
        open_action.triggered.connect(self.show_from_tray)
        self.pause_action.triggered.connect(self.toggle_pause)
        self.quiet_action.triggered.connect(self.toggle_quiet)
        self.activity_action.triggered.connect(self.toggle_activity)
        self.pet_action.triggered.connect(self.toggle_pet)
        speak_action.triggered.connect(lambda: self.scheduler.trigger("使用者從系統匣要求主動說話"))
        settings_action.triggered.connect(self.open_settings)
        quit_action.triggered.connect(self.quit_application)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda reason: self.show_from_tray() if reason == QSystemTrayIcon.ActivationReason.Trigger else None)
        self.tray.messageClicked.connect(self.show_from_tray)
        self.tray.show()

    def apply_theme(self) -> None:
        apply_application_theme(self.settings)

    def send_message(self, text: str) -> None:
        conversation_id = self.chat_page.current_conversation_id
        if not conversation_id:
            return
        transition = self.presence.observe_user_message(text)
        self.pet.record_user_interaction(text)
        if (
            transition is not None
            and transition.changed
            and transition.current == PRESENCE_HOME
            and transition.previous != PRESENCE_HOME
        ):
            self.pet.play_action("welcome_home", transient_seconds=7)
        self.database.add_message(conversation_id, "user", text)
        self.chat_page.refresh_conversations(select_id=conversation_id)
        self._start_reply(conversation_id)

    def open_auto_discussion(self) -> None:
        if self._auto_discussion_dialog is not None:
            self._auto_discussion_dialog.show()
            self._auto_discussion_dialog.raise_()
            self._auto_discussion_dialog.activateWindow()
            return
        dialog = AutoDiscussionDialog(self)
        self._auto_discussion_dialog = dialog
        dialog.login_requested.connect(lambda box=dialog: self._begin_codex_login(box))
        dialog.start_requested.connect(self.start_auto_discussion)
        dialog.finished.connect(lambda _result, box=dialog: self._clear_auto_discussion_dialog(box))
        dialog.show()
        self._check_codex_account(dialog)

    def _clear_auto_discussion_dialog(self, dialog: AutoDiscussionDialog) -> None:
        if self._auto_discussion_dialog is dialog:
            self._auto_discussion_dialog = None
        dialog.deleteLater()

    def _check_codex_account(self, dialog: AutoDiscussionDialog) -> None:
        dialog.set_checking("正在检查 Codex 登录状态…")
        worker = FunctionWorker(self.auto_discussion.check_account)

        def completed(value: object) -> None:
            if self._auto_discussion_dialog is not dialog:
                return
            state = value if isinstance(value, CodexAccountState) else CodexAccountState(False, str(value))
            dialog.set_account_state(state.ready, state.message)

        def failed(message: str) -> None:
            if self._auto_discussion_dialog is dialog:
                dialog.set_account_state(False, message)

        worker.signals.result.connect(completed)
        worker.signals.error.connect(failed)
        self._run_worker(worker)

    def _begin_codex_login(self, dialog: AutoDiscussionDialog) -> None:
        dialog.set_checking("正在建立官方 ChatGPT 登录页面…")
        worker = FunctionWorker(self.auto_discussion.begin_chatgpt_login)

        def completed(value: object) -> None:
            if self._auto_discussion_dialog is not dialog:
                return
            if not isinstance(value, CodexLoginInfo):
                dialog.set_account_state(False, "Codex 登录资料格式不正确，请重新开启程序后再试。")
                return
            dialog.set_login_info(value.verification_url, value.user_code)
            QDesktopServices.openUrl(QUrl(value.verification_url))
            self._wait_for_codex_login(dialog)

        def failed(message: str) -> None:
            if self._auto_discussion_dialog is dialog:
                dialog.set_account_state(False, message)

        worker.signals.result.connect(completed)
        worker.signals.error.connect(failed)
        self._run_worker(worker)

    def _wait_for_codex_login(self, dialog: AutoDiscussionDialog) -> None:
        worker = FunctionWorker(self.auto_discussion.wait_for_login)

        def completed(value: object) -> None:
            if self._auto_discussion_dialog is not dialog:
                return
            state = value if isinstance(value, CodexAccountState) else CodexAccountState(False, str(value))
            dialog.set_account_state(state.ready, state.message)

        def failed(message: str) -> None:
            if self._auto_discussion_dialog is dialog:
                dialog.set_account_state(False, message)

        worker.signals.result.connect(completed)
        worker.signals.error.connect(failed)
        self._run_worker(worker)

    def start_auto_discussion(self, topic: str, mode: str, rounds: int) -> None:
        if self._discussion_running:
            return
        request = DiscussionRequest(topic, mode, rounds).validated()
        if self._auto_discussion_dialog is not None:
            self._auto_discussion_dialog.accept()

        title = f"汐汐 × Codex：{request.topic[:22]}"
        conversation_id = self.database.create_conversation(title)
        self.database.add_message(
            conversation_id,
            "user",
            f"【自动讨论主题】\n{request.topic}\n\n回合上限：{request.rounds}",
        )
        self.chat_page.refresh_conversations(select_id=conversation_id)
        self._discussion_running = True
        self.chat_page.set_busy(True, f"自动讨论准备中 · 共 {request.rounds} 轮…")
        worker = AutoDiscussionWorker(self.auto_discussion, request)
        final_status = {"text": "自动讨论已结束。"}

        def message_ready(value: object) -> None:
            if not isinstance(value, DiscussionMessage):
                return
            self.database.add_message(
                conversation_id,
                "assistant",
                f"**{value.speaker}：**\n\n{value.text}",
            )
            self.chat_page.refresh_conversations(select_id=conversation_id)
            if value.speaker == "汐汐":
                self.pet.react_to_text(value.text)
            elif value.speaker == "汐汐・整理":
                if self.settings.get("tts.enabled") and not self.settings.get("tts.proactive_only"):
                    self.speak(value.text)
            self.chat_page.status_label.setText(
                f"第 {value.round_index}/{value.total_rounds} 轮 · {value.speaker} 已发言"
                if value.speaker != "汐汐・整理"
                else "正在完成讨论整理…"
            )

        def completed(value: object) -> None:
            result = value if isinstance(value, DiscussionResult) else None
            if result is None:
                return
            final_status["text"] = (
                "自动讨论已停止，已保留完成的发言。"
                if result.stopped
                else f"自动讨论完成 · {result.completed_rounds} 轮"
            )

        def failed(message: str) -> None:
            final_status["text"] = "自动讨论发生错误。"
            self.pet.set_expression("worried", transient_seconds=20)
            self._show_error(message)

        def finished() -> None:
            self._discussion_running = False
            self.chat_page.set_busy(False, final_status["text"])

        worker.signals.message.connect(message_ready)
        worker.signals.result.connect(completed)
        worker.signals.error.connect(failed)
        worker.signals.finished.connect(finished)
        self._run_worker(worker)

    def capture_screen(self) -> None:
        if self._screen_preview is not None:
            self._screen_preview.raise_()
            self._screen_preview.activateWindow()
            return
        self.chat_page.screen_button.setEnabled(False)
        self.statusBar().showMessage("正在準備截取滑鼠所在螢幕…")
        self._capture_window_was_visible = self.isVisible()
        self._capture_pet_was_visible = self.pet.isVisible()
        self.hide()
        self.pet.hide()
        QTimer.singleShot(600, self._take_screen_capture)

    def select_file_for_chat(self) -> None:
        selected, _filter = QFileDialog.getOpenFileName(
            self,
            "选择要交给汐汐读取的文件",
            QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation),
            FILE_DIALOG_FILTER,
        )
        if not selected:
            return
        self.chat_page.set_busy(True, "正在本机只读提取文件文字…")
        worker = FunctionWorker(self.files.read, selected)

        def completed(value: object) -> None:
            if not isinstance(value, FileContent):
                self._show_error("文件读取结果无效。")
                return
            self.chat_page.set_busy(False)
            dialog = FilePreviewDialog(value, self)
            self._file_preview = dialog
            dialog.accepted.connect(
                lambda item=value, box=dialog: self.send_file_to_chat(item, box.focus_request())
            )
            dialog.finished.connect(lambda _result, box=dialog: self._clear_file_preview(box))
            dialog.open()

        def failed(message: str) -> None:
            self._show_error(message)

        worker.signals.result.connect(completed)
        worker.signals.error.connect(failed)
        worker.signals.finished.connect(lambda: self.chat_page.set_busy(False))
        self._run_worker(worker)

    def _clear_file_preview(self, dialog: FilePreviewDialog) -> None:
        if self._file_preview is dialog:
            self._file_preview = None
        dialog.deleteLater()

    def send_file_to_chat(self, content: FileContent, focus: str) -> None:
        self.send_message(build_file_prompt(content, focus))

    def select_image_for_chat(self) -> None:
        selected, _filter = QFileDialog.getOpenFileName(
            self,
            "选择要交给汐汐查看的图片",
            QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation),
            IMAGE_DIALOG_FILTER,
        )
        if selected:
            self._prepare_image_file(selected)

    def receive_image_paths(self, paths: list[str]) -> None:
        if not paths:
            return
        if len(paths) > 1:
            self.statusBar().showMessage("目前每次分析一张图片，已选取拖入的第一张。", 5000)
        self._prepare_image_file(paths[0])

    def receive_clipboard_image(self, image: object) -> None:
        if not isinstance(image, QImage):
            self._show_error("剪贴板图片格式无效。")
            return
        try:
            prepared = self.images.prepare_image(image, "clipboard.png", prefer_png=True)
        except ImageReadError as exc:
            self._show_error(str(exc))
            return
        self._open_image_preview(prepared)

    def _prepare_image_file(self, selected: str) -> None:
        self.chat_page.set_busy(True, "正在本机读取并缩放图片…")
        worker = FunctionWorker(self.images.read_file, selected)

        def completed(value: object) -> None:
            if not isinstance(value, PreparedImage):
                self._show_error("图片读取结果无效。")
                return
            self.chat_page.set_busy(False)
            self._open_image_preview(value)

        worker.signals.result.connect(completed)
        worker.signals.error.connect(self._show_error)
        worker.signals.finished.connect(lambda: self.chat_page.set_busy(False))
        self._run_worker(worker)

    def _open_image_preview(self, image: PreparedImage) -> None:
        if self._image_preview is not None:
            self._image_preview.close()
        provider_id = str(self.settings.get("api.provider", "deepseek"))
        dialog = ImagePreviewDialog(
            image,
            provider_template(provider_id).label,
            provider_supports_image_input(provider_id),
            self.chat_page.input.toPlainText().strip(),
            self,
        )
        self._image_preview = dialog
        dialog.accepted.connect(
            lambda item=image, box=dialog: self.send_image_to_chat(item, box.focus_request())
        )
        dialog.finished.connect(lambda _result, box=dialog: self._clear_image_preview(box))
        dialog.open()

    def _clear_image_preview(self, dialog: ImagePreviewDialog) -> None:
        if self._image_preview is dialog:
            self._image_preview = None
        dialog.deleteLater()

    def send_image_to_chat(self, image: PreparedImage, focus: str) -> None:
        self.chat_page.input.clear()
        prompt = focus or "请仔细看看这张图片，告诉我你观察到的重点。"
        self._submit_prepared_image(image, prompt, f"图片附件：{image.name}")

    def save_latest_reply(self) -> None:
        conversation_id = self.chat_page.current_conversation_id
        rows = self.database.messages(conversation_id) if conversation_id else []
        latest = next((row["content"] for row in reversed(rows) if row["role"] == "assistant"), "")
        if not latest:
            self._show_info("没有可保存的回复", "目前对话还没有汐汐的回复。")
            return
        documents = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        selected, _filter = QFileDialog.getSaveFileName(
            self,
            "将汐汐的回复另存为",
            str(Path(documents) / "xixi-reply.md"),
            "Markdown (*.md);;纯文字 (*.txt)",
        )
        if not selected:
            return
        try:
            Path(selected).write_text(str(latest), encoding="utf-8")
        except OSError as exc:
            self._show_error(f"无法保存文件：{exc}")
            return
        self.statusBar().showMessage(f"汐汐的回复已保存到 {selected}", 5000)

    def _take_screen_capture(self) -> None:
        application, title = foreground_window()
        if application and self.activity.is_excluded(application, title):
            self._restore_after_capture()
            self.chat_page.screen_button.setEnabled(True)
            self.statusBar().clearMessage()
            self._show_info("已保護敏感畫面", "目前視窗符合敏感應用或標題排除規則，因此沒有截圖。")
            return
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        screenshot = screen.grabWindow(0) if screen is not None else QPixmap()
        self._restore_after_capture()
        self.chat_page.screen_button.setEnabled(True)
        self.statusBar().clearMessage()
        if screenshot.isNull():
            self._show_error("無法截取目前螢幕，可能是安全桌面或螢幕暫時不可用。")
            return
        provider_id = str(self.settings.get("api.provider", "deepseek"))
        dialog = ScreenPreviewDialog(
            screenshot,
            application,
            title,
            provider_template(provider_id).label,
            provider_supports_image_input(provider_id),
            self,
        )
        self._screen_preview = dialog
        dialog.accepted.connect(
            lambda image=screenshot, app=application, window_title=title, box=dialog:
            self._analyze_screen_capture(image, app, window_title, box.focus_request())
        )
        dialog.finished.connect(lambda _result: self._clear_screen_preview(dialog))
        dialog.open()

    def _restore_after_capture(self) -> None:
        if self._capture_window_was_visible:
            self.showNormal()
            self.raise_()
            self.activateWindow()
        if self._capture_pet_was_visible and self.settings.get("desktop_pet.enabled", True):
            self.pet.show_pet()

    def _clear_screen_preview(self, dialog: ScreenPreviewDialog) -> None:
        if self._screen_preview is dialog:
            self._screen_preview = None
        dialog.deleteLater()

    def _analyze_screen_capture(self, screenshot: QPixmap, application: str, title: str, focus: str) -> None:
        try:
            image = self.images.prepare_image(
                screenshot.toImage(), "screen-capture.png", prefer_png=True
            )
        except ImageReadError as exc:
            self._show_error(str(exc))
            return
        parts = [
            "我手动确认让你查看这张屏幕截图。",
            f"前景应用：{application or '未知'}",
        ]
        if title:
            parts.append(f"窗口标题：{title}")
        if focus:
            parts.append(f"请特别留意：{focus}")
        parts.append("请只根据截图中实际可见的内容回答；看不清楚时请明确说明，不要猜测。")
        self._submit_prepared_image(image, "\n".join(parts), "屏幕截图")

    def _submit_prepared_image(self, image: PreparedImage, prompt: str, source_label: str) -> None:
        provider_id = str(self.settings.get("api.provider", "deepseek"))
        if not provider_supports_image_input(provider_id):
            self._analyze_image_with_ocr(image, prompt, source_label)
            return
        conversation_id = self.chat_page.current_conversation_id
        if not conversation_id:
            return
        display = f"{prompt}\n\n[{source_label}（原图仅本次发送，未保存）]"
        self.pet.record_user_interaction(prompt)
        self.database.add_message(conversation_id, "user", display)
        self.chat_page.refresh_conversations(select_id=conversation_id)
        self._start_reply(conversation_id, image=image, image_prompt=prompt)

    def _analyze_image_with_ocr(
        self,
        image: PreparedImage,
        prompt: str,
        source_label: str,
    ) -> None:
        self.chat_page.set_busy(True, "当前模型不接收图片，正在使用 Windows 本机 OCR…")
        worker = FunctionWorker(self.screen_ocr.extract_text, image.data)
        forwarded = {"value": False}

        def completed(value: object) -> None:
            recognized = str(value).strip()
            if not recognized:
                self._show_info(
                    "沒有辨識到文字",
                    "当前模型不支持原图输入，而且本机 OCR 没有辨识到文字。可切换到 GPT、Gemini 或 Claude 后重新发送图片。",
                )
                return
            parts = [
                prompt,
                f"【{source_label}；原图没有上传】",
            ]
            parts.extend(
                (
                    "Windows 本机 OCR 识别到的可见文字：",
                    recognized,
                    "请根据这些可见文字协助我；如果信息不足，请明确说明，不要猜测截图中未识别出的图像内容。",
                )
            )
            forwarded["value"] = True
            self.chat_page.set_busy(False)
            self.send_message("\n".join(parts))

        def failed(message: str) -> None:
            self._show_error(f"本機 OCR 失敗：{message}")

        def finished() -> None:
            if not forwarded["value"]:
                self.chat_page.set_busy(False)

        worker.signals.result.connect(completed)
        worker.signals.error.connect(failed)
        worker.signals.finished.connect(finished)
        self._run_worker(worker)

    def _start_reply(
        self,
        conversation_id: int,
        *,
        image: PreparedImage | None = None,
        image_prompt: str = "",
    ) -> None:
        self._request_generation += 1
        token = self._request_generation
        self.chat_page.set_busy(True, "AI 正在思考…")
        worker = (
            FunctionWorker(self.chat_service.reply_with_image, conversation_id, image_prompt, image)
            if image is not None
            else FunctionWorker(self.chat_service.reply, conversation_id)
        )

        def completed(value: object) -> None:
            if token != self._request_generation:
                return
            reply = value if isinstance(value, ChatReply) else ChatReply(str(value), "neutral")
            text = reply.text
            self.database.add_message(conversation_id, "assistant", text)
            self.chat_page.refresh_conversations(select_id=conversation_id)
            self._apply_pet_emotion(reply.emotion, text)
            if self.settings.get("tts.enabled") and not self.settings.get("tts.proactive_only"):
                self.speak(text, reply.emotion)

        def failed(message: str) -> None:
            if token == self._request_generation:
                self.pet.set_expression("worried", transient_seconds=20)
                self._show_error(message)

        def finished() -> None:
            if token == self._request_generation:
                self.chat_page.set_busy(False)

        worker.signals.result.connect(completed)
        worker.signals.error.connect(failed)
        worker.signals.finished.connect(finished)
        self._run_worker(worker)

    def stop_generation(self) -> None:
        if self._discussion_running:
            self.auto_discussion.request_stop()
            self.chat_page.status_label.setText("正在停止自动讨论；当前请求结束后不会继续下一轮…")
            worker = FunctionWorker(self.auto_discussion.interrupt_active_turn)
            self._run_worker(worker)
            return
        # httpx cannot safely abort its worker thread; invalidate its result instead.
        self._request_generation += 1
        self.chat_page.set_busy(False, "已停止；逾時前的回覆將被忽略。")

    def regenerate(self) -> None:
        conversation_id = self.chat_page.current_conversation_id
        rows = self.database.messages(conversation_id)
        if not rows or not any(row["role"] == "user" for row in rows):
            return
        latest_user = next((row for row in reversed(rows) if row["role"] == "user"), None)
        if latest_user is not None and "原图仅本次发送，未保存" in latest_user["content"]:
            self._show_info("需要重新附加图片", "为保护隐私，原图没有保存在聊天记录中；请重新贴上或选择图片。")
            return
        if rows[-1]["role"] == "assistant":
            self.database.execute("DELETE FROM messages WHERE id=?", (rows[-1]["id"],))
        self.chat_page.refresh_messages()
        self._start_reply(conversation_id)

    def new_conversation(self) -> None:
        new_id = self.database.create_conversation()
        self.chat_page.refresh_conversations(select_id=new_id)

    def delete_conversation(self, conversation_id: int) -> None:
        if QMessageBox.question(self, "刪除對話", "確定刪除此對話及其所有訊息？") == QMessageBox.StandardButton.Yes:
            self.database.delete_conversation(conversation_id)
            self.chat_page.refresh_conversations()

    def clear_conversation(self, conversation_id: int) -> None:
        if conversation_id and QMessageBox.question(self, "清除對話", "確定清除目前所有訊息？") == QMessageBox.StandardButton.Yes:
            self.database.clear_messages(conversation_id)
            self.chat_page.refresh_messages()

    def _proactive_ready(
        self, message: str, reason: str, emotion: str, content_kind: str
    ) -> None:
        LOGGER.info("主動訊息已產生，原因=%s", reason)
        self.chat_page.refresh_conversations()
        if content_kind == CONTENT_DIALOGUE:
            self.notification.notify(self.settings.get("persona.name"), message)
        self._apply_pet_emotion(emotion, message)
        if self.settings.get("tts.enabled") and content_kind == CONTENT_DIALOGUE:
            self.speak(message, emotion)

    def _game_changed(self, game_name: str, outfit_theme: str) -> None:
        outfit_enabled = bool(self.settings.get("activity.game_outfit_enabled", True))
        self.pet.set_outfit(outfit_theme if outfit_enabled and game_name else "")
        if (
            not game_name
            or self.presence.is_away
            or not self.settings.get("activity.game_chat_enabled", True)
        ):
            return
        cooldown = max(15, int(self.settings.get("activity.game_chat_cooldown_minutes", 180)))
        last = self._game_chat_last.get(game_name, 0.0)
        if time.monotonic() - last < cooldown * 60:
            return
        QTimer.singleShot(45_000, lambda name=game_name: self._maybe_chat_about_game(name))

    def _maybe_chat_about_game(self, game_name: str) -> None:
        game = self.activity.current_game
        if (
            game is None
            or game.display_name != game_name
            or self.presence.is_away
            or not self.settings.get("activity.game_chat_enabled", True)
            or not self.scheduler.allowed()
        ):
            return
        cooldown = max(15, int(self.settings.get("activity.game_chat_cooldown_minutes", 180)))
        last = self._game_chat_last.get(game_name, 0.0)
        if time.monotonic() - last < cooldown * 60:
            return
        self._game_chat_last[game_name] = time.monotonic()
        self.scheduler.trigger(f"游戏识别：仓露正在玩《{game_name}》")

    def _apply_pet_emotion(self, emotion: str, fallback_text: str = "") -> None:
        if emotion not in PET_STATES:
            self.pet.react_to_text(fallback_text)
            return
        duration = 0 if emotion == "sleepy" else (8 if emotion in ACTION_STATES else 25)
        self.pet.set_expression(emotion, transient_seconds=duration)

    def speak(self, text: str, emotion: str = "neutral") -> None:
        self.tts.speak(text, emotion)

    def test_connection(self) -> None:
        provider_id = str(self.settings.get("api.provider", "deepseek"))
        self.statusBar().showMessage(f"正在测试 {provider_template(provider_id).label} 连线…")
        worker = FunctionWorker(self.chat_service.test_connection)
        worker.signals.result.connect(lambda value: self._show_info("連線成功", str(value)))
        worker.signals.error.connect(self._show_error)
        worker.signals.finished.connect(lambda: self.statusBar().clearMessage())
        self._run_worker(worker)

    def _run_worker(self, worker: Any) -> None:
        """Keep QRunnable alive until its queued Qt signals have completed."""
        worker.setAutoDelete(False)
        self._workers.add(worker)
        worker.signals.done.connect(self._release_worker)
        self.pool.start(worker)

    def _release_worker(self, worker: object) -> None:
        self._workers.discard(worker)

    def _show_info(self, title: str, message: str) -> None:
        self._show_async_message(QMessageBox.Icon.Information, title, message)

    def _show_error(self, message: str) -> None:
        LOGGER.error("%s", message)
        self._show_async_message(QMessageBox.Icon.Warning, DISPLAY_NAME, message)

    def _show_async_message(self, icon: QMessageBox.Icon, title: str, message: str) -> None:
        """Open without a nested event loop, avoiding worker teardown races."""
        dialog = QMessageBox(self)
        dialog.setIcon(icon)
        dialog.setWindowTitle(title)
        dialog.setText(message)
        dialog.setStandardButtons(QMessageBox.StandardButton.Ok)
        self._dialogs.add(dialog)
        dialog.finished.connect(lambda _result, box=dialog: self._dialogs.discard(box))
        dialog.open()

    def _settings_saved(self) -> None:
        self.setWindowTitle(f"{self.settings.get('persona.name')} · {DISPLAY_NAME}")
        self.activity.refresh_config()
        self._activity_changed(self.activity.state)
        self.pet.refresh_config()
        game = self.activity.current_game
        self.pet.set_outfit(
            game.outfit_theme
            if game is not None and self.settings.get("activity.game_outfit_enabled", True)
            else ""
        )
        self.chat_page.reload_background()
        self.chat_page.reload_provider_selector()
        self.chat_page.reload_model_selector()
        self.pet_action.setText("隱藏桌寵" if self.pet.isVisible() else "顯示桌寵")
        self.apply_theme()

    def switch_model(self, model_id: str) -> None:
        model_id = model_id.strip()
        provider_id = str(self.settings.get("api.provider", "deepseek"))
        if not model_id or model_id == profile_value(self.settings, provider_id, "model"):
            return
        self.settings.set(f"api.profiles.{provider_id}.model", model_id, save=False)
        self.settings.set("api.model", model_id)
        self.settings_page.set_model_selection(model_id)
        self.statusBar().showMessage(f"回复模型已切换为 {model_id}；下一次回复生效。", 4000)

    def switch_provider(self, provider_id: str) -> None:
        provider_id = provider_id.strip()
        if not provider_id or provider_id == self.settings.get("api.provider", "deepseek"):
            return
        template = provider_template(provider_id)
        base_url = profile_value(self.settings, provider_id, "base_url")
        model_id = profile_value(self.settings, provider_id, "model")
        self.settings.set("api.provider", provider_id, save=False)
        self.settings.set("api.base_url", base_url, save=False)
        self.settings.set("api.model", model_id)
        self.settings_page.set_provider_selection(provider_id)
        self.chat_page.reload_provider_selector()
        self.chat_page.reload_model_selector()
        self.statusBar().showMessage(
            f"API 平台已切换为 {template.label}；模型为 {model_id}。",
            5000,
        )

    def toggle_pause(self) -> None:
        paused = not bool(self.settings.get("proactive.paused"))
        self.settings.set("proactive.paused", paused)
        self.pause_action.setText("恢復主動訊息" if paused else "暫停主動訊息")
        self.statusBar().showMessage("主動訊息已暫停" if paused else "主動訊息已恢復", 3000)

    def toggle_quiet(self) -> None:
        quiet = not bool(self.settings.get("quiet.manual"))
        self.settings.set("quiet.manual", quiet)
        self.quiet_action.setText("關閉勿擾模式" if quiet else "開啟勿擾模式")
        self.statusBar().showMessage("勿擾模式已開啟" if quiet else "勿擾模式已關閉", 3000)

    def toggle_activity(self) -> None:
        enabled = not bool(self.settings.get("activity.enabled", False))
        self.settings.set("activity.enabled", enabled)
        self.activity.refresh_config()
        if enabled:
            self.activity.sample()
        self.activity_action.setText("暫停活動感知" if enabled else "開啟活動感知")
        message = "活動感知已開啟（仅保存于内存）" if enabled else "活動感知已關閉"
        self.statusBar().showMessage(message, 4000)

    def _activity_changed(self, message: str) -> None:
        self.settings_page.set_activity_status(message)
        self.observation_indicator.setText(message)
        if "敏感" in message or "失败" in message or "失敗" in message:
            color = "#A44B4B"
        elif "正在" in message or "已记录" in message or "已記錄" in message:
            color = "#C65F36"
        elif "关闭" in message or "關閉" in message:
            color = "#607985"
        else:
            color = "#2A6B8A"
        self.observation_indicator.setStyleSheet(
            f"padding: 3px 8px; color: {color}; background: rgba(255,255,255,0.42); border-radius: 7px;"
        )
        if hasattr(self, "tray"):
            self.tray.setToolTip(f"{DISPLAY_NAME}\n{message}")

    def pick_observation_target(self) -> None:
        self.statusBar().showMessage("主窗口将暂时隐藏，并选取原本位于前台的应用…", 2500)
        self.hide()
        QTimer.singleShot(1200, self._finish_observation_target_pick)

    def _finish_observation_target_pick(self) -> None:
        application, title = foreground_window()
        self.show_from_tray()
        self.nav.setCurrentRow(3)
        if not application:
            self._show_info("未选取应用", "没有检测到可读取的前台应用，请再试一次。")
            return
        if self.activity.is_excluded(application, title):
            self._show_info("已保护敏感应用", "该应用或窗口标题符合排除规则，不能加入观察名单。")
            return
        if "deepseekcompanion" in application.replace(" ", "").casefold():
            self._show_info("未选取应用", "不能把汐汐自己的窗口加入观察名单。")
            return
        self.settings_page.add_observation_target(application)
        self.statusBar().showMessage(
            f"已选择 {application}；检查设置后按“储存全部设置”即可开始。", 6000
        )

    def toggle_pet(self) -> None:
        if self.pet.isVisible():
            self.pet.hide()
            self.settings.set("desktop_pet.enabled", False)
            self.pet_action.setText("顯示桌寵")
            self.statusBar().showMessage("汐汐桌寵已隱藏，可從系統匣再次叫她出來。", 4000)
        else:
            self.settings.set("desktop_pet.enabled", True)
            self.pet.show_pet()
            self.pet_action.setText("隱藏桌寵")
            self.statusBar().showMessage("汐汐桌寵已出現在桌面。", 3000)

    def _pet_hidden(self) -> None:
        self.settings.set("desktop_pet.enabled", False)
        self.pet_action.setText("顯示桌寵")

    def open_settings(self) -> None:
        self.show_from_tray()
        self.settings_page.load()
        self.nav.setCurrentRow(3)

    def show_from_tray(self) -> None:
        # Reveal first. Database/UI refresh work must never prevent the native
        # window from being restored when launched or clicked in the tray.
        self.show()
        self.showNormal()
        self.setVisible(True)
        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen is not None and not screen.availableGeometry().intersects(self.frameGeometry()):
            target = screen.availableGeometry().center() - self.rect().center()
            self.move(target)
        self.raise_()
        self.activateWindow()
        restore_native_window(self)
        LOGGER.info(
            "主視窗已喚回 visible=%s minimized=%s geometry=%s",
            self.isVisible(),
            self.isMinimized(),
            self.geometry().getRect(),
        )
        QTimer.singleShot(0, self._refresh_after_show)

    def _refresh_after_show(self) -> None:
        self.nav.setCurrentRow(0)
        try:
            self.chat_page.refresh_messages()
            self.chat_page.scroll_to_latest()
        except Exception:
            LOGGER.exception("主視窗已顯示，但重新整理聊天記錄時發生錯誤")
            self.statusBar().showMessage("聊天記錄重新整理失敗；視窗仍可繼續使用。", 5000)

    def closeEvent(self, event: QCloseEvent) -> None:
        self.settings.set("general.window_width", self.width(), save=False)
        self.settings.set("general.window_height", self.height(), save=False)
        self.settings.save()
        if self._really_quit or not self.settings.get("general.close_to_tray", True):
            self.pet.persist_position()
            self.pet.hide()
            self.scheduler.stop()
            self.activity.stop()
            self.tts.shutdown()
            self.auto_discussion.close()
            event.accept()
            if not self._really_quit:
                QApplication.quit()
        else:
            event.ignore()
            self.hide()
            self.tray.showMessage(DISPLAY_NAME, "仍在背景執行排程與閒置偵測。", QSystemTrayIcon.MessageIcon.Information, 4000)

    def quit_application(self) -> None:
        self._really_quit = True
        self.pet.persist_position()
        self.pet.hide()
        self.scheduler.stop()
        self.activity.stop()
        self.tts.shutdown()
        self.auto_discussion.close()
        self.tray.hide()
        QApplication.quit()
