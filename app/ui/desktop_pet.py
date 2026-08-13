from __future__ import annotations

import math
import time
from pathlib import Path

from PySide6.QtCore import QPoint, QPointF, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QContextMenuEvent, QGuiApplication, QMouseEvent, QPainter, QPainterPath, QPen, QPixmap, QTransform, QWheelEvent
from PySide6.QtWidgets import QLabel, QMenu, QVBoxLayout, QWidget

from app.config.settings import Settings
from app.services.emotion_service import ACTION_STATES, HOME_ACTION_STATES, PET_STATES, infer_pet_state


def sleep_animation_state(tick: int) -> tuple[float, tuple[float, float, float]]:
    """Return a fixed body scale and staggered Z-bubble progress."""
    breath = 1.0
    cycle = (tick % 72) / 72.0
    return breath, tuple((cycle + offset) % 1.0 for offset in (0.0, 1 / 3, 2 / 3))


def animation_interval(base_ms: int, speed_percent: int) -> int:
    """Scale an animation timer while keeping CPU use and motion stable."""
    speed = max(50, min(200, int(speed_percent)))
    return max(16, round(base_ms * 100 / speed))


def wander_ticks(seconds: int, interval_ms: int = 140) -> int:
    """Convert a user-facing duration to at least one wander timer tick."""
    return max(1, round(max(1, int(seconds)) * 1000 / max(1, interval_ms)))


HOME_ACTION_ORDER = ("pat", "kiss", "work", "snack", "daydream", "welcome_home")
OUTFIT_THEMES = (
    "overwatch", "star_rail", "genshin", "delta_force",
    "girls_frontline_2", "lifeafter", "counter_strike_online", "valorant",
    "fantasy", "tactical", "racing", "block",
)
def weighted_home_actions(weights: object) -> tuple[str, ...]:
    """Build a stable idle-action cycle; zero disables one animation."""
    configured = weights if isinstance(weights, dict) else {}
    result: list[str] = []
    for action in HOME_ACTION_ORDER:
        raw_weight = configured.get(action, 0)
        try:
            weight = max(0, min(10, int(raw_weight)))
        except (TypeError, ValueError):
            weight = 0
        result.extend([action] * weight)
    return tuple(result)


