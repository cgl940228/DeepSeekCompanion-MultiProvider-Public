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

from app.config.settings import Settings, app_data_dir


LOGGER = logging.getLogger(__name__)
NON_SPOKEN_PREFIXES = ("[汐汐在家]", "[汐汐心里想]")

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
            raise RuntimeError(f"找不到汐汐的参考音讯：{reference_audio}")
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
        self.status.emit("正在启动 VoxCPM…" if not self._server_ready() else "汐汐正在配音…")
        self._ensure_voxcpm_server()
        self.status.emit("汐汐正在載入聲音模型並配音…第一次會比較久")
        base_control = str(self.settings.get("tts.voxcpm_control")).strip()
        clone_enabled = self._reference_audio_path().is_file()
        response = httpx.post(
            f"{self._server_url()}/v1/audio/speech",
            json={
                "input": text,
                "control": request_voice_control(base_control, emotion, clone_enabled),
                "cfg_value": 2.0,
                "inference_timesteps": 10,
            },
            timeout=httpx.Timeout(900.0, connect=5.0),
        )
        response.raise_for_status()
        winsound.PlaySound(None, winsound.SND_PURGE)
        if self._last_audio_path:
            self._last_audio_path.unlink(missing_ok=True)
        self._last_audio_path = self._save_audio(response.content, max(0.0, min(1.0, volume)))
        winsound.PlaySound(str(self._last_audio_path), winsound.SND_FILENAME | winsound.SND_ASYNC)
        self.status.emit("汐汐已完成配音")

    def _speak_sapi(self, text: str, rate: int, volume: float, voice: str) -> None:
        engine = self._get_engine()
        engine.setProperty("rate", rate)
        engine.setProperty("volume", max(0.0, min(1.0, volume)))
        if voice:
            engine.setProperty("voice", voice)
        engine.say(text)
        engine.runAndWait()

    def speak(self, text: str, emotion: str = "neutral") -> None:
        if not should_speak_text(text):
            self.status.emit("在家动态与内心独白不会朗读")
            return

        def run() -> None:
            try:
                with self._lock:
                    spoken_text = clean_spoken_text(text)
                    if not spoken_text:
                        self.status.emit("回复只有动作描述，已跳过朗读")
                        return
                    rate = int(self.settings.get("tts.rate"))
                    volume = float(self.settings.get("tts.volume"))
                    voice = str(self.settings.get("tts.voice"))
                    if self.settings.get("tts.backend") == "voxcpm":
                        self._speak_voxcpm(spoken_text, volume, emotion)
                    else:
                        self._speak_sapi(spoken_text, rate, volume, voice)
            except Exception as exc:
                LOGGER.exception("TTS failed")
                self.error.emit(f"语音生成失败：{exc}")

        threading.Thread(target=run, name="companion-tts", daemon=True).start()

    def stop(self) -> None:
        winsound.PlaySound(None, winsound.SND_PURGE)
        if self._engine:
            self._engine.stop()

    def shutdown(self) -> None:
        self.stop()
        if self._server_process and self._server_process.poll() is None:
            self._server_process.terminate()
        if self._last_audio_path:
            self._last_audio_path.unlink(missing_ok=True)
