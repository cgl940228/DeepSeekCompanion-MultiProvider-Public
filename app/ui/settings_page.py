from __future__ import annotations

import os

from PySide6.QtCore import QTime, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QTextEdit,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from app.api.provider_catalog import PROVIDER_CHOICES, profile_value, provider_models, provider_template
from app.config.settings import DEFAULTS, Settings, app_data_dir, logs_dir
from app.security.credential_store import CredentialError, masked_key, set_api_key
from app.services.chat_background_service import available_backgrounds, chat_backgrounds_dir
from app.services.startup_service import set_autostart


HOME_ANIMATION_LABELS = (
    ("pat", "摸头"),
    ("kiss", "亲亲"),
    ("work", "陪你工作"),
    ("snack", "吃点心"),
    ("daydream", "发呆／打哈欠"),
    ("welcome_home", "欢迎回家"),
)


class SettingsPage(QWidget):
    saved = Signal()
    test_requested = Signal()
    speak_test_requested = Signal(str)
    observation_pick_requested = Signal()

    def __init__(self, settings: Settings) -> None:
        super().__init__()
        self.settings = settings
        outer = QVBoxLayout(self)
        heading = QLabel("設定")
        heading.setObjectName("sectionTitle")
        outer.addWidget(heading)
        self.tabs = QTabWidget()
        outer.addWidget(self.tabs, 1)
        self.tabs.addTab(self._api_tab(), "API")
        self.tabs.addTab(self._persona_tab(), "角色")
        self.tabs.addTab(self._proactive_tab(), "主動訊息")
        self.tabs.addTab(self._activity_tab(), "活動感知")
        self.tabs.addTab(self._tts_tab(), "語音")
        self.tabs.addTab(self._pet_tab(), "桌寵")
        self.tabs.addTab(self._general_tab(), "一般")
        row = QHBoxLayout()
        row.addStretch()
        save = QPushButton("儲存全部設定")
        save.setObjectName("primaryButton")
        save.clicked.connect(self.save)
        row.addWidget(save)
        outer.addLayout(row)
        self.load()

    @staticmethod
    def _page() -> tuple[QWidget, QFormLayout]:
        page = QWidget()
        form = QFormLayout(page)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        return page, form

    def _api_tab(self) -> QWidget:
        page, form = self._page()
        self.provider = QComboBox()
        for label, provider_id in PROVIDER_CHOICES:
            self.provider.addItem(label, provider_id)
        self.key_status = QLabel()
        self.api_key = QLineEdit()
        self.api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.api_key.setPlaceholderText("留空可保留此平台既有 Key")
        self.base_url = QLineEdit()
        self.model = QComboBox()
        self.model.setEditable(True)
        self.model.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.model.setToolTip("可选择平台模板模型，也可直接输入该 API 支援的模型 ID。")
        self.provider_description = QLabel()
        self.provider_description.setWordWrap(True)
        self.temperature = QDoubleSpinBox()
        self.temperature.setRange(0.0, 2.0)
        self.temperature.setSingleStep(0.1)
        self.max_tokens = QSpinBox()
        self.max_tokens.setRange(64, 32768)
        self.timeout = QSpinBox()
        self.timeout.setRange(5, 300)
        test = QPushButton("測試連線")
        test.clicked.connect(self.test_requested.emit)
        form.addRow("API 平台", self.provider)
        form.addRow("已儲存金鑰", self.key_status)
        form.addRow("当前平台 API Key", self.api_key)
        form.addRow("API Base URL", self.base_url)
        form.addRow("回复模型", self.model)
        form.addRow("平台说明", self.provider_description)
        form.addRow("Temperature", self.temperature)
        form.addRow("Max Tokens", self.max_tokens)
        form.addRow("逾時（秒）", self.timeout)
        form.addRow(test)
        self.provider.currentIndexChanged.connect(self._provider_selected)
        return page

    def current_provider_id(self) -> str:
        return str(self.provider.currentData() or "deepseek")

    def _populate_models(self, provider_id: str, selected_model: str) -> None:
        self.model.blockSignals(True)
        self.model.clear()
        for label, model_id in provider_models(provider_id):
            self.model.addItem(label, model_id)
        self.set_model_selection(selected_model)
        self.model.blockSignals(False)

    def _load_provider_profile(self, provider_id: str) -> None:
        template = provider_template(provider_id)
        self.base_url.setText(profile_value(self.settings, provider_id, "base_url"))
        self._populate_models(provider_id, profile_value(self.settings, provider_id, "model"))
        self.provider_description.setText(template.description)
        self.api_key.clear()
        try:
            self.key_status.setText(masked_key(provider_id))
        except CredentialError as exc:
            self.key_status.setText(str(exc))

    def _provider_selected(self, _index: int) -> None:
        self._load_provider_profile(self.current_provider_id())

    def _persona_tab(self) -> QWidget:
        page, form = self._page()
        note = QLabel(
            "新安装不会套用作者的人设或称呼。请自行填写希望的名称与角色提示词；"
            "留空时会以中性的 AI 伙伴方式运行。"
        )
        note.setWordWrap(True)
        self.ai_name = QLineEdit()
        self.user_name = QLineEdit()
        self.ai_name.setPlaceholderText("例如：小伴、汐汐；留空显示为 AI 伙伴")
        self.user_name.setPlaceholderText("例如：小林、主人；留空则称为使用者")
        self.language = QLineEdit()
        self.system_prompt = QTextEdit()
        self.system_prompt.setMinimumHeight(180)
        self.system_prompt.setPlaceholderText("留空不套用任何预设人设；可自行填写角色、性格、关系与说话方式。")
        self.proactive_prompt = QTextEdit()
        self.proactive_prompt.setMinimumHeight(120)
        self.proactive_prompt.setPlaceholderText("选填：自订主动讯息方式；留空仍可使用主动讯息与内心独白。")
        form.addRow(note)
        form.addRow("AI 名稱", self.ai_name)
        form.addRow("使用者稱呼", self.user_name)
        form.addRow("語言偏好", self.language)
        form.addRow("主系統提示詞", self.system_prompt)
        form.addRow("主動聊天提示詞", self.proactive_prompt)
        return page

    def _proactive_tab(self) -> QWidget:
        page, form = self._page()
        self.proactive_enabled = QCheckBox("允許排程、閒置與隨機訊息")
        self.idle_enabled = QCheckBox("啟用閒置偵測")
        self.idle_minutes = QSpinBox()
        self.idle_minutes.setRange(1, 1440)
        self.startup_enabled = QCheckBox("啟動時由 AI 自然打招呼")
        self.startup_cooldown = QSpinBox()
        self.startup_cooldown.setRange(30, 1440)
        self.startup_cooldown.setSuffix(" 分鐘")
        self.random_enabled = QCheckBox("在指定時段隨機陪伴")
        self.random_start = QTimeEdit()
        self.random_end = QTimeEdit()
        self.random_min = QSpinBox()
        self.random_max = QSpinBox()
        for spin in (self.random_min, self.random_max):
            spin.setRange(1, 1440)
        self.daily_limit = QSpinBox()
        self.daily_limit.setRange(1, 100)
        self.quiet_enabled = QCheckBox("啟用固定勿擾時段")
        self.quiet_start = QTimeEdit()
        self.quiet_end = QTimeEdit()
        for edit in (self.random_start, self.random_end, self.quiet_start, self.quiet_end):
            edit.setDisplayFormat("HH:mm")
        form.addRow(self.proactive_enabled)
        form.addRow(self.idle_enabled)
        form.addRow("閒置分鐘", self.idle_minutes)
        form.addRow(self.startup_enabled)
        form.addRow("啟動問候冷卻", self.startup_cooldown)
        form.addRow(self.random_enabled)
        form.addRow("隨機時段開始", self.random_start)
        form.addRow("隨機時段結束", self.random_end)
        form.addRow("最短間隔（分鐘）", self.random_min)
        form.addRow("最長間隔（分鐘）", self.random_max)
        form.addRow("每日主動訊息上限", self.daily_limit)
        form.addRow(self.quiet_enabled)
        form.addRow("勿擾開始", self.quiet_start)
        form.addRow("勿擾結束", self.quiet_end)
        return page

    def _tts_tab(self) -> QWidget:
        page, form = self._page()
        self.tts_enabled = QCheckBox("啟用語音朗讀")
        self.tts_proactive = QCheckBox("只朗讀主動訊息")
        self.tts_backend = QComboBox()
        self.tts_backend.addItem("VoxCPM2（本機高品質）", "voxcpm")
        self.tts_backend.addItem("Windows SAPI（備用）", "sapi")
        self.tts_rate = QSpinBox()
        self.tts_rate.setRange(80, 350)
        self.tts_volume = QDoubleSpinBox()
        self.tts_volume.setRange(0.0, 1.0)
        self.tts_volume.setSingleStep(0.1)
        self.tts_voice = QLineEdit()
        self.tts_voice.setPlaceholderText("留空使用 Windows 預設聲音")
        self.tts_voxcpm_auto_start = QCheckBox("需要說話時自動啟動 VoxCPM")
        self.tts_voxcpm_python = QLineEdit()
        self.tts_voxcpm_url = QLineEdit()
        self.tts_voxcpm_control = QTextEdit()
        self.tts_voxcpm_control.setMaximumHeight(88)
        note = QLabel("第一次說話需要載入模型，之後會明顯變快；服務僅監聽本機。")
        note.setWordWrap(True)
        test = QPushButton("試聽")
        test.clicked.connect(self._emit_speech_test)
        form.addRow(self.tts_enabled)
        form.addRow(self.tts_proactive)
        form.addRow("語音引擎", self.tts_backend)
        form.addRow(self.tts_voxcpm_auto_start)
        form.addRow("VoxCPM Python", self.tts_voxcpm_python)
        form.addRow("本機服務網址", self.tts_voxcpm_url)
        form.addRow("聲音描述", self.tts_voxcpm_control)
        form.addRow("語速", self.tts_rate)
        form.addRow("音量", self.tts_volume)
        form.addRow("聲音 ID", self.tts_voice)
        form.addRow(note)
        form.addRow(test)
        return page

    def _emit_speech_test(self) -> None:
        ai_name = self.ai_name.text().strip() or "AI 伙伴"
        user_name = self.user_name.text().strip() or "使用者"
        self.speak_test_requested.emit(f"{user_name}，这是{ai_name}的语音测试。")

    def _activity_tab(self) -> QWidget:
        page, form = self._page()
        notice = QLabel(
            "基础感知仅读取应用名称和可见窗口标题。安全观察只在指定应用位于前台时，"
            "于本机内存截图并执行 Windows OCR；原图不会写入磁盘或传给云端模型，"
            "只分享经过遮蔽和去重的文字变化。不会读取键盘、剪贴板或文件。"
        )
        notice.setWordWrap(True)
        self.activity_enabled = QCheckBox("启用活动感知")
        self.activity_chat = QCheckBox("聊天时参考最近活动")
        self.activity_titles = QCheckBox("分享可见窗口标题（关闭后仅分享应用名称）")
        self.activity_sample = QSpinBox()
        self.activity_sample.setRange(5, 300)
        self.activity_game_detection = QCheckBox("识别前台游戏（只读取程序名称与可见标题）")
        self.activity_game_chat = QCheckBox("识别到游戏后，偶尔聊一句相关话题")
        self.activity_game_cooldown = QSpinBox()
        self.activity_game_cooldown.setRange(15, 1440)
        self.activity_game_cooldown.setSuffix(" 分钟")
        game_note = QLabel(
            "游戏识别不会读取账号、按键、存档或对局内容；切到别的窗口后��ӫh��춻�q�^t     return parsed if parsed.isValid() else QTime(0, 0)

    def load(self) -> None:
        provider_id = str(self.settings.get("api.provider", "deepseek"))
        provider_index = self.provider.findData(provider_id)
        self.provider.blockSignals(True)
        self.provider.setCurrentIndex(max(0, provider_index))
        self.provider.blockSignals(False)
        self._load_provider_profile(provider_id)
        self.temperature.setValue(float(self.settings.get("api.temperature")))
        self.max_tokens.setValue(int(self.settings.get("api.max_tokens")))
        self.timeout.setValue(int(self.settings.get("api.timeout")))
        self.ai_name.setText(self.settings.get("persona.name"))
        self.user_name.setText(self.settings.get("persona.user_name"))
        self.language.setText(self.settings.get("persona.language"))
        self.system_prompt.setPlainText(self.settings.get("persona.system_prompt"))
        self.proactive_prompt.setPlainText(self.settings.get("persona.proactive_prompt"))
        self.proactive_enabled.setChecked(bool(self.settings.get("proactive.enabled")))
        self.idle_enabled.setChecked(bool(self.settings.get("proactive.idle_enabled")))
        self.idle_minutes.setValue(int(self.settings.get("proactive.idle_minutes")))
        self.startup_enabled.setChecked(bool(self.settings.get("proactive.startup_enabled")))
        self.startup_cooldown.setValue(int(self.settings.get("proactive.startup_cooldown_minutes", 240)))
        self.random_enabled.setChecked(bool(self.settings.get("proactive.random_enabled")))
        self.random_start.setTime(self._time(self.settings.get("proactive.random_start")))
        self.random_end.setTime(self._time(self.settings.get("proactive.random_end")))
        self.random_min.setValue(int(self.settings.get("proactive.random_min_minutes")))
        self.random_max.setValue(int(self.settings.get("proactive.random_max_minutes")))
        self.daily_limit.setValue(int(self.settings.get("proactive.daily_limit")))
        self.quiet_enabled.setChecked(bool(self.settings.get("quiet.enabled")))
        self.quiet_start.setTime(self._time(self.settings.get("quiet.start")))
        self.quiet_end.setTime(self._time(self.settings.get("quiet.end")))
        self.activity_enabled.setChecked(bool(self.settings.get("activity.enabled")))
        self.activity_chat.setChecked(bool(self.settings.get("activity.include_in_chat")))
        self.activity_titles.setChecked(bool(self.settings.get("activity.share_window_titles")))
        self.activity_sample.setValue(int(self.settings.get("activity.sample_seconds")))
        self.activity_game_detection.setChecked(
            bool(self.settings.get("activity.game_detection_enabled", True))
        )
        self.activity_game_chat.setChecked(
            bool(self.settings.get("activity.game_chat_enabled", True))
        )
        self.activity_game_cooldown.setValue(
            int(self.settings.get("activity.game_chat_cooldown_minutes", 180))
        )
        self.activity_observation.setChecked(bool(self.settings.get("activity.observation_enabled", False)))
        self.activity_allowed_apps.setText(str(self.settings.get("activity.allowed_apps", "")))
        self.activity_observation_interval.setValue(
            int(self.settings.get("activity.observation_interval_seconds", 30))
        )
        self.activity_retention.setValue(int(self.settings.get("activity.retention_minutes")))
        self.activity_excluded_terms.setPlainText(self.settings.get("activity.excluded_terms"))
        self.activity_excluded_apps.setText(self.settings.get("activity.excluded_apps"))
        self.tts_enabled.setChecked(bool(self.settings.get("tts.enabled")))
        self.tts_proactive.setChecked(bool(self.settings.get("tts.proactive_only")))
        backend_index = self.tts_backend.findData(self.settings.get("tts.backend"))
        self.tts_backend.setCurrentIndex(max(0, backend_index))
        self.tts_rate.setValue(int(self.settings.get("tts.rate")))
        self.tts_volume.setValue(float(self.settings.get("tts.volume")))
        self.tts_voice.setText(self.settings.get("tts.voice"))
        self.tts_voxcpm_auto_start.setChecked(bool(self.settings.get("tts.voxcpm_auto_start")))
        self.tts_voxcpm_python.setText(self.settings.get("tts.voxcpm_python"))
        self.tts_voxcpm_url.setText(self.settings.get("tts.voxcpm_url"))
        self.tts_voxcpm_control.setPlainText(self.settings.get("tts.voxcpm_control"))
        self.pet_enabled.setChecked(bool(self.settings.get("desktop_pet.enabled", True)))
        self.pet_wander.setChecked(bool(self.settings.get("desktop_pet.wander_enabled", True)))
        self.pet_ai_emotion.setChecked(bool(self.settings.get("desktop_pet.ai_emotion_control", True)))
        self.pet_size.setValue(int(self.settings.get("desktop_pet.size", 270)))
        self.pet_animation_speed.setValue(
            int(self.settings.get("desktop_pet.animation_speed_percent", 100))
        )
        self.pet_motion_intensity.setValue(
            int(self.settings.get("desktop_pet.motion_intensity_percent", 100))
        )
        self.pet_walk_speed.setValue(int(self.settings.get("desktop_pet.walk_speed_pixels", 1)))
        self.pet_wander_pause.setValue(int(self.settings.get("desktop_pet.wander_pause_seconds", 8)))
        self.pet_idle_action_interval.setValue(
            int(self.settings.get("desktop_pet.idle_action_interval_seconds", 73))
        )
        for action, control in self.pet_home_animation_weights.items():
            control.setValue(
                int(self.settings.get(f"desktop_pet.home_animation_weights.{action}", 0))
            )
        self.pet_sleep_zzz.setChecked(bool(self.settings.get("desktop_pet.sleep_zzz_enabled", True)))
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
