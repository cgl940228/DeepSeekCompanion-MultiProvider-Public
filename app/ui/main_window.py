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
from app.config.settings import DISPLAY_NAME, Settings, assistant_display_name, user_display_name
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
        LOGGER.exception("ÁÑ°Ê≥ïÂº∑Âà∂ÈÇÑÂéü Windows ‰∏ªË¶ñÁ™ó")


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
        self.setWindowTitle(f"{assistant_display_name(settings)} ¬∑ {DISPLAY_NAME}")
        self.resize(int(settings.get("general.window_width")), int(settings.get("general.window_height")))
        self.setMinimumSize(880, 600)
        self._build_ui()
        self.observation_indicator = QLabel("ÂÆâÂÖ®ËßÇÂØüÔºöÂ∑≤ÂÖ≥Èó≠")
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
        self._activity_changed(self.activity.state or "ÂÆâÂÖ®ËßÇÂØüÔºöÂ∑≤ÂÖ≥Èó≠")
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
            ("üí¨  ËÅäÂ§©", self.chat_page),
            ("‚è∞  ÊéíÁ®ãÁÆ°ÁêÜ", self.schedule_page),
            ("üß†  Ë®òÊÜ∂ÁÆ°ÁêÜ", self.memory_page),
            ("‚öô  Ë®≠ÂÆö", self.settings_page),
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
        icon_path = Path(__file__).resolve().parents[1] / "resources" / "whale-icon.ic€O<Í⁄$z{-ÆÈ‹j◊ùô]\õà\úŸYYà\úŸYö\’ò[Y

