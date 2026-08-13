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
from app.config.settings import Settings, assistant_display_name, user_display_name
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
        action_row.addStretc����h��춻�q�^tself.pet_sleep_zzz.setChecked(bool(self.settings.get("desktop_pet.sleep_zzz_enabled", True)))
        self.pet_jealous_minutes.setValue(int(self.settings.get("desktop_pet.jealous_minutes", 45)))
        self.theme.setCurrentIndex(max(0, self.theme.findData(self.settings.get("general.theme"))))
        self.font_size.setValue(int(self.settings.get("general.font_size")))
        self.chat_background_enabled.setChecked(bool(self.settings.get("chat.background_enabled", True)))
        self._refresh_chat_backgrounds()
        selected_background = self.settings.get("chat.background_image", "xixi-home.svg")
        self.chat_background.setCurrentIndex(max(0, self.chat_background.findData(selected_background)))
        self.chat_background_opacity.setValue(int(self.settings.get("chat.background_opacity", 24)))
        self.close_to_tray.setChecked(bool(self.settings.get("general.close_to_tray")))
        self.autostart.setChecked(bool(self.settings.get("general.autostart")))

    def save(self) -> None:
        if not self.base_url.text().strip().startswith(("https://", "http://")):
            QMessageBox.warning(self, "設定錯誤", "API Base URL 必須以 https:// 或 http:// 開頭。")
            return
        model_id = self.selected_model_id()
        if not model_id:
            QMessageBox.warning(self, "設定錯誤", "模型名称不能为空。")
            return
        if self.random_min.value() > self.random_max.value():
            QMessageBox.warning(self, "設定錯誤", "隨機訊息最短間隔不能大於最長間隔。")
            return
        try:
            provider_id = self.current_provider_id()
            if self.api_key.text().strip():
                set_api_key(self.api_key.text(), provider_id)
                self.api_key.clear()
            values = {
                "api.provider": provider_id,
                "api.base_url": self.base_url.text().strip(),
                "api.model": model_id,
                f"api.profiles.{provider_id}.base_url": self.base_url.text().strip(),
                f"api.profiles.{provider_id}.model": model_id,
                "api.temperature": self.temperature.value(),
                "api.max_tokens": self.max_tokens.value(),
                "api.timeout": self.timeout.value(),
                "persona.name": self.ai_name.text().strip() or "AI 伙伴",
                "persona.user_name": self.user_name.text().strip(),
                "persona.language": self.language.text().strip() or "繁體中文",
                "persona.system_prompt": self.system_prompt.toPlainText().strip(),
                "persona.proactive_prompt": self.proactive_prompt.toPlainText().strip(),
                "proactive.enabled": self.proactive_enabled.isChecked(),
                "proactive.idle_enabled": self.idle_enabled.isChecked(),
                "proactive.idle_minutes": self.idle_minutes.value(),
                "proactive.startup_enabled": self.startup_enabled.isChecked(),
                "proactive.startup_cooldown_minutes": self.startup_cooldown.value(),
                "proactive.random_enabled": self.random_enabled.isChecked(),
                "proactive.random_start": self.random_start.time().toString("HH:mm"),
                "proactive.random_end": self.random_end.time().toString("HH:mm"),
                "proactive.random_min_minutes": self.random_min.value(),
                "proactive.random_max_minutes": self.random_max.value(),
                "proactive.daily_limit": self.daily_limit.value(),
                "quiet.enabled": self.quiet_enabled.isChecked(),
                "quiet.start": self.quiet_start.time().toString("HH:mm"),
                "quiet.end": self.quiet_end.time().toString("HH:mm"),
                "activity.enabled": self.activity_enabled.isChecked(),
                "activity.include_in_chat": self.activity_chat.isChecked(),
                "activity.share_window_titles": self.activity_titles.isChecked(),
                "activity.sample_seconds": self.activity_sample.value(),
                "activity.game_detection_enabled": self.activity_game_detection.isChecked(),
                "activity.game_chat_enabled": self.activity_game_chat.isChecked(),
                "activity.game_chat_cooldown_minutes": self.activity_game_cooldown.value(),
                "activity.observation_enabled": self.activity_observation.isChecked(),
                "activity.allowed_apps": self.activity_allowed_apps.text().strip(),
                "activity.observation_interval_seconds": self.activity_observation_interval.value(),
                "activity.retention_minutes": self.activity_retention.value(),
                "activity.excluded_terms": self.activity_excluded_terms.toPlainText().strip(),
                "activity.excluded_apps": self.activity_excluded_apps.text().strip(),
                "tts.enabled": self.tts_enabled.isChecked(),
                "tts.proactive_only": self.tts_proactive.isChecked(),
                "tts.backend": self.tts_backend.currentData(),
                "tts.rate": self.tts_rate.value(),
                "tts.volume": self.tts_volume.value(),
                "tts.voice": self.tts_voice.text().strip(),
                "tts.voxcpm_auto_start": self.tts_voxcpm_auto_start.isChecked(),
                "tts.voxcpm_python": self.tts_voxcpm_python.text().strip(),
                "tts.voxcpm_url": self.tts_voxcpm_url.text().strip(),
                "tts.voxcpm_control": self.tts_voxcpm_control.toPlainText().strip(),
                "desktop_pet.enabled": self.pet_enabled.isChecked(),
                "desktop_pet.wander_enabled": self.pet_wander.isChecked(),
                "desktop_pet.ai_emotion_control": self.pet_ai_emotion.isChecked(),
                "desktop_pet.size": self.pet_size.value(),
                "desktop_pet.animation_speed_percent": self.pet_animation_speed.value(),
                "desktop_pet.motion_intensity_percent": self.pet_motion_intensity.value(),
                "desktop_pet.walk_speed_pixels": self.pet_walk_speed.value(),
                "desktop_pet.wander_pause_seconds": self.pet_wander_pause.value(),
                "desktop_pet.idle_action_interval_seconds": self.pet_idle_action_interval.value(),
                "desktop_pet.sleep_zzz_enabled": self.pet_sleep_zzz.isChecked(),
                "desktop_pet.jealous_minutes": self.pet_jealous_minutes.value(),
                "general.theme": self.theme.currentData(),
                "general.font_size": self.font_size.value(),
                "chat.background_enabled": self.chat_background_enabled.isChecked(),
                "chat.background_image": self.chat_background.currentData() or "xixi-home.svg",
                "chat.background_opacity": self.chat_background_opacity.value(),
                "general.close_to_tray": self.close_to_tray.isChecked(),
                "general.autostart": self.autostart.isChecked(),
            }
            for action, control in self.pet_home_animation_weights.items():
                values[f"desktop_pet.home_animation_weights.{action}"] = control.value()
            for key, value in values.items():
                self.settings.set(key, value, save=False)
            self.settings.save()
            set_autostart(self.autostart.isChecked())
            self.key_status.setText(masked_key(provider_id))
            self.saved.emit()
            QMessageBox.information(self, "設定", "設定已安全儲存。")
        except (CredentialError, OSError) as exc:
            QMessageBox.critical(self, "無法儲存", str(exc))

    def set_model_selection(self, model_id: str) -> None:
        """Show a saved model without discarding compatible custom model IDs."""
        model_id = model_id.strip()
        index = self.model.findData(model_id)
        if index >= 0:
            self.model.setCurrentIndex(index)
        else:
            self.model.setCurrentIndex(-1)
            self.model.setEditText(model_id)

    def set_provider_selection(self, provider_id: str) -> None:
        index = self.provider.findData(provider_id)
        if index < 0:
            return
        self.provider.blockSignals(True)
        self.provider.setCurrentIndex(index)
        self.provider.blockSignals(False)
        self._load_provider_profile(provider_id)

    def selected_model_id(self) -> str:
        """Return the API identifier rather than the friendly drop-down label."""
        if self.model.currentIndex() >= 0:
            return str(self.model.currentData() or "").strip()
        return self.model.currentText().strip()

    def add_observation_target(self, application: str) -> None:
        target = application.strip()
        if not target:
            return
        existing = [part.strip() for part in self.activity_allowed_apps.text().replace("，", ",").split(",") if part.strip()]
        if target.casefold() not in {part.casefold() for part in existing}:
            existing.append(target)
        self.activity_allowed_apps.setText(", ".join(existing))
        self.activity_enabled.setChecked(True)
        self.activity_observation.setChecked(True)
        self.activity_status.setText(f"已选择 {target}；请按“储存全部设置”开始观察。")

    def set_activity_status(self, message: str) -> None:
        self.activity_status.setText(message)
