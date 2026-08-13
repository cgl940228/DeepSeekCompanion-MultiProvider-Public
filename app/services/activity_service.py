from __future__ import annotations

import ctypes
import threading
from collections import deque
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, QThreadPool, QTimer, Qt, Signal
from PySide6.QtGui import QGuiApplication, QPixmap

from app.config.settings import Settings
from app.services.game_context import GameMatch, detect_game
from app.services.screen_ocr_service import ScreenOcrService
from app.services.workers import FunctionWorker


PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


@dataclass(frozen=True, slots=True)
class ForegroundWindow:
    handle: int
    application: str
    title: str


@dataclass(frozen=True, slots=True)
class ActivitySample:
    timestamp: datetime
    application: str
    title: str


@dataclass(frozen=True, slots=True)
class ObservationSample:
    timestamp: datetime
    application: str
    title: str
    text: str


def _terms(value: str) -> list[str]:
    normalized = value.replace("，", ",").replace("\n", ",").replace(";", ",")
    return [part.strip().casefold() for part in normalized.split(",") if part.strip()]


def _application_name(value: str) -> str:
    return Path(value.strip()).stem.casefold()


def changed_text(previous: str, current: str, maximum: int = 1800) -> str:
    """Return only newly visible OCR lines, without retaining raw screenshots."""
    current_lines = [" ".join(line.split()) for line in current.splitlines() if line.strip()]
    if not current_lines:
        return ""
    previous_lines = {" ".join(line.split()).casefold() for line in previous.splitlines() if line.strip()}
    additions: list[str] = []
    seen: set[str] = set()
    for line in current_lines:
        key = line.casefold()
        if key in previous_lines or key in seen:
            continue
        seen.add(key)
        additions.append(line)
    result = "\n".join(additions)
    if len(result) > maximum:
        result = result[:maximum].rstrip() + "\n[文字变化过长，已截断]"
    return result


def foreground_window_info() -> ForegroundWindow:
    """Return the foreground Win32 window, executable name and visible title."""
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = user32.GetForegroundWindow()
    if not handle:
        return ForegroundWindow(0, "", "")
    length = user32.GetWindowTextLengthW(handle)
    title_buffer = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(handle, title_buffer, length + 1)
    process_id = wintypes.DWORD()
    user32.GetWindowThreadProcessId(handle, ctypes.byref(process_id))
    process = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, process_id.value)
    application = ""
    if process:
        try:
            size = wintypes.DWORD(32768)
            path_buffer = ctypes.create_unicode_buffer(size.value)
            if kernel32.QueryFullProcessImageNameW(process, 0, path_buffer, ctypes.byref(size)):
                application = Path(path_buffer.value).stem
        finally:
            kernel32.CloseHandle(process)
    return ForegroundWindow(int(handle), application, title_buffer.value.strip())


def foreground_window() -> tuple[str, str]:
    """Compatibility wrapper used by manual screen sharing."""
    info = foreground_window_info()
    return info.application, info.title