class DesktopPet(QWidget):
    """Transparent, draggable desktop companion with lightweight wandering."""

    open_chat_requested = Signal()
    hidden_by_user = Signal()

    def __init__(self, settings: Settings) -> None:
        super().__init__(None)
        self.settings = settings
        self._drag_offset: QPoint | None = None
        self._press_global_pos: QPoint | None = None
        self._walk_base_y = 0
        self._walk_direction = -1
        self._walk_ticks = 0
        self._pause_ticks = 55
        self._emotion = "neutral"
        self._pixmaps: dict[str, QPixmap] = {}
        self._outfit_pixmaps: dict[str, QPixmap] = {}
        self._outfit_theme = ""
        self._walk_frames: dict[int, list[QPixmap]] = {-1: [], 1: []}
        self._walking_active = False
        self._sleep_ticks = 0
        self._action_ticks = 0
        self._action_motion_limit = 0
        self._idle_action_index = 0
        self._idle_actions: tuple[str, ...] = ("stretch", "curious", "wave")

        flags = (
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setObjectName("desktopPet")
        self.setWindowTitle("汐汐桌寵")
        self.setToolTip("汐汐 · 拖動移動，滾輪調整大小，雙擊開啟聊天，右鍵查看更多操作")
        self.setStyleSheet(
            "QWidget#desktopPet { background: transparent; }"
            "QLabel#petSprite { background: transparent; border: none; padding: 0; }"
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.sprite = QLabel()
        self.sprite.setObjectName("petSprite")
        self.sprite.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.sprite)

        self._sleep_timer = QTimer(self)
        self._sleep_timer.setInterval(110)
        self._sleep_timer.timeout.connect(self._sleep_step)

        self._reaction_timer = QTimer(self)
        self._reaction_timer.setSingleShot(True)
        self._reaction_timer.timeout.connect(lambda: self.set_expression("neutral"))

        self._action_timer = QTimer(self)
        self._action_timer.setInterval(80)
        self._action_timer.timeout.connect(self._action_step)

        self._jealous_timer = QTimer(self)
        self._jealous_timer.setInterval(15_000)
        self._jealous_timer.timeout.connect(self._check_jealous)
        self._jealous_timer.start()

        self._wander_timer = QTimer(self)
        self._wander_timer.setInterval(140)
        self._wander_timer.timeout.connect(self._wander_step)
        self._wander_timer.start()

        last_interaction = int(self.settings.get("desktop_pet.last_interaction_epoch", 0) or 0)
        if last_interaction <= 0:
            self.settings.set("desktop_pet.last_interaction_epoch", int(time.time()))
        self.refresh_config(show_if_enabled=False)

    @property
    def emotion(self) -> str:
        return self._emotion

    @property
    def outfit_theme(self) -> str:
        return self._outfit_theme

    def refresh_config(self, *, show_if_enabled: bool = True) -> None:
        size = max(160, min(420, int(self.settings.get("desktop_pet.size", 270))))
        self.setFixedSize(size, size)
        self._load_pixmaps(size)
        self._apply_animation_config()
        self._refresh_idle_actions()
        self._pause_ticks = max(self._pause_ticks, self._configured_pause_ticks())
        self.set_expression(self._emotion)
        self._walk_base_y = self.y()
        if show_if_enabled:
            if self.settings.get("desktop_pet.enabled", True):
                self.show_pet()
            else:
                self.hide()

    def _apply_animation_config(self) -> None:
        speed = int(self.settings.get("desktop_pet.animation_speed_percent", 100))
        self._action_timer.setInterval(animation_interval(80, speed))
        self._sleep_timer.setInterval(animation_interval(110, speed))

    def _configured_pause_ticks(self) -> int:
        seconds = int(self.settings.get("desktop_pet.wander_pause_seconds", 8))
        return wander_ticks(seconds, self._wander_timer.interval())

    def _configured_idle_action_ticks(self) -> int:
        seconds = int(self.settings.get("desktop_pet.idle_action_interval_seconds", 73))
        return wander_ticks(seconds, self._wander_timer.interval())

    def _motion_intensity(self) -> float:
        percent = int(self.settings.get("desktop_pet.motion_intensity_percent", 100))
        return max(0, min(200, percent)) / 100.0

    def _refresh_idle_actions(self) -> None:
        home_actions = weighted_home_actions(
            self.settings.get("desktop_pet.home_animation_weights", {})
        )
        self._idle_actions = ("stretch", "curious", "wave") + home_actions
        if self._idle_action_index >= len(self._idle_actions):
            self._idle_action_index = 0

    def _load_pixmaps(self, size: int) -> None:
        resource_dir = Path(__file__).resolve().parents[1] / "resources" / "pet"
        self._pixmaps.clear()
        for emotion in PET_STATES:
            filename = "sleepy-lying.png" if emotion == "sleepy" else f"{emotion}.png"
            pixmap = QPixmap(str(resource_dir / filename))
            if not pixmap.isNull():
                self._pixmaps[emotion] = pixmap.scaled(
                    size,
                    size,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
        self._outfit_pixmaps.clear()
        for theme in OUTFIT_THEMES:
            pixmap = QPixmap(str(resource_dir / f"outfit-{theme}.png"))
            if not pixmap.isNull():
                self._outfit_pixmaps[theme] = pixmap.scaled(
                    size,
                    size,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
        self._walk_frames = {-1: [], 1: []}
        mirror = QTransform().scale(-1, 1)
        for index in range(1, 9):
            pixmap = QPixmap(str(resource_dir / f"walk-{index}.png"))
            if pixmap.isNull():
                continue
            left = pixmap.scaled(
                size,
                size,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self._walk_frames[-1].append(left)
            self._walk_frames[1].append(
                left.transformed(mirror, Qt.TransformationMode.SmoothTransformation)
            )

    def set_expression(self, emotion: str, *, transient_seconds: int = 0) -> None:
        selected = emotion if emotion in self._pixmaps else "neutral"
        if selected in ACTION_STATES:
            self.play_action(selected, transient_seconds=transient_seconds or 7)
            return
        self._action_timer.stop()
        pixmap = (
            self._outfit_pixmaps.get(self._outfit_theme)
            if selected == "neutral" and self._outfit_theme
            else self._pixmaps.get(selected)
        )
        if pixmap is not None:
            self.sprite.setPixmap(pixmap)
            self._emotion = selected
            self._walking_active = False
        if selected == "sleepy":
            if not self._sleep_timer.isActive():
                self._sleep_ticks = 0
                self._sleep_timer.start()
            self._sleep_step()
        else:
            self._sleep_timer.stop()
        if transient_seconds > 0:
            self._reaction_timer.start(transient_seconds * 1000)
            self._pause_ticks = max(self._pause_ticks, round(transient_seconds * 1000 / self._wander_timer.interval()))
        elif selected in {"jealous", "sleepy"}:
            self._reaction_timer.stop()

    def set_outfit(self, theme: str) -> None:
        """Switch the neutral costume used while a recognized game is active."""
        selected = theme if theme in self._outfit_pixmaps else ""
        if selected == self._outfit_theme:
            return
        self._outfit_theme = selected
        if self._emotion == "neutral" and not self._walking_active:
            self.set_expression("neutral")

    def play_action(self, action: str, *, transient_seconds: int = 7) -> None:
        """Play a short motion profile over an action-specific transparent pose."""
        selected = action if action in ACTION_STATES and action in self._pixmaps else "neutral"
        if selected == "neutral":
            self.set_expression(selected, transient_seconds=transient_seconds)
            return
        self._sleep_timer.stop()
        self._emotion = selected
        self._walking_active = False
        self._action_ticks = 0
        motion_ceiling = 8.0 if selected in {"work", "snack", "daydream"} else 3.6
        motion_seconds = min(max(float(transient_seconds), 1.2), motion_ceiling)
        self._action_motion_limit = max(1, round(motion_seconds * 1000 / self._action_timer.interval()))
        self._action_timer.start()
        self._action_step()
        self._reaction_timer.start(max(1, transient_seconds) * 1000)
        self._pause_ticks = max(
            self._pause_ticks,
            round(max(1, transient_seconds) * 1000 / self._wander_timer.interval()),
        )

    def _action_step(self) -> None:
        action = self._emotion
        source = self._pixmaps.get(action)
        if action not in ACTION_STATES or source is None or source.isNull():
            self._action_timer.stop()
            return
        if self._action_ticks >= self._action_motion_limit:
            self._action_timer.stop()
            self.sprite.setPixmap(source)
            return

        progress = min(1.0, self._action_ticks / max(1, self._action_motion_limit - 1))
        phase = self._action_ticks * 0.48
        if action == "welcome_home" and progress < 0.52:
            frames = self._walk_frames.get(-1, [])
            if frames:
                source = frames[(self._action_ticks // 2) % len(frames)]
        offset_x = 0.0
        offset_y = 0.0
        angle = 0.0
        scale = 1.0
        if action == "wave":
            angle = math.sin(phase) * 2.2
            offset_y = -abs(math.sin(phase)) * 2.5
        elif action == "cheer":
            offset_y = -abs(math.sin(phase)) * 7.0
            scale = 1.0 + abs(math.sin(phase)) * 0.018
        elif action == "comfort":
            scale = 1.0 + (math.sin(phase * 0.45) + 1.0) * 0.008
            offset_x = -abs(math.sin(phase * 0.45)) * 2.0
        elif action == "angry":
            offset_x = math.sin(phase * 2.4) * 3.5
            offset_y = abs(math.sin(phase * 1.2)) * 2.0
        elif action == "curious":
            angle = math.sin(phase * 0.55) * 2.6
        elif action == "hug":
            scale = 1.0 + (math.sin(phase * 0.55) + 1.0) * 0.012
            offset_y = -abs(math.sin(phase * 0.55)) * 2.0
        elif action == "surprised":
            scale = 1.0 + abs(math.sin(phase * 0.75)) * 0.035
            offset_y = -abs(math.sin(phase * 0.75)) * 4.0
        elif action == "stretch":
            scale = 1.0 + (math.sin(phase * 0.35) + 1.0) * 0.008
            offset_y = -abs(math.sin(phase * 0.35)) * 3.0
        elif action == "pat":
            scale = 1.0 + abs(math.sin(phase * 0.75)) * 0.025
            offset_y = abs(math.sin(phase * 0.75)) * 3.5
        elif action == "kiss":
            approach = math.sin(math.pi * progress)
            scale = 1.0 + approach * 0.09
            offset_y = -approach * 5.0
        elif action == "work":
            angle = math.sin(phase * 0.22) * 0.8
            scale = 1.0 + (math.sin(phase * 0.32) + 1.0) * 0.005
        elif action == "snack":
            chew = abs(math.sin(phase * 1.25))
            scale = 1.0 + chew * 0.012
            offset_y = -chew * 1.8
        elif action == "daydream":
            angle = math.sin(phase * 0.24) * 1.8
            offset_y = math.sin(phase * 0.31) * 1.8
            scale = 1.0 + (math.sin(phase * 0.28) + 1.0) * 0.006
        elif action == "welcome_home":
            if progress < 0.52:
                run_progress = progress / 0.52
                offset_x = (1.0 - run_progress) * 34.0
                offset_y = -abs(math.sin(phase * 1.4)) * 4.5
                scale = 0.92 + run_progress * 0.08
            else:
                greet_progress = (progress - 0.52) / 0.48
                offset_y = -abs(math.sin(greet_progress * math.pi * 2.0)) * 6.0
                scale = 1.0 + abs(math.sin(greet_progress * math.pi)) * 0.025

        intensity = self._motion_intensity()
        offset_x *= intensity
        offset_y *= intensity
        angle *= intensity
        scale = 1.0 + (scale - 1.0) * intensity

        size = self.width()
        frame = QPixmap(size, size)
        frame.fill(Qt.GlobalColor.transparent)
        painter = QPainter(frame)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.save()
        painter.translate(size / 2 + offset_x, size / 2 + offset_y)
        painter.rotate(angle)
        painter.scale(scale, scale)
        painter.translate(-size / 2, -size / 2)
        painter.drawPixmap(QRect(0, 0, size, size), source)
        painter.restore()
        self._draw_action_effects(painter, action, progress, phase, intensity)
        painter.end()
        self.sprite.setPixmap(frame)
        self._action_ticks += 1

    @staticmethod
    def _draw_heart(painter: QPainter, x: float, y: float, size: float, opacity: float) -> None:
        painter.save()
        painter.setOpacity(max(0.0, min(1.0, opacity)))
        painter.setPen(QPen(Qt.PenStyle.NoPen))
        painter.setBrush(QColor("#F08DA8"))
        path = QPainterPath()
        path.moveTo(x, y + size * 0.28)
        path.cubicTo(x - size * 0.58, y - size * 0.08, x - size * 0.52, y - size * 0.58, x, y - size * 0.22)
        path.cubicTo(x + size * 0.52, y - size * 0.58, x + size * 0.58, y - size * 0.08, x, y + size * 0.28)
        painter.drawPath(path)
        painter.restore()

    def _draw_action_effects(
        self,
        painter: QPainter,
        action: str,
        progress: float,
        phase: float,
        intensity: float,
    ) -> None:
        if intensity <= 0:
            return
        size = float(self.width())
        if action == "kiss":
            rise = progress * size * 0.16
            fade = math.sin(math.pi * progress)
            self._draw_heart(painter, size * 0.26, size * 0.36 - rise, size * 0.055, fade * intensity)
            self._draw_heart(painter, size * 0.72, size * 0.31 - rise * 0.7, size * 0.042, fade * 0.82 * intensity)
        elif action == "pat":
            pulse = (math.sin(phase * 0.7) + 1.0) / 2.0
            self._draw_heart(painter, size * 0.73, size * 0.27 - pulse * size * 0.025, size * 0.045, (0.45 + pulse * 0.45) * intensity)
        elif action == "daydream":
            painter.save()
            painter.setPen(QPen(QColor("#CDECF7"), max(1.5, size * 0.006)))
            painter.setBrush(QColor(205, 236, 247, 105))
            drift = (math.sin(phase * 0.25) + 1.0) * size * 0.008
            for index, radius in enumerate((0.017, 0.025, 0.036)):
                bubble_size = size * radius * 2.0
                x = size * (0.70 + index * 0.055) + drift
                y = size * (0.32 - index * 0.065)
                painter.drawEllipse(QRect(round(x), round(y), round(bubble_size), round(bubble_size)))
            painter.restore()
        elif action == "snack":
            painter.save()
            painter.setOpacity(0.45 + abs(math.sin(phase * 0.45)) * 0.25)
            painter.setPen(QPen(QColor("#D9F0F8"), max(1.5, size * 0.005), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            for index in range(2):
                x = size * (0.66 + index * 0.035)
                y = size * (0.30 - index * 0.02)
                painter.drawArc(QRect(round(x), round(y), round(size * 0.035), round(size * 0.09)), 20 * 16, 120 * 16)
            painter.restore()

    def _sleep_step(self) -> None:
        if self._emotion != "sleepy":
            self._sleep_timer.stop()
            return
        source = self._pixmaps.get("sleepy")
        if source is None or source.isNull():
            return
        size = self.width()
        _body_scale, bubble_progress = sleep_animation_state(self._sleep_ticks)
        frame = QPixmap(size, size)
        frame.fill(Qt.GlobalColor.transparent)
        painter = QPainter(frame)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(QRect(0, 0, size, size), source)

        if self.settings.get("desktop_pet.sleep_zzz_enabled", True):
            for index, progress in enumerate(bubble_progress):
                fade = max(0.0, math.sin(math.pi * progress))
                painter.setOpacity(0.82 * fade)
                drift = math.sin((progress * math.tau) + index) * size * 0.012
                x = size * (0.23 + progress * 0.06) + drift
                y = size * (0.46 - progress * 0.27)
                glyph_width = size * (0.048 + progress * 0.018)
                glyph_height = glyph_width * 0.72
                painter.setPen(
                    QPen(
                        QColor("#B8E4F6"),
                        max(2.0, size * 0.007),
                        Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap,
                        Qt.PenJoinStyle.RoundJoin,
                    )
                )
                painter.drawLine(QPointF(x, y), QPointF(x + glyph_width, y))
                painter.drawLine(QPointF(x + glyph_width, y), QPointF(x, y + glyph_height))
                painter.drawLine(QPointF(x, y + glyph_height), QPointF(x + glyph_width, y + glyph_height))
        painter.end()
        self.sprite.setPixmap(frame)
        self._sleep_ticks += 1

    def react_to_text(self, text: str) -> None:
        state = infer_pet_state(text)
        duration = 8 if state in ACTION_STATES else 20
        self.set_expression(state, transient_seconds=duration)

    def record_user_interaction(self, text: str = "", *, action: str = "wave") -> None:
        self.settings.set("desktop_pet.last_interaction_epoch", int(time.time()))
        state = infer_pet_state(text) if text else action
        duration = 8 if state in ACTION_STATES else 20
        self.set_expression(state, transient_seconds=duration)

    def show_pet(self) -> None:
        self.show()
        self.raise_()
        QTimer.singleShot(0, self._restore_or_clamp_position)

    def request_hide(self) -> None:
        self.hide()
        self.hidden_by_user.emit()

    def reset_position(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        x = area.right() - self.width() - 24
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
        menu = QMenu()
        open_chat = menu.addAction("打開與汐汐聊天")
        wander = menu.addAction("暫停自動散步" if self.settings.get("desktop_pet.wander_enabled", True) else "繼續自動散步")
        interact_menu = menu.addMenu("和汐汐互動")
        wave = interact_menu.addAction("跟她打招呼")
        praise = interact_menu.addAction("誇誇她")
        hug = interact_menu.addAction("抱抱汐汐")
        comfort = interact_menu.addAction("安慰汐汐")
        tease = interact_menu.addAction("逗她一下")
        home_menu = menu.addMenu("居家互动")
        pat = home_menu.addAction("摸摸汐汐的头")
        kiss = home_menu.addAction("亲亲汐汐")
        work = home_menu.addAction("让她陪你工作")
        snack = home_menu.addAction("一起吃点心")
        daydream = home_menu.addAction("陪她发呆")
        welcome_home = home_menu.addAction("告诉她：我回来了")
        size_menu = menu.addMenu("調整桌寵大小")
        smaller = size_menu.addAction("縮小 20 px")
        default_size = size_menu.addAction("恢復預設 270 px")
        larger = size_menu.addAction("放大 20 px")
        sleep = menu.addAction("叫醒汐汐" if self._emotion == "sleepy" else "讓汐汐睡覺")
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
