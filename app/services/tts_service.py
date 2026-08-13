from __future__ import annotations

import audioop
import logging
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

import httpx
import pyttsx3
import winsound
from PySide6.QtCore import QObject, Signal

from app.config.settings import Settings, app_data_dir, assistant_display_name


LOGGER = logging.getLogger(__name__)
NON_SPOKEN_PREFIXES = (
    "[在家动态]",
    "[内心独白]",
    "[汐汐在家]",
    "[汐汐心里想]",
)

EMOTION_CONTROL = {
    "pat": "被摸頭後有點害羞又開心，聲音柔軟親近",
    "kiss": "親密害羞，聲音輕柔，帶一點戀人間的甜",
    "work": "安靜專注，像坐在身旁陪著工作",
    "snack": "居家放鬆，語氣滿足而自然",
    "daydream": "慵懶放空，語速稍慢，像剛打完哈欠",
    "welcome_home": "真心高興地迎接回家，親近但不尖叫",
    "neutral": "语气自然、温柔亲近",
    "happy": "开心而有笑意，轻快活泼",
    "shy": "有一点害羞，声音更轻柔，略带撒娇感",
    "worried": "带着关心和担忧，温柔安抚",
    "jealous": "有一点吃醋和小小闹别扭，可爱但不要生气",
    "sleepy": "困倦慵懒，语速稍慢，声音轻软",
    "wave": "亲切地打招呼，轻快但不过度兴奋",
    "cheer": "真心庆祝和鼓励，明亮有活力",
    "comfort": "温柔安慰，放慢一点，避免开心或玩笑语气",
    "angry": "认真而克制地表达不满，绝不微笑或开心",
    "curious": "带着自然好奇，语尾轻微上扬",
    "hug": "亲密温柔，像靠近拥抱一样柔软",
    "surprised": "短暂惊讶，语气有起伏但不要尖叫",
    "stretch": "放松慵懒，像伸完懒腰后轻声说话",
}


def clean_spoken_text(text: str) -> str:
    """Remove parenthetical role-play/action text from synthesized speech."""
    output: list[str] = []
    depth = 0
    for character in text:
        if character in "(（":
            depth += 1
            continue
        if character in ")）":
            if depth:
                depth -= 1
            continue
        if depth == 0:
            output.append(character)

    cleaned = "".join(output)
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r" *\n *", "\n", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    cleaned = re.sub(r"\s+([，。！？、；：,.!?;:])", r"\1", cleaned)
    cleaned = re.sub(r"^[\s，、；：,;:]+", "", cleaned)
    return cleaned.strip()


def should_speak_text(text: str) -> bool:
    """Non-dialogue timeline entries must never enter either TTS backend."""
    return not text.lstrip().startswith(NON_SPOKEN_PREFIXES)


def voice_control(base: str, emotion: str) -> str:
    mood = EMOTION_CONTROL.get(emotion, EMOTION_CONTROL["neutral"])
    return f"{base.strip()}；{mood}" if base.strip() else mood


def request_voice_control(base: str, emotion: str, clone_enabled: bool) -> str:
    """Never send parenthesized style prompts to a cloned voice."""
    return "" if clone_enabled else voice_control(base, emotion)