class ActivityService(QObject):
    """Opt-in, memory-only activity sampler and allowlisted local OCR observer."""

    changed = Signal(str)
    game_changed = Signal(str, str)

    def __init__(self, settings: Settings) -> None:
        super().__init__()
        self.settings = settings
        self._samples: deque[ActivitySample] = deque(maxlen=500)
        self._observations: deque[ObservationSample] = deque(maxlen=80)
        self._last_observed_text: dict[str, tuple[datetime, str]] = {}
        self._lock = threading.RLock()
        self._ocr = ScreenOcrService()
        self._pool = QThreadPool.globalInstance()
        self._workers: set[FunctionWorker] = set()
        self._ocr_busy = False
        self._last_observation_attempt: datetime | None = None
        self._generation = 0
        self._last_state = ""
        self._current_game: GameMatch | None = None
        self._last_game_seen: datetime | None = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.sample)
        self.refresh_config()

    def start(self) -> None:
        self.timer.start()
        if self.enabled:
            self.sample()

    def stop(self) -> None:
        self.timer.stop()
        self.clear()

    @property
    def enabled(self) -> bool:
        return bool(self.settings.get("activity.enabled", False))

    @property
    def observation_enabled(self) -> bool:
        return self.enabled and bool(self.settings.get("activity.observation_enabled", False))

    @property
    def state(self) -> str:
        return self._last_state

    @property
    def current_game(self) -> GameMatch | None:
        return self._current_game

    def allowed_applications(self) -> set[str]:
        return {
            _application_name(term)
            for term in _terms(str(self.settings.get("activity.allowed_apps", "")))
            if _application_name(term)
        }

    def is_allowed(self, application: str) -> bool:
        return _application_name(application) in self.allowed_applications()

    def refresh_config(self) -> None:
        seconds = max(5, int(self.settings.get("activity.sample_seconds", 10)))
        self.timer.setInterval(seconds * 1000)
        self._last_observation_attempt = None
        if not self.settings.get("activity.game_detection_enabled", True):
            self._last_game_seen = None
            self._set_current_game(None)
        if not self.enabled:
            self.clear()
        elif self.observation_enabled and not self.allowed_applications():
            self._emit_state("安全观察：尚未指定应用")
        elif self.observation_enabled:
            self._emit_state("安全观察：等待指定应用成为前台")
        else:
            self._emit_state("活动感知：仅应用与窗口标题")

    def clear(self) -> None:
        with self._lock:
            self._samples.clear()
            self._observations.clear()
            self._last_observed_text.clear()
            self._generation += 1
        self._set_current_game(None)
        self._emit_state("安全观察：已关闭")

    def _set_current_game(self, game: GameMatch | None) -> None:
        if game == self._current_game:
            return
        self._current_game = game
        self.game_changed.emit(
            game.display_name if game else "",
            game.outfit_theme if game else "",
        )

    def _update_game(self, application: str, title: str, now: datetime) -> None:
        if not self.settings.get("activity.game_detection_enabled", True):
            self._last_game_seen = None
            self._set_current_game(None)
            return
        match = detect_game(application, title)
        if match is not None:
            self._last_game_seen = now
            self._set_current_game(match)
            return
        hold_minutes = max(1, int(self.settings.get("activity.game_hold_minutes", 5)))
        if self._current_game and self._last_game_seen:
            if (now - self._last_game_seen).total_seconds() >= hold_minutes * 60:
                self._last_game_seen = None
                self._set_current_game(None)

    def _emit_state(self, message: str) -> None:
        if message == self._last_state:
            return
        self._last_state = message
        self.changed.emit(message)

    def is_excluded(self, application: str, title: str) -> bool:
        app = application.casefold()
        combined = f"{application} {title}".casefold()
        excluded_apps = _terms(str(self.settings.get("activity.excluded_apps", "")))
        excluded_terms = _terms(str(self.settings.get("activity.excluded_terms", "")))
        return any(term in app for term in excluded_apps) or any(term in combined for term in excluded_terms)

    def sample(self) -> None:
        if not self.enabled:
            return
        info = foreground_window_info()
        if not info.application:
            self._emit_state("安全观察：等待可读取的前台窗口")
            return
        if self.is_excluded(info.application, info.title):
            self._emit_state("安全观察：敏感窗口已自动暂停")
            return
        now = datetime.now().astimezone()
        self._update_game(info.application, info.title, now)
        if self.observation_enabled and not self.is_allowed(info.application):
            self._emit_state("安全观察：等待指定应用成为前台")
            return

        title = info.title if self.settings.get("activity.share_window_titles", True) else ""
        sample = ActivitySample(now, info.application, title)
        with self._lock:
            if not self._samples or (
                self._samples[-1].application != sample.application
                or self._samples[-1].title != sample.title
            ):
                self._samples.append(sample)
            self._prune(now)

        if not self.observation_enabled:
            self._emit_state("活动感知：仅应用与窗口标题")
            return
        if not self.allowed_applications():
            self._emit_state("安全观察：尚未指定应用")
            return
        if self._ocr_busy:
            return
        interval = max(15, int(self.settings.get("activity.observation_interval_seconds", 30)))
        if self._last_observation_attempt and (now - self._last_observation_attempt).total_seconds() < interval:
            return
        self._last_observation_attempt = now
        self._capture_for_local_ocr(info, title)

    @staticmethod
    def _pixmap_png(pixmap: QPixmap) -> bytes:
        maximum = max(pixmap.width(), pixmap.height())
        image = pixmap
        if maximum > 2000:
            image = pixmap.scaled(
                2000,
                2000,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        data = QByteArray()
        buffer = QBuffer(data)
        if not buffer.open(QIODevice.OpenModeFlag.WriteOnly) or not image.save(buffer, "PNG"):
            raise RuntimeError("无法在内存中准备观察画面。")
        buffer.close()
        return bytes(data)

    def _capture_for_local_ocr(self, info: ForegroundWindow, shared_title: str) -> None:
        screen = QGuiApplication.primaryScreen()
        pixmap = screen.grabWindow(info.handle) if screen is not None else QPixmap()
        if pixmap.isNull():
            self._emit_state("安全观察：该窗口禁止截取或暂时不可用")
            return
        try:
            png_data = self._pixmap_png(pixmap)
        except RuntimeError as exc:
            self._emit_state(f"安全观察：{exc}")
            return
        generation = self._generation
        self._ocr_busy = True
        self._emit_state(f"安全观察：正在本机读取 {info.application}")
        worker = FunctionWorker(self._ocr.extract_text, png_data)
        worker.setAutoDelete(False)
        self._workers.add(worker)
        worker.signals.result.connect(
            lambda value, app=info.application, title=shared_title, token=generation:
            self._record_observation(app, title, str(value), token)
        )
        worker.signals.error.connect(lambda _message: self._emit_state("安全观察：本机 OCR 暂时失败"))
        worker.signals.finished.connect(self._observation_finished)
        worker.signals.done.connect(self._release_worker)
        self._pool.start(worker)

    def _observation_finished(self) -> None:
        self._ocr_busy = False

    def _release_worker(self, worker: object) -> None:
        self._workers.discard(worker)

    def _record_observation(self, application: str, title: str, text: str, generation: int) -> None:
        if generation != self._generation or not self.observation_enabled:
            return
        key = _application_name(application)
        now = datetime.now().astimezone()
        previous = self._last_observed_text.get(key, (now, ""))[1]
        self._last_observed_text[key] = (now, text)
        changes = changed_text(previous, text)
        if not changes:
            self._emit_state(f"安全观察：{application} 没有新的可分享文字")
            return
        with self._lock:
            self._observations.append(ObservationSample(now, application, title, changes))
            self._prune(now)
        self._emit_state(f"安全观察：已记录 {application} 的文字变化（仅内存）")

    def _prune(self, now: datetime) -> None:
        cutoff = now - timedelta(minutes=max(5, int(self.settings.get("activity.retention_minutes", 60))))
        while self._samples and self._samples[0].timestamp < cutoff:
            self._samples.popleft()
        while self._observations and self._observations[0].timestamp < cutoff:
            self._observations.popleft()
        stale_apps = [
            application
            for application, (timestamp, _text) in self._last_observed_text.items()
            if timestamp < cutoff
        ]
        for application in stale_apps:
            self._last_observed_text.pop(application, None)

    def summary(self, limit: int = 8) -> str:
        if not self.enabled:
            return "活动感知未启用"
        now = datetime.now().astimezone()
        with self._lock:
            self._prune(now)
            samples = list(self._samples)
            observations = list(self._observations)
        sections: list[str] = []
        if self._current_game is not None:
            sections.append(
                f"前台程序识别为游戏《{self._current_game.display_name}》。"
                "这只能证明该游戏最近位于前台，不能证明仓露本人在家，也不能得知具体玩法、战况或账号资料。"
            )
        if samples:
            unique: list[ActivitySample] = []
            seen: set[tuple[str, str]] = set()
            for item in reversed(samples):
                key = (item.application, item.title)
                if key not in seen:
                    seen.add(key)
                    unique.append(item)
                if len(unique) >= limit:
                    break
            activity_lines = []
            for item in reversed(unique):
                label = item.application + (f" — {item.title}" if item.title else "")
                activity_lines.append(f"{item.timestamp:%H:%M} {label}")
            sections.append("最近允许分享的前台活动：\n" + "\n".join(activity_lines))
        if observations:
            observation_lines = []
            for item in observations[-4:]:
                label = item.application + (f" — {item.title}" if item.title else "")
                observation_lines.append(f"{item.timestamp:%H:%M} {label}\n{item.text}")
            sections.append(
                "指定应用的本机 OCR 文字变化（敏感资料已遮蔽，可能不完整）：\n"
                + "\n---\n".join(observation_lines)
            )
        return "\n\n".join(sections) if sections else "最近没有可分享的前台活动"
