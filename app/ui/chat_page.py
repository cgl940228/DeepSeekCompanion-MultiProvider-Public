from __future__ import annotations

import html
from pathlib import Path

import markdown
from PySide6.QtCore import Property, QPropertyAnimation, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QKeyEvent, QPainter, QPaintEvent, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QTextBrowser,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.api.provider_catalog import PROVIDER_CHOICES, profile_value, provider_models
from app.config.settings import Settings
from app.database.database import Database
from app.services.chat_background_service import selected_background
from app.services.image_service import is_supported_image_path
from app.ui.theme import FONTS, OCEAN


class MessageInput(QTextEdit):
    send_requested = Signal()
    image_pasted = Signal(object)
    image_paths_dropped = Signal(list)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            event.accept()
            self.send_requested.emit()
            return
        super().keyPressEvent(event)

    def canInsertFromMimeData(self, source: object) -> bool:
        if source.hasImage():
            return True
        if source.hasUrls() and any(
            url.isLocalFile() and is_supported_image_path(url.toLocalFile()) for url in source.urls()
        ):
            return True
        return super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source: object) -> None:
        if source.hasImage():
            value = source.imageData()
            image = value if isinstance(value, QImage) else value.toImage() if isinstance(value, QPixmap) else QImage(value)
            if not image.isNull():
                self.image_pasted.emit(image)
                return
        if source.hasUrls():
            paths = [
                url.toLocalFile()
                for url in source.urls()
                if url.isLocalFile() and is_supported_image_path(url.toLocalFile())
            ]
            if paths:
                self.image_paths_dropped.emit(paths)
                return
        super().insertFromMimeData(source)