class TTSService(QObject):
    """Non-blocking VoxCPM2 service with Windows SAPI fallback."""

    status = Signal(str)
    error = Signal(str)

    def __init__(self, settings: Settings) -> None:
        super().__init__()
        self.settings = settings
        self._lock = threading.Lock()
        self._engine: pyttsx3.Engine | None = None
        self._server_process: subprocess.Popen[bytes] | None = None
        self._last_audio_path: Path | None = None

    def _get_engine(self) -> pyttsx3.Engine:
        if self._engine is None:
            self._engine = pyttsx3.init()
        return self._engine

    @staticmethod
    def _bridge_script() -> Path:
        if getattr(sys, "frozen", False):
            return Path(sys._MEIPASS) / "app" / "services" / "voxcpm_bridge_server.py"
        return Path(__file__).with_name("voxcpm_bridge_server.py")

    def _reference_audio_path(self) -> Path:
        configured = Path(str(self.settings.get("tts.voxcpm_reference_audio", "xixi-reference.wav")))
        if configured.is_absolute():
            return configured
        if getattr(sys, "frozen", False):
            return Path(sys._MEIPASS) / "app" / "resources" / "voice" / configured
        return Path(__file__).parents[1] / "resources" / "voice" / configured

    def _server_url(self) -> str:
        return str(self.settings.get("tts.voxcpm_url", "http://127.0.0.1:8766")).rstrip("/")

    def _server_ready(self, timeout: float = 1.0) -> bool:
        try:
            response = httpx.get(f"{self._server_url()}/health", timeout=timeout)
            return response.status_code == 200
        except httpx.HTTPError:
            return False

    def _ensure_voxcpm_server(self) -> None:
        if self._server_ready():
            return
        if not self.settings.get("tts.voxcpm_auto_start", True):
            raise RuntimeError("VoxCPM 服务尚未启动。")
        python = Path(str(self.settings.get("tts.voxcpm_python")))
        bridge = self._bridge_script()
        if not python.is_file():
            raise RuntimeError(f"找不到 VoxCPM Python：{python}")
        if not bridge.is_file():
            raise RuntimeError(f"找不到 VoxCPM 桥接程式：{bridge}")
        reference_audio = self._reference_audio_path()
        if not reference_audio.is_file():
            raise RuntimeError(f"找不到{assistant_display_name(self.settings)}的参考音讯：{reference_audio}")
        match = re.search(r":(\d+)$", self._server_url())
        port = match.group(1) if match else "8766"
        process_env = os.environ.copy()
        triton_cache = app_data_dir() / "triton_cache"
        triton_cache.mkdir(parents=True, exist_ok=True)
        process_env["TRITON_CACHE_DIR"] = str(triton_cache)
        process_env["HF_HUB_OFFLINE"] = "1"
        process_env["TOKENIZERS_PARALLELISM"] = "false"
        self._server_process = subprocess.Popen(
            [
                str(python),
                str(bridge),
                "--host",
                "127.0.0.1",
                "--port",
                port,
                "--model",
                str(self.settings.get("tts.voxcpm_model")),
                "--device",
                "cuda",
                "--reference-audio",
                str(reference_audio),
                "--prompt-text",
                str(self.settings.get("tts.voxcpm_prompt_text", "")),
                "--gpu-memory-fraction",
                str(self.settings.get("tts.voxcpm_gpu_memory_fraction", 0.75)),
            ],
            cwd=str(python.parents[2]),
            env=process_env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if self._server_ready():
                return
            if self._server_process.poll() is not None:
                raise RuntimeError("VoxCPM 服务启动失败。")
            time.sleep(0.5)
        raise RuntimeError("VoxCPM 服务启动逾时。")

    def _save_audio(self, data: bytes, volume: float) -> Path:
        cache_dir = app_data_dir() / "tts_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        fd, raw_name = tempfile.mkstemp(prefix="xixi-", suffix=".wav", dir=cache_dir)
        os.close(fd)
        raw_path = Path(raw_name)
        raw_path.write_bytes(data)
        if volume >= 0.99:
            return raw_path
        adjusted = raw_path.with_name(f"{raw_path.stem}-volume.wav")
        with wave.open(str(raw_path), "rb") as source:
            params = source.getparams()
            frames = audioop.mul(
                source.readframes(source.getnframes()),
                source.getsampwidth(),
                max(0.0, volume),
            )
        with wave.open(str(adjusted), "wb") as target:
            target.setparams(params)
            target.writeframes(frames)
        raw_path.unlink(missing_ok=True)
        return adjusted

    def _speak_voxcpm(self, text: str, volume: float, emotion: str) -> None:
        name = assistant_display_name(self.settings)
        self.status.emit("正在启动 VoxCPM…" if not self._server_ready() else f"{name}正在配音…")
        self._ensure_voxcpm_server()
        self.status.emit(f"{name}正在載入聲音模型並配音…第一次會比較久")
        base_control = str(self.settings.get("tts.voxcpm_control")).strip()
        clone_enabled = self._reference_audio_path-{�m��G����ƭy�.width() - 24
        y = area.bottom() - self.height() + 1
        self.move(x, y)
        self._walk_base_y = y
        self.persist_position()

    def resize_pet(self, size: int) -> None:
        size = max(160, min(420, int(size)))
        old_center_x = self.x() + self.width() // 2
        old_bottom = self.y() + self.height()
        self.settings.set("desktop_pet.size", size, save=False)
        self.settings.set("desktop_pet.last_interaction_epoch", int(time.time()), save=False)
        self.setFixedSize(size, size)
        self._load_pixmaps(size)
        self.set_expression(self._emotion, transient_seconds=2)
        self.move(old_center_x - size // 2, old_bottom - size)
        self._walk_base_y = self.y()
        self._clamp_to_screen()
        self.persist_position()

    def persist_position(self) -> None:
        self.settings.set("desktop_pet.position_x", self.x(), save=False)
        self.settings.set("desktop_pet.position_y", self._walk_base_y or self.y(), save=False)
        self.settings.save()

    def _restore_or_clamp_position(self) -> None:
        x = int(self.settings.get("desktop_pet.position_x", -1))
        y = int(self.settings.get("desktop_pet.position_y", -1))
        if x < 0 or y < 0:
            self.reset_position()
            return
        self.move(x, y)
        self._walk_base_y = y
        self._clamp_to_screen()

    def _screen_area(self):
        screen = QGuiApplication.screenAt(self.frameGeometry().center()) or QGuiApplication.primaryScreen()
        return screen.availableGeometry() if screen is not None else None

    def _clamp_to_screen(self) -> None:
        area = self._screen_area()
        if area is None:
            return
        x = max(area.left(), min(self.x(), area.right() - self.width() + 1))
        y = max(area.top(), min(self.y(), area.bottom() - self.height() + 1))
        self.move(x, y)
        self._walk_base_y = y

    def _wander_step(self) -> None:
        if (
            not self.isVisible()
            or not self.settings.get("desktop_pet.wander_enabled", True)
            or self._drag_offset is not None
            or self._emotion in ACTION_STATES | {"jealous", "sleepy"}
        ):
            self._stop_walking()
            return
        if self._pause_ticks > 0:
            self._pause_ticks -= 1
            self._stop_walking()
            return
        area = self._screen_area()
        if area is None:
            return
        self._walk_ticks += 1
        walk_speed = max(1, min(8, int(self.settings.get("desktop_pet.walk_speed_pixels", 1))))
        next_x = self.x() + self._walk_direction * walk_speed
        left = area.left()
        right = area.right() - self.width() + 1
        if next_x <= left or next_x >= right:
            self._walk_direction *= -1
            next_x = max(left, min(next_x, right))
            self._pause_ticks = self._configured_pause_ticks()
        elif self._walk_ticks % self._configured_idle_action_ticks() == 0:
            self._pause_ticks = self._configured_pause_ticks()
            action = self._idle_actions[self._idle_action_index % len(self._idle_actions)]
            self._idle_action_index += 1
            self.play_action(action, transient_seconds=6)
            return
        self._show_walk_frame()
        self.move(next_x, self._walk_base_y)

    def _show_walk_frame(self) -> None:
        frames = self._walk_frames.get(self._walk_direction, [])
        if not frames:
            return
        frame_index = self._walk_ticks % len(frames)
        self.sprite.setPixmap(frames[frame_index])
        self._walking_active = True

    def _stop_walking(self) -> None:
        if self._walking_active:
            self.set_expression(self._emotion)

    def _check_jealous(self) -> None:
        if not self.settings.get("desktop_pet.enabled", True) or self._emotion == "sleepy":
            return
        last_interaction = int(self.settings.get("desktop_pet.last_interaction_epoch", 0) or 0)
        minutes = max(1, int(self.settings.get("desktop_pet.jealous_minutes", 45)))
        if last_interaction and time.time() - last_interaction >= minutes * 60:
            self.set_expression("jealous")

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_global_pos = event.globalPosition().toPoint()
            self._drag_offset = self._press_global_pos - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._drag_offset is not None:
            release_pos = event.globalPosition().toPoint()
            was_click = self._press_global_pos is not None and (
                release_pos - self._press_global_pos
            ).manhattanLength() <= 6
            self._drag_offset = None
            self._press_global_pos = None
            self._walk_base_y = self.y()
            self._clamp_to_screen()
            self.persist_position()
            if was_click:
                self.record_user_interaction(action="pat")
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.record_user_interaction(action="wave")
            self.open_chat_requested.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        step = 20 if event.angleDelta().y() > 0 else -20
        self.resize_pet(self.width() + step)
        event.accept()

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        name = assistant_display_name(self.settings)
        menu = QMenu()
        open_chat = menu.addAction(f"打開與{name}聊天")
        wander = menu.addAction("暫停自動散步" if self.settings.get("desktop_pet.wander_enabled", True) else "繼續自動散步")
        interact_menu = menu.addMenu(f"和{name}互動")
        wave = interact_menu.addAction("跟她打招呼")
        praise = interact_menu.addAction("誇誇她")
        hug = interact_menu.addAction(f"抱抱{name}")
        comfort = interact_menu.addAction(f"安慰{name}")
        tease = interact_menu.addAction("逗她一下")
        home_menu = menu.addMenu("居家互动")
        pat = home_menu.addAction(f"摸摸{name}的头")
        kiss = home_menu.addAction(f"亲亲{name}")
        work = home_menu.addAction("让她陪你工作")
        snack = home_menu.addAction("一起吃点心")
        daydream = home_menu.addAction("陪她发呆")
        welcome_home = home_menu.addAction("告诉她：我回来了")
        size_menu = menu.addMenu("調整桌寵大小")
        smaller = size_menu.addAction("縮小 20 px")
        default_size = size_menu.addAction("恢復預設 270 px")
        larger = size_menu.addAction("放大 20 px")
        sleep = menu.addAction(f"叫醒{name}" if self._emotion == "sleepy" else f"讓{name}睡覺")
        reset = menu.addAction("回到螢幕右下角")
        menu.addSeparator()
        hide = menu.addAction("隱藏桌寵")
        chosen = menu.exec(event.globalPos())
        if chosen == open_chat:
            self.record_user_interaction()
            self.open_chat_requested.emit()
        elif chosen == wander:
            enabled = not bool(self.settings.get("desktop_pet.wander_enabled", True))
            self.settings.set("desktop_pet.wander_enabled", enabled)
        elif chosen == wave:
            self.record_user_interaction(action="wave")
        elif chosen == praise:
            self.record_user_interaction(action="cheer")
        elif chosen == hug:
            self.record_user_interaction(action="hug")
        elif chosen == comfort:
            self.record_user_interaction(action="comfort")
        elif chosen == tease:
            self.record_user_interaction(action="surprised")
        elif chosen == pat:
            self.record_user_interaction(action="pat")
        elif chosen == kiss:
            self.record_user_interaction(action="kiss")
        elif chosen == work:
            self.record_user_interaction(action="work")
        elif chosen == snack:
            self.record_user_interaction(action="snack")
        elif chosen == daydream:
            self.record_user_interaction(action="daydream")
        elif chosen == welcome_home:
            self.record_user_interaction(action="welcome_home")
        elif chosen == smaller:
            self.resize_pet(self.width() - 20)
        elif chosen == default_size:
            self.resize_pet(270)
        elif chosen == larger:
            self.resize_pet(self.width() + 20)
        elif chosen == sleep:
            if self._emotion == "sleepy":
                self.record_user_interaction()
            else:
                self.set_expression("sleepy")
        elif chosen == reset:
            self.reset_position()
        elif chosen == hide:
            self.request_hide()