H[ŸHU[YJ
BÇàYàÿY
Ÿ[äHOàõ€ôNÇàõ›öY\ó⁄YH›äŸ[ãúŸ][ô‹ÀôŸ]
ò\Kúõ›öY\àãôY\ŸYZ»äJBàõ›öY\ó⁄[ô^HŸ[ãúõ›öY\ãôö[ô]Jõ›öY\ó⁄Y
BàŸ[ãúõ›öY\ãòõÿ⁄‘⁄Y€ò[ ùYJBàŸ[ãúõ›öY\ãúŸ]›\úô[ù[ô^
X^
õ›öY\ó⁄[ô^
JBàŸ[ãúõ›öY\ãòõÿ⁄‘⁄Y€ò[ ò[ŸJBàŸ[ãó€ÿY‹õ›öY\ó‹õŸö[Jõ›öY\ó⁄Y
BàŸ[ãù[\\ò]\ôKúŸ]ò[YJõÿ]
Ÿ[ãúŸ][ô‹ÀôŸ]
ò\Kù[\\ò]\ôHäJJBàŸ[ãõX^›⁄Ÿ[úÀúŸ]ò[YJ[ù
Ÿ[ãúŸ][ô‹ÀôŸ]
ò\KõX^›⁄Ÿ[ú»äJJBàŸ[ãù[Y[›]úŸ]ò[YJ[ù
Ÿ[ãúŸ][ô‹ÀôŸ]
ò\Kù[Y[›]äJJBàŸ[ãòZW€ò[YKúŸ]^
Ÿ[ãúŸ][ô‹ÀôŸ]
ú\ú€€òKõò[YHäJBàŸ[ãù\Ÿ\ó€ò[YKúŸ]^
Ÿ[ãúŸ][ô‹ÀôŸ]
ú\ú€€òKù\Ÿ\ó€ò[YHäJBàŸ[ãõ[ô›XYŸKúŸ]^
Ÿ[ãúŸ][ô‹ÀôŸ]
ú\ú€€òKõ[ô›XYŸHäJBàŸ[ãúﬁ\›[W‹õ€\úŸ]Z[ï^
Ÿ[ãúŸ][ô‹ÀôŸ]
ú\ú€€òKúﬁ\›[W‹õ€\äJBàŸ[ãúõÿX›]ôW‹õ€\úŸ]Z[ï^
Ÿ[ãúŸ][ô‹ÀôŸ]
ú\ú€€òKúõÿX›]ôW‹õ€\äJBàŸ[ãúõÿX›]ôWŸ[òXõYúŸ]⁄X⁄ŸY
õ€€
Ÿ[ãúŸ][ô‹ÀôŸ]
úõÿX›]ôKô[òXõYäJJBàŸ[ãöYWŸ[òXõYúŸ]⁄X⁄ŸY
õ€€
Ÿ[ãúŸ][ô‹ÀôŸ]
úõÿX›]ôKöYWŸ[òXõYäJJBàŸ[ãöYW€Z[ù]\ÀúŸ]ò[YJ[ù
Ÿ[ãúŸ][ô‹ÀôŸ]
úõÿX›]ôKöYW€Z[ù]\»äJJBàŸ[ãú›\ù\Ÿ[òXõYúŸ]⁄X⁄ŸY
õ€€
Ÿ[ãúŸ][ô‹ÀôŸ]
úõÿX›]ôKú›\ù\Ÿ[òXõYäJJBàŸ[ãú›\ù\ÿ€€€›€ãúŸ]ò[YJ[ù
Ÿ[ãúŸ][ô‹ÀôŸ]
úõÿX›]ôKú›\ù\ÿ€€€›€ó€Z[ù]\»ãç
JJBàŸ[ãúò[ô€WŸ[òXõYúŸ]⁄X⁄ŸY
õ€€
Ÿ[ãúŸ][ô‹ÀôŸ]
úõÿX›]ôKúò[ô€WŸ[òXõYäJJBàŸ[ãúò[ô€W‹›\ùúŸ][YJŸ[ãó›[YJŸ[ãúŸ][ô‹ÀôŸ]
úõÿX›]ôKúò[ô€W‹›\ùäJJBàŸ[ãúò[ô€WŸ[ôúŸ][YJŸ[ãó›[YJŸ[ãúŸ][ô‹ÀôŸ]
úõÿX›]ôKúò[ô€WŸ[ôäJJBàŸ[ãúò[ô€W€Z[ãúŸ]ò[YJ[ù
Ÿ[ãúŸ][ô‹ÀôŸ]
úõÿX›]ôKúò[ô€W€Z[ó€Z[ù]\»äJJBàŸ[ãúò[ô€W€X^úŸ]ò[YJ[ù
Ÿ[ãúŸ][ô‹ÀôŸ]
úõÿX›]ôKúò[ô€W€X^€Z[ù]\»äJJBàŸ[ãôZ[W€[Z]úŸ]ò[YJ[ù
Ÿ[ãúŸ][ô‹ÀôŸ]
úõÿX›]ôKôZ[W€[Z]äJJBàŸ[ãú]ZY]Ÿ[òXõYúŸ]⁄X⁄ŸY
õ€€
Ÿ[ãúŸ][ô‹ÀôŸ]
ú]ZY]ô[òXõYäJJBàŸ[ãú]ZY]‹›\ùúŸ][YJŸ[ãó›[YJŸ[ãúŸ][ô‹ÀôŸ]
ú]ZY]ú›\ùäJJBàŸ[ãú]ZY]Ÿ[ôúŸ][YJŸ[ãó›[YJŸ[ãúŸ][ô‹ÀôŸ]
ú]ZY]ô[ôäJJBàŸ[ãòX›]ö]WŸ[òXõYúŸ]⁄X⁄ŸY
õ€€
Ÿ[ãúŸ][ô‹ÀôŸ]
òX›]ö]Kô[òXõYäJJBàŸ[ãòX›]ö]Wÿ⁄]úŸ]⁄X⁄ŸY
õ€€
Ÿ[ãúŸ][ô‹ÀôŸ]
òX›]ö]Kö[ò€YW⁄[óÿ⁄]äJJBàŸ[ãòX›]ö]W›]\ÀúŸ]⁄X⁄ŸY
õ€€
Ÿ[ãúŸ][ô‹ÀôŸ]
òX›]ö]Kú⁄\ôW›⁄[ô›◊›]\»äJJBàŸ[ãòX›]ö]W‹ÿ[\KúŸ]ò[YJ[ù
Ÿ[ãúŸ][ô‹ÀôŸ]
òX›]ö]Kúÿ[\W‹ŸX€€ô»äJJBàŸ[ãòX›]ö]WŸÿ[YWŸ]X›[€ãúŸ]⁄X⁄ŸY
àõ€€
Ÿ[ãúŸ][ô‹ÀôŸ]
òX›]ö]Kôÿ[YWŸ]X›[€óŸ[òXõYãùYJJBà
BàŸ[ãòX›]ö]WŸÿ[YWÿ⁄]úŸ]⁄X⁄ŸY
àõ€€
Ÿ[ãúŸ][ô‹ÀôŸ]
òX›]ö]Kôÿ[YWÿ⁄]Ÿ[òXõYãùYJJBà
BàŸ[ãòX›]ö]WŸÿ[YWÿ€€€›€ãúŸ]ò[YJà[ù
Ÿ[ãúŸ][ô‹ÀôŸ]
òX›]ö]Kôÿ[YWÿ⁄]ÿ€€€›€ó€Z[ù]\»ãN
JBà
BàŸ[ãòX›]ö]W€ÿúŸ\ùò][€ãúŸ]⁄X⁄ŸY
õ€€
Ÿ[ãúŸ][ô‹ÀôŸ]
òX›]ö]KõÿúŸ\ùò][€óŸ[òXõYãò[ŸJJJBàŸ[ãòX›]ö]Wÿ[›ŸYÿ\ÀúŸ]^
›äŸ[ãúŸ][ô‹ÀôŸ]
òX›]ö]Kò[›ŸYÿ\»ãàäJJBàŸ[ãòX›]ö]W€ÿúŸ\ùò][€ó⁄[ù\ùò[úŸ]ò[YJà[ù
Ÿ[ãúŸ][ô‹ÀôŸ]
òX›]ö]KõÿúŸ\ùò][€ó⁄[ù\ùò[‹ŸX€€ô»ãÃ
JBà
BàŸ[ãòX›]ö]W‹ô][ù[€ãúŸ]ò[YJ[ù
Ÿ[ãúŸ][ô‹ÀôŸ]
òX›]ö]Kúô][ù[€ó€Z[ù]\»äJJBàŸ[ãòX›]ö]WŸ^€YY›\õ\ÀúŸ]Z[ï^
Ÿ[ãúŸ][ô‹ÀôŸ]
òX›]ö]Kô^€YY›\õ\»äJBàŸ[ãòX›]ö]WŸ^€YYÿ\ÀúŸ]^
Ÿ[ãúŸ][ô‹ÀôŸ]
òX›]ö]Kô^€YYÿ\»äJBàŸ[ãù◊Ÿ[òXõYúŸ]⁄X⁄ŸY
õ€€
Ÿ[ãúŸ][ô‹ÀôŸ]
ùÀô[òXõYäJJBàŸ[ãù◊‹õÿX›]ôKúŸ]⁄X⁄ŸY
õ€€
Ÿ[ãúŸ][ô‹ÀôŸ]
ùÀúõÿX›]ôW€€õHäJJBàòX⁄Ÿ[ô⁄[ô^HŸ[ãù◊ÿòX⁄Ÿ[ôôö[ô]JŸ[ãúŸ][ô‹ÀôŸ]
ùÀòòX⁄Ÿ[ôäJBàŸ[ãù◊ÿòX⁄Ÿ[ôúŸ]›\úô[ù[ô^
X^
òX⁄Ÿ[ô⁄[ô^
JBàŸ[ãù◊‹ò]KúŸ]ò[YJ[ù
Ÿ[ãúŸ][ô‹ÀôŸ]
ùÀúò]HäJJBàŸ[ãù◊›õ€[YKúŸ]ò[YJõÿ]
Ÿ[ãúŸ][ô‹ÀôŸ]
ùÀùõ€[YHäJJBàŸ[ãù◊›õ⁄XŸKúŸ]^
Ÿ[ãúŸ][ô‹ÀôŸ]
ùÀùõ⁄XŸHäJBàŸ[ãù◊›õﬁ‹Wÿ]]◊‹›\ùúŸ]⁄X⁄ŸY
õ€€
Ÿ[ãúŸ][ô‹ÀôŸ]
ùÀùõﬁ‹Wÿ]]◊‹›\ùäJJBàŸ[ãù◊›õﬁ‹W‹]€ãúŸ]^
Ÿ[ãúŸ][ô‹ÀôŸ]
ùÀùõﬁ‹W‹]€àäJBàŸ[ãù◊›õﬁ‹W›\õúŸ]^
Ÿ[ãúŸ][ô‹ÀôŸ]
ùÀùõﬁ‹W›\õäJBàŸ[ãù◊›õﬁ‹Wÿ€€ùõ€úŸ]Z[ï^
Ÿ[ãúŸ][ô‹ÀôŸ]
ùÀùõﬁ‹Wÿ€€ùõ€äJBàŸ[ãú]Ÿ[òXõYúŸ]⁄X⁄ŸY
õ€€
Ÿ[ãúŸ][ô‹ÀôŸ]
ô\⁄›‹‹]ô[òXõYãùYJJJBàŸ[ãú]›ÿ[ô\ãúŸ]⁄X⁄ŸY
õ€€
Ÿ[ãúŸ][ô‹ÀôŸ]
ô\⁄›‹‹]ùÿ[ô\óŸ[òXõYãùYJJJBàŸ[ãú]ÿZWŸ[[›[€ãúŸ]⁄X⁄ŸY
õ€€
Ÿ[ãúŸ][ô‹ÀôŸ]
ô\⁄›‹‹]òZWŸ[[›[€óÿ€€ùõ€ãùYJJJBàŸ[ãú]‹⁄^ôKúŸ]ò[YJ[ù
Ÿ[ãúŸ][ô‹ÀôŸ]
ô\⁄›‹‹]ú⁄^ôHãçÃ
JJBàŸ[ãú]ÿ[ö[X][€ó‹‹YYúŸ]ò[YJà[ù
Ÿ[ãúŸ][ô‹ÀôŸ]
ô\⁄›‹‹]ò[ö[X][€ó‹‹YY‹\òŸ[ùãL
JBà
BàŸ[ãú]€[›[€ó⁄[ù[ú⁄]KúŸ]ò[YJà[ù
Ÿ[ãúŸ][ô‹ÀôŸ]
ô\⁄›‹‹]õ[›[€ó⁄[ù[ú⁄]W‹\òŸ[ùãL
JBà
BàŸ[ãú]›ÿ[◊‹‹YYúŸ]ò[YJ[ù
Ÿ[ãúŸ][ô‹ÀôŸ]
ô\⁄›‹‹]ùÿ[◊‹‹YY‹^[»ãJJJBàŸ[ãú]›ÿ[ô\ó‹]\ŸKúŸ]ò[YJ[ù
Ÿ[ãúŸ][ô‹ÀôŸ]
ô\⁄›‹‹]ùÿ[ô\ó‹]\ŸW‹ŸX€€ô»ã
JJBàŸ[ãú]⁄YWÿX›[€ó⁄[ù\ùò[úŸ]ò[YJà[ù
Ÿ[ãúŸ][ô‹ÀôŸ]
ô\⁄›‹‹]öYWÿX›[€ó⁄[ù\ùò[‹ŸX€€ô»ãÃ JBà
Bàõ‹àX›[€ã€€ùõ€[àŸ[ãú]⁄€YWÿ[ö[X][€ó›ŸZY⁄Àö][\ 
NÇà€€ùõ€úŸ]ò[YJà[ù
Ÿ[ãúŸ][ô‹ÀôŸ]
àô\⁄›‹‹]ö€YWÿ[ö[X][€ó›ŸZY⁄ÀûÿX›[€üHã
JBà
BàŸ[ãú]‹€Y\ﬁûûãúŸ]⁄X⁄ŸY
õ€€
Ÿ[ãúŸ][ô‹ÀôŸ]
ô\⁄›‹‹]ú€Y\ﬁûûóŸ[òXõYãùYJJJBàŸ[ãú]⁄ôX[›\◊€Z[ù]\ÀúŸ]ò[YJ[ù
Ÿ[ãúŸ][ô‹ÀôŸ]
ô\⁄›‹‹]öôX[›\◊€Z[ù]\»ãJJJBàŸ[ãù[YKúŸ]›\úô[ù[ô^
X^
Ÿ[ãù[YKôö[ô]JŸ[ãúŸ][ô‹ÀôŸ]
ôŸ[ô\ò[ù[YHäJJJBàŸ[ãôõ€ù‹⁄^ôKúŸ]ò[YJ[ù
Ÿ[ãúŸ][ô‹ÀôŸ]
ôŸ[ô\ò[ôõ€ù‹⁄^ôHäJJBàŸ[ãò⁄]ÿòX⁄Ÿ‹õ›[ôŸ[òXõYúŸ]⁄X⁄ŸY
õ€€
Ÿ[ãúŸ][ô‹ÀôŸ]
ò⁄]òòX⁄Ÿ‹õ›[ôŸ[òXõYãùYJJJBàŸ[ãó‹ôYúô\⁄ÿ⁄]ÿòX⁄Ÿ‹õ›[ô 
BàŸ[X›YÿòX⁄Ÿ‹õ›[ôHŸ[ãúŸ][ô‹ÀôŸ]
ò⁄]òòX⁄Ÿ‹õ›[ô⁄[XYŸHãû^KZ€YKú›ô»äBàŸ[ãò⁄]ÿòX⁄Ÿ‹õ›[ôúŸ]›\úô[ù[ô^
X^
Ÿ[ãò⁄]ÿòX⁄Ÿ‹õ›[ôôö[ô]JŸ[X›YÿòX⁄Ÿ‹õ›[ô
JJBàŸ[ãò⁄]ÿòX⁄Ÿ‹õ›[ô€‹X⁄]KúŸ]ò[YJ[ù
Ÿ[ãúŸ][ô‹ÀôŸ]
ò⁄]òòX⁄Ÿ‹õ›[ô€‹X⁄]Hãç
JJBàŸ[ãò€‹ŸW›◊›ò^KúŸ]⁄X⁄ŸY
õ€€
Ÿ[ãúŸ][ô‹ÀôŸ]
ôŸ[ô\ò[ò€‹ŸW›◊›ò^HäJJBàŸ[ãò]]‹›\ùúŸ]⁄X⁄ŸY
õ€€
Ÿ[ãúŸ][ô‹ÀôŸ]
ôŸ[ô\ò[ò]]‹›\ùäJJBÇàYàÿ]ôJŸ[äHOàõ€ôNÇàYàõ›Ÿ[ãòò\ŸW›\õù^

Kú›ö\

Kú›\ù›⁄]

öŒãÀ»ãöãÀ»äJNÇàSY\‹ÿYŸPõﬁùÿ\õö[ô Ÿ[ã∫*+yk¶∫c+˙*©ãêTHò\ŸHTì9o·zh"9.ÈHŒãÀ»9¢%àãÀ»:e¢˙h+x‡ àäBàô]\õÇà[Ÿ[⁄YHŸ[ãúŸ[X›Y€[Ÿ[⁄Y

BàYàõ›[Ÿ[⁄YÇàSY\‹ÿYŸPõﬁùÿ\õö[ô Ÿ[ã∫*+yk¶∫c+˙*©ãπ™(yg¢˘d#yÈÏ9.#z Ôy..πÍn∏‡ àäBàô]\õÇàYàŸ[ãúò[ô€W€Z[ãùò[YJ
HàŸ[ãúò[ô€W€X^ùò[YJ
NÇàSY\‹ÿYŸPõﬁùÿ\õö[ô Ÿ[ã∫*+yk¶∫c+˙*©ã∫f™9™g˙*"π†k˘ß 9ÁÎze§˙f•9.#z Ôyi)˘•Ø9ß :em˙e§˙f•8‡ àäBàô]\õÇàûNÇàõ›öY\ó⁄YHŸ[ãò›\úô[ù‹õ›öY\ó⁄Y

BàYàŸ[ãò\W⁄Ÿ^Kù^

Kú›ö\

NÇàŸ]ÿ\W⁄Ÿ^JŸ[ãò\W⁄Ÿ^Kù^

Kõ›öY\ó⁄Y
BàŸ[ãò\W⁄Ÿ^Kò€X\ä
Bàò[Y\»H¬àò\Kúõ›öY\àéàõ›öY\ó⁄Yàò\Kòò\ŸW›\õéàŸ[ãòò\ŸW›\õù^

Kú›ö\

Kàò\Kõ[Ÿ[éà[Ÿ[⁄Yààò\KúõŸö[\Àû‹õ›öY\ó⁄YKòò\ŸW›\õéàŸ[ãòò\ŸW›\õù^

Kú›ö\

Kààò\KúõŸö[\Àû‹õ›öY\ó⁄YKõ[Ÿ[éà[Ÿ[⁄Yàò\Kù[\\ò]\ôHéàŸ[ãù[\\ò]\ôKùò[YJ
Kàò\KõX^›⁄Ÿ[ú»éàŸ[ãõX^›⁄Ÿ[úÀùò[YJ
Kàò\Kù[Y[›]éàŸ[ãù[Y[›]ùò[YJ
Kàú\ú€€òKõò[YHéàŸ[ãòZW€ò[YKù^

Kú›ö\

H‹àêRH9/&y/-ãàú\ú€€òKù\Ÿ\ó€ò[YHéàŸ[ãù\Ÿ\ó€ò[YKù^

Kú›ö\

Kàú\ú€€òKõ[ô›XYŸHéàŸ[ãõ[ô›XYŸKù^

Kú›ö\

H‹àπÓ`zjÂ9.+y•°»ãàú\ú€€òKúﬁ\›[W‹õ€\éàŸ[ãúﬁ\›[W‹õ€\ù‘Z[ï^

Kú›ö\

Kàú\ú€€òKúõÿX›]ôW‹õ€\éàŸ[ãúõÿX›]ôW‹õ€\ù‘Z[ï^

Kú›ö\

KàúõÿX›]ôKô[òXõYéàŸ[ãúõÿX›]ôWŸ[òXõYö\–⁄X⁄ŸY

KàúõÿX›]ôKöYWŸ[òXõYéàŸ[ãöYWŸ[òXõYö\–⁄X⁄ŸY

KàúõÿX›]ôKöYW€Z[ù]\»éàŸ[ãöYW€Z[ù]\Àùò[YJ
KàúõÿX›]ôKú›\ù\Ÿ[òXõYéàŸ[ãú›\ù\Ÿ[òXõYö\–⁄X⁄ŸY

KàúõÿX›]ôKú›\ù\ÿ€€€›€ó€Z[ù]\»éàŸ[ãú›\ù\ÿ€€€›€ãùò[YJ
KàúõÿX›]ôKúò[ô€WŸ[òXõYéàŸ[ãúò[ô€WŸ[òXõYö\–⁄X⁄ŸY

KàúõÿX›]ôKúò[ô€W‹›\ùéàŸ[ãúò[ô€W‹›\ùù[YJ
Kù‘›ö[ô íõ[HäKàúõÿX›]ôKúò[ô€WŸ[ôéàŸ[ãúò[ô€WŸ[ôù[YJ
Kù‘›ö[ô íõ[HäKàúõÿX›]ôKúò[ô€W€Z[ó€Z[ù]\»éàŸ[ãúò[ô€W€Z[ãùò[YJ
KàúõÿX›]ôKúò[ô€W€X^€Z[ù]\»éàŸ[ãúò[ô€W€X^ùò[YJ
KàúõÿX›]ôKôZ[W€[Z]éàŸ[ãôZ[W€[Z]ùò[YJ
Kàú]ZY]ô[òXõYéàŸ[ãú]ZY]Ÿ[òXõYö\–⁄X⁄ŸY

Kàú]ZY]ú›\ùéàŸ[ãú]ZY]‹›\ùù[YJ
Kù‘›ö[ô íõ[HäKàú]ZY]ô[ôéàŸ[ãú]ZY]Ÿ[ôù[YJ
Kù‘›ö[ô íõ[HäKàòX›]ö]Kô[òXõYéàŸ[ãòX›]ö]WŸ[òXõYö\–⁄X⁄ŸY

KàòX›]ö]Kö[ò€YW⁄[óÿ⁄]éàŸ[ãòX›]ö]Wÿ⁄]ö\–⁄X⁄ŸY

KàòX›]ö]Kú⁄\ôW›⁄[ô›◊›]\»éàŸ[ãòX›]ö]W›]\Àö\–⁄X⁄ŸY

KàòX›]ö]Kúÿ[\W‹ŸX€€ô»éàŸ[ãòX›]ö]W‹ÿ[\Kùò[YJ
KàòX›]ö]Kôÿ[YWŸ]X›[€óŸ[òXõYéàŸ[ãòX›]ö]WŸÿ[YWŸ]X›[€ãö\–⁄X⁄ŸY

KàòX›]ö]Kôÿ[YWÿ⁄]Ÿ[òXõYéàŸ[ãòX›]ö]WŸÿ[YWÿ⁄]ö\–⁄X⁄ŸY

KàòX›]ö]Kôÿ[YWÿ⁄]ÿ€€€›€ó€Z[ù]\»éàŸ[ãòX›]ö]WŸÿ[YWÿ€€€›€ãùò[YJ
KàòX›]ö]KõÿúŸ\ùò][€óŸ[òXõYéàŸ[ãòX›]ö]W€ÿúŸ\ùò][€ãö\–⁄X⁄ŸY

KàòX›]ö]Kò[›ŸYÿ\»éàŸ[ãòX›]ö]Wÿ[›ŸYÿ\Àù^

Kú›ö\

KàòX›]ö]KõÿúŸ\ùò][€ó⁄[ù\ùò[‹ŸX€€ô»éàŸ[ãòX›]ö]W€ÿúŸ\ùò][€ó⁄[ù\ùò[ùò[YJ
KàòX›]ö]Kúô][ù[€ó€Z[ù]\»éàŸ[ãòX›]ö]W‹ô][ù[€ãùò[YJ
KàòX›]ö]Kô^€YY›\õ\»éàŸ[ãòX›]ö]WŸ^€YY›\õ\Àù‘Z[ï^

Kú›ö\

KàòX›]ö]Kô^€YYÿ\»éàŸ[ãòX›]ö]WŸ^€YYÿ\Àù^

Kú›ö\

KàùÀô[òXõYéàŸ[ãù◊Ÿ[òXõYö\–⁄X⁄ŸY

KàùÀúõÿX›]ôW€€õHéàŸ[ãù◊‹õÿX›]ôKö\–⁄X⁄ŸY

KàùÀòòX⁄Ÿ[ôéàŸ[ãù◊ÿòX⁄Ÿ[ôò›\úô[ù]J
KàùÀúò]HéàŸ[ãù◊‹ò]Kùò[YJ
KàùÀùõ€[YHéàŸ[ãù◊›õ€[YKùò[YJ
KàùÀùõ⁄XŸHéàŸ[ãù◊›õ⁄XŸKù^

Kú›ö\

KàùÀùõﬁ‹Wÿ]]◊‹›\ùéàŸ[ãù◊›õﬁ‹Wÿ]]◊‹›\ùö\–⁄X⁄ŸY

KàùÀùõﬁ‹W‹]€àéàŸ[ãù◊›õﬁ‹W‹]€ãù^

Kú›ö\

KàùÀùõﬁ‹W›\õéàŸ[ãù◊›õﬁ‹W›\õù^

Kú›ö\

KàùÀùõﬁ‹Wÿ€€ùõ€éàŸ[ãù◊›õﬁ‹Wÿ€€ùõ€ù‘Z[ï^

Kú›ö\

Kàô\⁄›‹‹]ô[òXõYéàŸ[ãú]Ÿ[òXõYö\–⁄X⁄ŸY

Kàô\⁄›‹‹]ùÿ[ô\óŸ[òXõYéàŸ[ãú]›ÿ[ô\ãö\–⁄X⁄ŸY

Kàô\⁄›‹‹]òZWŸ[[›[€óÿ€€ùõ€éàŸ[ãú]ÿZWŸ[[›[€ãö\–⁄X⁄ŸY

Kàô\⁄›‹‹]ú⁄^ôHéàŸ[ãú]‹⁄^ôKùò[YJ
Kàô\⁄›‹‹]ò[ö[X][€ó‹‹YY‹\òŸ[ùéàŸ[ãú]ÿ[ö[X][€ó‹‹YYùò[YJ
Kàô\⁄›‹‹]õ[›[€ó⁄[ù[ú⁄]W‹\òŸ[ùéàŸ[ãú]€[›[€ó⁄[ù[ú⁄]Kùò[YJ
Kàô\⁄›‹‹]ùÿ[◊‹‹YY‹^[»éàŸ[ãú]›ÿ[◊‹‹YYùò[YJ
Kàô\⁄›‹‹]ùÿ[ô\ó‹]\ŸW‹ŸX€€ô»éàŸ[ãú]›ÿ[ô\ó‹]\ŸKùò[YJ
Kàô\⁄›‹‹]öYWÿX›[€ó⁄[ù\ùò[‹ŸX€€ô»éàŸ[ãú]⁄YWÿX›[€ó⁄[ù\ùò[ùò[YJ
Kàô\⁄›‹‹]ú€Y\ﬁûûóŸ[òXõYéàŸ[ãú]‹€Y\ﬁûûãö\–⁄X⁄ŸY

Kàô\⁄›‹‹]öôX[›\◊€Z[ù]\»éàŸ[ãú]⁄ôX[›\◊€Z[ù]\Àùò[YJ
KàôŸ[ô\ò[ù[YHéàŸ[ãù[YKò›\úô[ù]J
KàôŸ[ô\ò[ôõ€ù‹⁄^ôHéàŸ[ãôõ€ù‹⁄^ôKùò[YJ
Kàò⁄]òòX⁄Ÿ‹õ›[ôŸ[òXõYéàŸ[ãò⁄]ÿòX⁄Ÿ‹õ›[ôŸ[òXõYö\–⁄X⁄ŸY

Kàò⁄]òòX⁄Ÿ‹õ›[ô⁄[XYŸHéàŸ[ãò⁄]ÿòX⁄Ÿ‹õ›[ôò›\úô[ù]J
H‹àû^KZ€YKú›ô»ãàò⁄]òòX⁄Ÿ‹õ›[ô€‹X⁄]HéàŸ[ãò⁄]ÿòX⁄Ÿ‹õ›[ô€‹X⁄]Kùò[YJ
KàôŸ[ô\ò[ò€‹ŸW›◊›ò^HéàŸ[ãò€‹ŸW›◊›ò^Kö\–⁄X⁄ŸY

KàôŸ[ô\ò[ò]]‹›\ùéàŸ[ãò]]‹›\ùö\–⁄X⁄ŸY

KàBàõ‹àX›[€ã€€ùõ€[àŸ[ãú]⁄€YWÿ[ö[X][€ó›ŸZY⁄Àö][\ 
NÇàò[Y\÷Ÿàô\⁄›‹‹]ö€YWÿ[ö[X][€ó›ŸZY⁄ÀûÿX›[€üHóHH€€ùõ€ùò[YJ
Bàõ‹àŸ^Kò[YH[àò[Y\Àö][\ 
NÇàŸ[ãúŸ][ô‹ÀúŸ]
Ÿ^Kò[YKÿ]ôOQò[ŸJBàŸ[ãúŸ][ô‹Àúÿ]ôJ
BàŸ]ÿ]]‹›\ù
Ÿ[ãò]]‹›\ùö\–⁄X⁄ŸY

JBàŸ[ãöŸ^W‹›]\ÀúŸ]^
X\⁄ŸY⁄Ÿ^Jõ›öY\ó⁄Y
JBàŸ[ãúÿ]ôYô[Z]

BàSY\‹ÿYŸPõﬁö[ôõ‹õX][€äŸ[ã∫*+yk¶àã∫*+yk¶πmÏπk¢yaj9a,πkf8‡ àäBà^Ÿ\
‹ôY[ùX[\úõ‹ã‘—\úõ‹äH\»^ŒÇàSY\‹ÿYŸPõﬁò‹ö]Xÿ[
Ÿ[ãπ·(y¨Âya,πkfã›ä^ JBÇàYàŸ]€[Ÿ[‹Ÿ[X›[€äŸ[ã[Ÿ[⁄Yà›äHOàõ€ôNÇàààî⁄›»Hÿ]ôY[Ÿ[⁄]›]\ÿÿ\ô[ô»€€\]XõH›\›€H[Ÿ[QÀàààÇà[Ÿ[⁄YH[Ÿ[⁄Yú›ö\

Bà[ô^HŸ[ãõ[Ÿ[ôö[ô]J[Ÿ[⁄Y
BàYà[ô^èHÇàŸ[ãõ[Ÿ[úŸ]›\úô[ù[ô^
[ô^
Bà[ŸNÇàŸ[ãõ[Ÿ[úŸ]›\úô[ù[ô^
LJBàŸ[ãõ[Ÿ[úŸ]Y]^
[Ÿ[⁄Y
BÇàYàŸ]‹õ›öY\ó‹Ÿ[X›[€äŸ[ãõ›öY\ó⁄Yà›äHOàõ€ôNÇà[ô^HŸ[ãúõ›öY\ãôö[ô]Jõ›öY\ó⁄Y
BàYà[ô^Çàô]\õÇàŸ[ãúõ›öY\ãòõÿ⁄‘⁄Y€ò[ ùYJBàŸ[ãúõ›öY\ãúŸ]›\úô[ù[ô^
[ô^
BàŸ[ãúõ›öY\ãòõÿ⁄‘⁄Y€ò[ ò[ŸJBàŸ[ãó€ÿY‹õ›öY\ó‹õŸö[Jõ›öY\ó⁄Y
BÇàYàŸ[X›Y€[Ÿ[⁄Y
Ÿ[äHOà›éÇàààîô]\õàHTHY[ùYöY\àò]\à[àHúöY[ôHõ‹Y›€àXô[àààÇàYàŸ[ãõ[Ÿ[ò›\úô[ù[ô^

HèHÇàô]\õà›äŸ[ãõ[Ÿ[ò›\úô[ù]J
H‹ààäKú›ö\

Bàô]\õàŸ[ãõ[Ÿ[ò›\úô[ù^

Kú›ö\

BÇàYàY€ÿúŸ\ùò][€ó›\ôŸ]
Ÿ[ã\Xÿ][€éà›äHOàõ€ôNÇà\ôŸ]H\Xÿ][€ãú›ö\

BàYàõ›\ôŸ]Çàô]\õÇà^\›[ô»H‹\ùú›ö\

Hõ‹à\ù[àŸ[ãòX›]ö]Wÿ[›ŸYÿ\Àù^

Kúô\XŸJªÔ#ããäKú‹]
ãäHYà\ùú›ö\

WBàYà\ôŸ]òÿ\ŸYõ€

Hõ›[à‹\ùòÿ\ŸYõ€

Hõ‹à\ù[à^\›[ôﬂNÇà^\›[ôÀò\[ô
\ôŸ]
BàŸ[ãòX›]ö]Wÿ[›ŸYÿ\ÀúŸ]^
ããöõ⁄[ä^\›[ô JBàŸ[ãòX›]ö]WŸ[òXõYúŸ]⁄X⁄ŸY
ùYJBàŸ[ãòX›]ö]W€ÿúŸ\ùò][€ãúŸ]⁄X⁄ŸY
ùYJBàŸ[ãòX›]ö]W‹›]\ÀúŸ]^
àπmÏ∫`"y¢ÍH›\ôŸ]{Ô&˙+Ì˘£"x†'9`™9kf9aj:`Í:+ØπÔk∏†'yo 9i‚˙)‡πkÁ¯‡ àäBÇàYàŸ]ÿX›]ö]W‹›]\ Ÿ[ãY\‹ÿYŸNà›äHOàõ€ôNÇàŸ[ãòX›]ö]W‹›]\ÀúŸ]^
Y\‹ÿYŸJB