class WhaleTailButton(QPushButton):
    """SVG send button with a subtle tail swing on hover."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._tail_angle = 0.0
        icon_path = Path(__file__).resolve().parents[1] / "resources" / "whale-tail.svg"
        self._tail_renderer = QSvgRenderer(str(icon_path), self)
        self._tail_animation = QPropertyAnimation(self, b"tailAngle", self)
        self._tail_animation.setDuration(560)
        self._tail_animation.setKeyValueAt(0.00, 0.0)
        self._tail_animation.setKeyValueAt(0.22, -8.0)
        self._tail_animation.setKeyValueAt(0.52, 8.0)
        self._tail_animation.setKeyValueAt(0.78, -4.0)
        self._tail_animation.setKeyValueAt(1.00, 0.0)
        self.setObjectName("primaryButton")
        self.setFixedSize(58, 46)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("傳送訊息（Enter）")
        self.setAccessibleName("傳送訊息")

    def _get_tail_angle(self) -> float:
        return self._tail_angle

    def _set_tail_angle(self, value: float) -> None:
        self._tail_angle = value
        self.update()

    tailAngle = Property(float, _get_tail_angle, _set_tail_angle)

    def enterEvent(self, event: object) -> None:
        self._tail_animation.stop()
        self._tail_animation.start()
        super().enterEvent(event)

    def leaveEvent(self, event: object) -> None:
        self._tail_animation.stop()
        self._set_tail_angle(0.0)
        super().leaveEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        if not self._tail_renderer.isValid():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(self.rect().center())
        painter.rotate(self._tail_angle)
        self._tail_renderer.render(painter, QRectF(-14.0, -12.0, 28.0, 24.0))


class ChatHistoryBrowser(QTextBrowser):
    """Text history with a user-replaceable, low-opacity background image."""

    def __init__(self, settings: Settings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.settings = settings
        self._background = QPixmap()
        self._background_opacity = 0.0
        self.setAutoFillBackground(False)
        self.viewport().setAutoFillBackground(False)
        self.viewport().setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        palette = self.palette()
        palette.setColor(QPalette.ColorRole.Base, QColor(0, 0, 0, 0))
        self.setPalette(palette)
        self.reload_background()

    def reload_background(self) -> None:
        path = selected_background(self.settings)
        self._background = QPixmap(str(path)) if path is not None else QPixmap()
        percent = max(0, min(60, int(self.settings.get("chat.background_opacity", 24))))
        self._background_opacity = percent / 100.0
        self.viewport().update()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self.viewport())
        painter.fillRect(self.viewport().rect(), QColor(OCEAN["background"]))
        if not self._background.isNull() and self._background_opacity > 0:
            scaled = self._background.scaled(
                self.viewport().size(),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            x = (scaled.width() - self.viewport().width()) // 2
            y = (scaled.height() - self.viewport().height()) // 2
            painter.setOpacity(self._background_opacity)
            painter.drawPixmap(-x, -y, scaled)
        painter.end()
        super().paintEvent(event)


class ChatPage(QWidget):
    send_message = Signal(str)
    conversation_changed = Signal(int)
    new_conversation = Signal()
    delete_conversation = Signal(int)
    clear_conversation = Signal(int)
    regenerate = Signal()
    stop_generation = Signal()
    screen_capture_requested = Signal()
    image_select_requested = Signal()
    image_clipboard_received = Signal(object)
    image_paths_received = Signal(list)
    provider_changed = Signal(str)
    model_changed = Signal(str)
    file_read_requested = Signal()
    save_reply_requested = Signal()
    auto_discussion_requested = Signal()

    def __init__(self, database: Database, settings: Settings) -> None:
        super().__init__()
        self.database = database
        self.settings = settings
        self.current_conversation_id = 0
        self._build()
        self.refresh_conversations()

    def _build(self) -> None:
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        splitter = QSplitter()
        outer.addWidget(splitter)

        sidebar = QWidget()
        sidebar.setObjectName("chatSidebar")
        side_layout = QVBoxLayout(sidebar)
        side_layout.setContentsMargins(18, 20, 14, 18)
        side_layout.setSpacing(12)
        title = QLabel("對話")
        title.setObjectName("sectionTitle")
        side_layout.addWidget(title)
        self.conversation_list = QListWidget()
        self.conversation_list.setObjectName("conversationList")
        self.conversation_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.conversation_list.customContextMenuRequested.connect(self._conversation_menu)
        self.conversation_list.currentItemChanged.connect(self._choose_conversation)
        side_layout.addWidget(self.conversation_list)
        row = QHBoxLayout()
        add = QPushButton("＋ 新增")
        delete = QPushButton("刪除")
        add.clicked.connect(self.new_conversation.emit)
        delete.clicked.connect(self._delete_current)
        row.addWidget(add)
        row.addWidget(delete)
        side_layout.addLayout(row)
        splitter.addWidget(sidebar)

        main = QWidget()
        main.setObjectName("chatMain")
        layout = QVBoxLayout(main)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)
        header = QHBoxLayout()
        header.setSpacing(8)
        self.chat_title = QLabel("新的對話")
        self.chat_title.setObjectName("sectionTitle")
        header.addWidget(self.chat_title)
        header.addStretch()
        header.addWidget(QLabel("平台"))
        self.provider_selector = QComboBox()
        self.provider_selector.setMinimumWidth(135)
        self.provider_selector.setToolTip("切换 API 平台；使用各平台独立安全储存的 Key。")
        self.reload_provider_selector()
        self.provider_selector.currentIndexChanged.connect(self._provider_selected)
        header.addWidget(self.provider_selector)
        header.addWidget(QLabel("模型"))
        self.model_selector = QComboBox()
        self.model_selector.setMinimumWidth(190)
        self.model_selector.setToolTip("切换后从下一次回复开始生效")
        self.reload_model_selector()
        self.model_selector.currentIndexChanged.connect(self._model_selected)
        header.addWidget(self.model_selector)
        layout.addLayout(header)

        action_row = QHBoxLayout()
        action_row.setSpacing(8)
        action_row.addStretch()
        self.discussion_button = QPushButton("汐汐 × Codex")
        self.discussion_button.setToolTip("开启有回合上限、可停止的只读自动讨论")
        self.screen_button = QPushButton("讓汐汐看看")
        clear = QPushButton("清除")
        regen = QPushButton("重新生成")
        self.stop_button = QPushButton("停止")
        self.stop_button.setEnabled(False)
        clear.clicked.connect(lambda: self.clear_conversation.emit(self.current_conversation_id))
        regen.clicked.connect(self.regenerate.emit)
        self.stop_button.clicked.connect(self.stop_generation.emit)
        self.discussion_button.clicked.connect(self.auto_discussion_requested.emit)
        self.screen_button.clicked.connect(self.screen_capture_requested.emit)
        for button in (self.discussion_button, self.screen_button, clear, regen, self.stop_button):
            action_row.addWidget(button)
        layout.addLayout(action_row)
        self.history = ChatHistoryBrowser(self.settings)
        self.history.setObjectName("chatHistory")
        self.history.setOpenExternalLinks(True)
        self.history.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.history.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.history.customContextMenuRequested.connect(self._history_menu)
        layout.addWidget(self.history, 1)
        self.input = MessageInput()
        self.input.setObjectName("messageInput")
        self.input.setPlaceholderText("輸入訊息…（Enter 傳送；也可貼上或拖入圖片）")
        self.input.setMinimumHeight(82)
        self.input.setMaximumHeight(150)
        self.input.send_requested.connect(self._send)
        self.input.image_pasted.connect(self.image_clipboard_received.emit)
        self.input.image_paths_dropped.connect(self.image_paths_received.emit)
        layout.addWidget(self.input)
        send_row = QHBoxLayout()
        send_row.setContentsMargins(2, 0, 0, 2)
        self.status_label = QLabel("")
        self.status_label.setObjectName("statusText")
        self.image_button = QPushButton("读取图片")
        self.image_button.setToolTip("选择图片；也可以把图片拖入输入框或直接 Ctrl+V 贴上")
        self.image_button.clicked.connect(self.image_select_requested.emit)
        self.file_button = QPushButton("读取文件")
        self.file_button.setToolTip("选择一个文件，在本机预览并确认后交给汐汐")
        self.file_button.clicked.connect(self.file_read_requested.emit)
        send_row.addWidget(self.image_button)
        send_row.addWidget(self.file_button)
        send_row.addWidget(self.status_label)
        send_row.addStretch()
        self.send_button = WhaleTailButton()
        self.send_button.clicked.connect(self._send)
        send_row.addWidget(self.send_button)
        layout.addLayout(send_row)
        splitter.addWidget(main)
        splitter.setSizes([245, 875])

    def _send(self) -> None:
        text = self.input.toPlainText().strip()
        if text:
            self.input.clear()
            self.send_message.emit(text)

    def _delete_current(self) -> None:
        if self.current_conversation_id:
            self.delete_conversation.emit(self.current_conversation_id)

    def refresh_conversations(self, select_id: int | None = None) -> None:
        old = select_id or self.current_conversation_id
        self.conversation_list.blockSignals(True)
        self.conversation_list.clear()
        selected: QListWidgetItem | None = None
        for row in self.database.conversations():
            item = QListWidgetItem(row["title"])
            item.setData(Qt.ItemDataRole.UserRole, int(row["id"]))
            self.conversation_list.addItem(item)
            if int(row["id"]) == old:
                selected = item
        self.conversation_list.blockSignals(False)
        self.conversation_list.setCurrentItem(selected or self.conversation_list.item(0))
        self._choose_conversation(self.conversation_list.currentItem(), None)

    def _choose_conversation(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        if not current:
            return
        self.current_conversation_id = int(current.data(Qt.ItemDataRole.UserRole))
        self.chat_title.setText(current.text())
        self.refresh_messages()
        self.conversation_changed.emit(self.current_conversation_id)

    def refresh_messages(self) -> None:
        blocks: list[str] = ["<div class='chat'>"]
        for row in self.database.messages(self.current_conversation_id):
            is_user = row["role"] == "user"
            content = row["content"]
            if is_user:
                name = "你"
            elif row["proactive"] and content.startswith("[汐汐在家]"):
                name = "汐汐・在家动态（无声）"
                content = content[len("[汐汐在家]"):].lstrip()
            elif row["proactive"] and content.startswith("[汐汐心里想]"):
                name = "汐汐・心里想（无声）"
                content = content[len("[汐汐心里想]"):].lstrip()
            else:
                name = "汐汐・主动讯息" if row["proactive"] else "汐汐"
            safe = html.escape(content)
            body = markdown.markdown(safe, extensions=["fenced_code", "tables", "nl2br"])
            role = "user" if is_user else "assistant"
            blocks.append(
                f"<div class='{role}'><div class='meta'>{name} · {html.escape(row['created_at'][11:16])}</div>"
                f"<div class='bubble'>{body}</div></div>"
            )
        blocks.append("</div>")
        style = f"""
        <style>
        body {{
          font-family: {FONTS['chat']};
          font-size: 15px;
          background: transparent;
          color: {OCEAN['text']};
          margin: 0;
        }}
        .chat {{ padding: 18px 16px 22px 16px; }}
        .user, .assistant {{ margin: 18px 5px; }}
        .user {{ margin-left: 18%; }}
        .assistant {{ margin-right: 18%; }}
        .meta {{
          font-family: {FONTS['ui']};
          color: {OCEAN['muted']}; font-size: 11px;
          margin: 0 4px 7px 4px;
        }}
        .bubble {{
          padding: 12px 16px;
          border-radius: 12px;
          background: {OCEAN['assistant_bubble']};
          color: {OCEAN['text']};
          border: 1px solid rgba(255, 255, 255, 0.10);
          line-height: 1.58;
        }}
        .user .bubble {{
          background-color: {OCEAN['user_bubble']};
          color: {OCEAN['user_text']};
          border: 1px solid {OCEAN['user_border']};
          font-family: {FONTS['chat']};
        }}
        .user .bubble p, .user .bubble span {{ color: {OCEAN['user_text']}; }}
        .bubble p {{ margin: 3px 0 7px 0; }}
        .bubble p:last-child {{ margin-bottom: 3px; }}
        pre {{
          background: #071525; color: {OCEAN['text']};
          border: 1px solid #244963; padding: 11px;
          border-radius: 8px; white-space: pre-wrap;
        }}
        code {{ font-family: {FONTS['mono']}; }}
        a {{ color: {OCEAN['coral']}; }}
        </style>
        """
        self.history.setHtml(style + "".join(blocks))
        self.scroll_to_latest()

    def scroll_to_latest(self) -> None:
        def scroll() -> None:
            bar = self.history.verticalScrollBar()
            bar.setValue(bar.maximum())

        QTimer.singleShot(0, scroll)

    def reload_background(self) -> None:
        self.history.reload_background()

    def reload_provider_selector(self) -> None:
        current = str(self.settings.get("api.provider", "deepseek"))
        self.provider_selector.blockSignals(True)
        self.provider_selector.clear()
        for label, provider_id in PROVIDER_CHOICES:
            self.provider_selector.addItem(label, provider_id)
        self.provider_selector.setCurrentIndex(max(0, self.provider_selector.findData(current)))
        self.provider_selector.blockSignals(False)

    def reload_model_selector(self) -> None:
        provider_id = str(self.settings.get("api.provider", "deepseek"))
        current = profile_value(self.settings, provider_id, "model")
        self.model_selector.blockSignals(True)
        self.model_selector.clear()
        for label, model_id in provider_models(provider_id):
            self.model_selector.addItem(label, model_id)
        index = self.model_selector.findData(current)
        if index < 0:
            self.model_selector.addItem(f"自定义 · {current}", current)
            index = self.model_selector.count() - 1
        self.model_selector.setCurrentIndex(index)
        self.model_selector.blockSignals(False)

    def _provider_selected(self, index: int) -> None:
        provider_id = str(self.provider_selector.itemData(index) or "").strip()
        if provider_id:
            self.provider_changed.emit(provider_id)

    def _model_selected(self, index: int) -> None:
        model_id = str(self.model_selector.itemData(index) or "").strip()
        if model_id:
            self.model_changed.emit(model_id)

    def showEvent(self, event: object) -> None:
        super().showEvent(event)
        self.scroll_to_latest()

    def set_busy(self, busy: bool, message: str = "") -> None:
        self.send_button.setEnabled(not busy)
        self.input.setEnabled(not busy)
        self.stop_button.setEnabled(busy)
        self.screen_button.setEnabled(not busy)
        self.provider_selector.setEnabled(not busy)
        self.model_selector.setEnabled(not busy)
        self.discussion_button.setEnabled(not busy)
        self.file_button.setEnabled(not busy)
        self.image_button.setEnabled(not busy)
        self.status_label.setText(message)

    def _conversation_menu(self, position: object) -> None:
        item = self.conversation_list.itemAt(position)
        if not item:
            return
        menu = QMenu(self)
        remove = menu.addAction("刪除對話")
        if menu.exec(self.conversation_list.mapToGlobal(position)) == remove:
            self.delete_conversation.emit(int(item.data(Qt.ItemDataRole.UserRole)))

    def _history_menu(self, position: object) -> None:
        menu = self.history.createStandardContextMenu(position)
        menu.addSeparator()
        copy_all = menu.addAction("複製全部純文字")
        save_reply = menu.addAction("将最近一则汐汐回复另存为…")
        chosen = menu.exec(self.history.mapToGlobal(position))
        if chosen == copy_all:
            from PySide6.QtWidgets import QApplication

            QApplication.clipboard().setText(self.history.toPlainText())
        elif chosen == save_reply:
            self.save_reply_requested.emit()
