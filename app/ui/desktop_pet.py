from __future__ import annotations

import math
import time
from pathlib import Path

from PySide6.QtCore import QPoint, QPointF, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QContextMenuEvent, QGuiApplication, QMouseEvent, QPainter, QPainterPath, QPen, QPixmap, QTransform, QWheelEvent
from PySide6.QtWidgets import QLabel, QMenu, QVBoxLayout, QWidget

from app.config.settings import Settings, assistant_display_name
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
        name = assistant_display_name(settings)
        self.setWindowTitle(f"{name}æ¡Œå¯µ")
        self.setToolTip(f"{name} Â· æ‹–å‹•ç§»å‹•ï¼Œæ»¾è¼ªèª¿æ•´å¤§å°ï¼Œé›™æ“Šé–‹å•ŸèŠå¤©ï¼Œå³éµæŸ¥çœ‹æ›´å¤šæ“ä½œ")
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
        name = assistant_display_name(self.settings)
        self.setWindowTitle(f"{name}æ¡Œå¯µ")
        self.setToolTip(f"{name} Â· æ‹–å‹•ç§»å‹•ï¼Œæ»¾è¼ªèª¿æ•´å¤§å°ï¼Œé›™æ“Šé–‹å•ŸèŠå¤©ï¼Œå³éµæŸ¥çœ‹æ›´å¤šæ“ä½œ")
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
                greet_progress ß]¹âÚ$z{-®éÜj×™]\›ˆ\œÙYYˆ\œÙYš\Õ˜[Y

H[ÙHU[YJ
B‚ˆYˆØY
Ù[ŠHOˆ›Û™N‚ˆ›İšY\—ÚYHİŠÙ[‹œÙ][™ÜË™Ù]
˜\Kœ›İšY\ˆ‹™Y\ÙYZÈŠJBˆ›İšY\—Ú[™^HÙ[‹œ›İšY\‹™š[™]J›İšY\—ÚY
BˆÙ[‹œ›İšY\‹˜›ØÚÔÚYÛ˜[ÊYJBˆÙ[‹œ›İšY\‹œÙ]İ\œ™[[™^
X^
›İšY\—Ú[™^
JBˆÙ[‹œ›İšY\‹˜›ØÚÔÚYÛ˜[Ê˜[ÙJBˆÙ[‹—ÛØYÜ›İšY\—Ü›Ùš[J›İšY\—ÚY
BˆÙ[‹[\\˜]\™KœÙ]˜[YJ›Ø]
Ù[‹œÙ][™ÜË™Ù]
˜\K[\\˜]\™HŠJJBˆÙ[‹›X^İÚÙ[œËœÙ]˜[YJ[
Ù[‹œÙ][™ÜË™Ù]
˜\K›X^İÚÙ[œÈŠJJBˆÙ[‹[Y[İ]œÙ]˜[YJ[
Ù[‹œÙ][™ÜË™Ù]
˜\K[Y[İ]ŠJJBˆÙ[‹˜ZWÛ˜[YKœÙ]^
Ù[‹œÙ][™ÜË™Ù]
œ\œÛÛ˜K›˜[YHŠJBˆÙ[‹\Ù\—Û˜[YKœÙ]^
Ù[‹œÙ][™ÜË™Ù]
œ\œÛÛ˜K\Ù\—Û˜[YHŠJBˆÙ[‹›[™İXYÙKœÙ]^
Ù[‹œÙ][™ÜË™Ù]
œ\œÛÛ˜K›[™İXYÙHŠJBˆÙ[‹œŞ\İ[WÜ›Û\œÙ]Z[•^
Ù[‹œÙ][™ÜË™Ù]
œ\œÛÛ˜KœŞ\İ[WÜ›Û\ŠJBˆÙ[‹œ›ØXİ]™WÜ›Û\œÙ]Z[•^
Ù[‹œÙ][™ÜË™Ù]
œ\œÛÛ˜Kœ›ØXİ]™WÜ›Û\ŠJBˆÙ[‹œ›ØXİ]™WÙ[˜X›YœÙ]ÚXÚÙY
›ÛÛ
Ù[‹œÙ][™ÜË™Ù]
œ›ØXİ]™K™[˜X›YŠJJBˆÙ[‹šYWÙ[˜X›YœÙ]ÚXÚÙY
›ÛÛ
Ù[‹œÙ][™ÜË™Ù]
œ›ØXİ]™KšYWÙ[˜X›YŠJJBˆÙ[‹šYWÛZ[]\ËœÙ]˜[YJ[
Ù[‹œÙ][™ÜË™Ù]
œ›ØXİ]™KšYWÛZ[]\ÈŠJJBˆÙ[‹œİ\\Ù[˜X›YœÙ]ÚXÚÙY
›ÛÛ
Ù[‹œÙ][™ÜË™Ù]
œ›ØXİ]™Kœİ\\Ù[˜X›YŠJJBˆÙ[‹œİ\\ØÛÛÛİÛ‹œÙ]˜[YJ[
Ù[‹œÙ][™ÜË™Ù]
œ›ØXİ]™Kœİ\\ØÛÛÛİÛ—ÛZ[]\È‹
JJBˆÙ[‹œ˜[™ÛWÙ[˜X›YœÙ]ÚXÚÙY
›ÛÛ
Ù[‹œÙ][™ÜË™Ù]
œ›ØXİ]™Kœ˜[™ÛWÙ[˜X›YŠJJBˆÙ[‹œ˜[™ÛWÜİ\œÙ][YJÙ[‹—İ[YJÙ[‹œÙ][™ÜË™Ù]
œ›ØXİ]™Kœ˜[™ÛWÜİ\ŠJJBˆÙ[‹œ˜[™ÛWÙ[™œÙ][YJÙ[‹—İ[YJÙ[‹œÙ][™ÜË™Ù]
œ›ØXİ]™Kœ˜[™ÛWÙ[™ŠJJBˆÙ[‹œ˜[™ÛWÛZ[‹œÙ]˜[YJ[
Ù[‹œÙ][™ÜË™Ù]
œ›ØXİ]™Kœ˜[™ÛWÛZ[—ÛZ[]\ÈŠJJBˆÙ[‹œ˜[™ÛWÛX^œÙ]˜[YJ[
Ù[‹œÙ][™ÜË™Ù]
œ›ØXİ]™Kœ˜[™ÛWÛX^ÛZ[]\ÈŠJJBˆÙ[‹™Z[WÛ[Z]œÙ]˜[YJ[
Ù[‹œÙ][™ÜË™Ù]
œ›ØXİ]™K™Z[WÛ[Z]ŠJJBˆÙ[‹œ]ZY]Ù[˜X›YœÙ]ÚXÚÙY
›ÛÛ
Ù[‹œÙ][™ÜË™Ù]
œ]ZY]™[˜X›YŠJJBˆÙ[‹œ]ZY]Üİ\œÙ][YJÙ[‹—İ[YJÙ[‹œÙ][™ÜË™Ù]
œ]ZY]œİ\ŠJJBˆÙ[‹œ]ZY]Ù[™œÙ][YJÙ[‹—İ[YJÙ[‹œÙ][™ÜË™Ù]
œ]ZY]™[™ŠJJBˆÙ[‹˜Xİ]š]WÙ[˜X›YœÙ]ÚXÚÙY
›ÛÛ
Ù[‹œÙ][™ÜË™Ù]
˜Xİ]š]K™[˜X›YŠJJBˆÙ[‹˜Xİ]š]WØÚ]œÙ]ÚXÚÙY
›ÛÛ
Ù[‹œÙ][™ÜË™Ù]
˜Xİ]š]Kš[˜ÛYWÚ[—ØÚ]ŠJJBˆÙ[‹˜Xİ]š]Wİ]\ËœÙ]ÚXÚÙY
›ÛÛ
Ù[‹œÙ][™ÜË™Ù]
˜Xİ]š]KœÚ\™WİÚ[™İ×İ]\ÈŠJJBˆÙ[‹˜Xİ]š]WÜØ[\KœÙ]˜[YJ[
Ù[‹œÙ][™ÜË™Ù]
˜Xİ]š]KœØ[\WÜÙXÛÛ™ÈŠJJBˆÙ[‹˜Xİ]š]WÙØ[YWÙ]Xİ[Û‹œÙ]ÚXÚÙY
ˆ›ÛÛ
Ù[‹œÙ][™ÜË™Ù]
˜Xİ]š]K™Ø[YWÙ]Xİ[Û—Ù[˜X›Y‹YJJBˆ
BˆÙ[‹˜Xİ]š]WÙØ[YWØÚ]œÙ]ÚXÚÙY
ˆ›ÛÛ
Ù[‹œÙ][™ÜË™Ù]
˜Xİ]š]K™Ø[YWØÚ]Ù[˜X›Y‹YJJBˆ
BˆÙ[‹˜Xİ]š]WÙØ[YWØÛÛÛİÛ‹œÙ]˜[YJˆ[
Ù[‹œÙ][™ÜË™Ù]
˜Xİ]š]K™Ø[YWØÚ]ØÛÛÛİÛ—ÛZ[]\È‹N
JBˆ
BˆÙ[‹˜Xİ]š]WÛØœÙ\˜][Û‹œÙ]ÚXÚÙY
›ÛÛ
Ù[‹œÙ][™ÜË™Ù]
˜Xİ]š]K›ØœÙ\˜][Û—Ù[˜X›Y‹˜[ÙJJJBˆÙ[‹˜Xİ]š]WØ[İÙYØ\ËœÙ]^
İŠÙ[‹œÙ][™ÜË™Ù]
˜Xİ]š]K˜[İÙYØ\È‹ˆŠJJBˆÙ[‹˜Xİ]š]WÛØœÙ\˜][Û—Ú[\˜[œÙ]˜[YJˆ[
Ù[‹œÙ][™ÜË™Ù]
˜Xİ]š]K›ØœÙ\˜][Û—Ú[\˜[ÜÙXÛÛ™È‹Ì
JBˆ
BˆÙ[‹˜Xİ]š]WÜ™][[Û‹œÙ]˜[YJ[
Ù[‹œÙ][™ÜË™Ù]
˜Xİ]š]Kœ™][[Û—ÛZ[]\ÈŠJJBˆÙ[‹˜Xİ]š]WÙ^ÛYYİ\›\ËœÙ]Z[•^
Ù[‹œÙ][™ÜË™Ù]
˜Xİ]š]K™^ÛYYİ\›\ÈŠJBˆÙ[‹˜Xİ]š]WÙ^ÛYYØ\ËœÙ]^
Ù[‹œÙ][™ÜË™Ù]
˜Xİ]š]K™^ÛYYØ\ÈŠJBˆÙ[‹×Ù[˜X›YœÙ]ÚXÚÙY
›ÛÛ
Ù[‹œÙ][™ÜË™Ù]
Ë™[˜X›YŠJJBˆÙ[‹×Ü›ØXİ]™KœÙ]ÚXÚÙY
›ÛÛ
Ù[‹œÙ][™ÜË™Ù]
Ëœ›ØXİ]™WÛÛ›HŠJJBˆ˜XÚÙ[™Ú[™^HÙ[‹×Ø˜XÚÙ[™™š[™]JÙ[‹œÙ][™ÜË™Ù]
Ë˜˜XÚÙ[™ŠJBˆÙ[‹×Ø˜XÚÙ[™œÙ]İ\œ™[[™^
X^
˜XÚÙ[™Ú[™^
JBˆÙ[‹×Ü˜]KœÙ]˜[YJ[
Ù[‹œÙ][™ÜË™Ù]
Ëœ˜]HŠJJBˆÙ[‹×İ›Û[YKœÙ]˜[YJ›Ø]
Ù[‹œÙ][™ÜË™Ù]
Ë›Û[YHŠJJBˆÙ[‹×İ›ÚXÙKœÙ]^
Ù[‹œÙ][™ÜË™Ù]
Ë›ÚXÙHŠJBˆÙ[‹×İ›ŞÜWØ]]×Üİ\œÙ]ÚXÚÙY
›ÛÛ
Ù[‹œÙ][™ÜË™Ù]
Ë›ŞÜWØ]]×Üİ\ŠJJBˆÙ[‹×İ›ŞÜWÜ]Û‹œÙ]^
Ù[‹œÙ][™ÜË™Ù]
Ë›ŞÜWÜ]ÛˆŠJBˆÙ[‹×İ›ŞÜWİ\›œÙ]^
Ù[‹œÙ][™ÜË™Ù]
Ë›ŞÜWİ\›ŠJBˆÙ[‹×İ›ŞÜWØÛÛ›ÛœÙ]Z[•^
Ù[‹œÙ][™ÜË™Ù]
Ë›ŞÜWØÛÛ›ÛŠJBˆÙ[‹œ]Ù[˜X›YœÙ]ÚXÚÙY
›ÛÛ
Ù[‹œÙ][™ÜË™Ù]
™\ÚİÜÜ]™[˜X›Y‹YJJJBˆÙ[‹œ]İØ[™\‹œÙ]ÚXÚÙY
›ÛÛ
Ù[‹œÙ][™ÜË™Ù]
™\ÚİÜÜ]Ø[™\—Ù[˜X›Y‹YJJJBˆÙ[‹œ]ØZWÙ[[İ[Û‹œÙ]ÚXÚÙY
›ÛÛ
Ù[‹œÙ][™ÜË™Ù]
™\ÚİÜÜ]˜ZWÙ[[İ[Û—ØÛÛ›Û‹YJJJBˆÙ[‹œ]ÜÚ^™KœÙ]˜[YJ[
Ù[‹œÙ][™ÜË™Ù]
™\ÚİÜÜ]œÚ^™H‹Ì
JJBˆÙ[‹œ]Ø[š[X][Û—ÜÜYYœÙ]˜[YJˆ[
Ù[‹œÙ][™ÜË™Ù]
™\ÚİÜÜ]˜[š[X][Û—ÜÜYYÜ\˜Ù[‹L
JBˆ
BˆÙ[‹œ]Û[İ[Û—Ú[[œÚ]KœÙ]˜[YJˆ[
Ù[‹œÙ][™ÜË™Ù]
™\ÚİÜÜ]›[İ[Û—Ú[[œÚ]WÜ\˜Ù[‹L
JBˆ
BˆÙ[‹œ]İØ[×ÜÜYYœÙ]˜[YJ[
Ù[‹œÙ][™ÜË™Ù]
™\ÚİÜÜ]Ø[×ÜÜYYÜ^[È‹JJJBˆÙ[‹œ]İØ[™\—Ü]\ÙKœÙ]˜[YJ[
Ù[‹œÙ][™ÜË™Ù]
™\ÚİÜÜ]Ø[™\—Ü]\ÙWÜÙXÛÛ™È‹
JJBˆÙ[‹œ]ÚYWØXİ[Û—Ú[\˜[œÙ]˜[YJˆ[
Ù[‹œÙ][™ÜË™Ù]
™\ÚİÜÜ]šYWØXİ[Û—Ú[\˜[ÜÙXÛÛ™È‹ÌÊJBˆ
Bˆ›ÜˆXİ[Û‹ÛÛ›Û[ˆÙ[‹œ]ÚÛYWØ[š[X][Û—İÙZYÚËš][\Ê
N‚ˆÛÛ›ÛœÙ]˜[YJˆ[
Ù[‹œÙ][™ÜË™Ù]
ˆ™\ÚİÜÜ]šÛYWØ[š[X][Û—İÙZYÚËØXİ[ÛŸH‹
JBˆ
BˆÙ[‹œ]ÜÛY\Ş‹œÙ]ÚXÚÙY
›ÛÛ
Ù[‹œÙ][™ÜË™Ù]
™\ÚİÜÜ]œÛY\Ş—Ù[˜X›Y‹YJJJBˆÙ[‹œ]Ú™X[İ\×ÛZ[]\ËœÙ]˜[YJ[
Ù[‹œÙ][™ÜË™Ù]
™\ÚİÜÜ]š™X[İ\×ÛZ[]\È‹JJJBˆÙ[‹[YKœÙ]İ\œ™[[™^
X^
Ù[‹[YK™š[™]JÙ[‹œÙ][™ÜË™Ù]
™Ù[™\˜[[YHŠJJJBˆÙ[‹™›ÛÜÚ^™KœÙ]˜[YJ[
Ù[‹œÙ][™ÜË™Ù]
™Ù[™\˜[™›ÛÜÚ^™HŠJJBˆÙ[‹˜Ú]Ø˜XÚÙÜ›İ[™Ù[˜X›YœÙ]ÚXÚÙY
›ÛÛ
Ù[‹œÙ][™ÜË™Ù]
˜Ú]˜˜XÚÙÜ›İ[™Ù[˜X›Y‹YJJJBˆÙ[‹—Ü™Yœ™\ÚØÚ]Ø˜XÚÙÜ›İ[™Ê
BˆÙ[XİYØ˜XÚÙÜ›İ[™HÙ[‹œÙ][™ÜË™Ù]
˜Ú]˜˜XÚÙÜ›İ[™Ú[XYÙH‹^KZÛYKœİ™ÈŠBˆÙ[‹˜Ú]Ø˜XÚÙÜ›İ[™œÙ]İ\œ™[[™^
X^
Ù[‹˜Ú]Ø˜XÚÙÜ›İ[™™š[™]JÙ[XİYØ˜XÚÙÜ›İ[™
JJBˆÙ[‹˜Ú]Ø˜XÚÙÜ›İ[™ÛÜXÚ]KœÙ]˜[YJ[
Ù[‹œÙ][™ÜË™Ù]
˜Ú]˜˜XÚÙÜ›İ[™ÛÜXÚ]H‹
JJBˆÙ[‹˜ÛÜÙWİ×İ˜^KœÙ]ÚXÚÙY
›ÛÛ
Ù[‹œÙ][™ÜË™Ù]
™Ù[™\˜[˜ÛÜÙWİ×İ˜^HŠJJBˆÙ[‹˜]]Üİ\œÙ]ÚXÚÙY
›ÛÛ
Ù[‹œÙ][™ÜË™Ù]
™Ù[™\˜[˜]]Üİ\ŠJJB‚ˆYˆØ]™JÙ[ŠHOˆ›Û™N‚ˆYˆ›İÙ[‹˜˜\ÙWİ\›^

Kœİš\

Kœİ\İÚ]

šÎ‹ËÈ‹š‹ËÈŠJN‚ˆSY\ÜØYÙP›ŞØ\›š[™ÊÙ[‹º*+yk¦ºc+ú*©‹TH˜\ÙHT“9oázh"9.éHÎ‹ËÈ9¢%ˆ‹ËÈ:e¢úh+xà ˆŠBˆ™]\›‚ˆ[Ù[ÚYHÙ[‹œÙ[XİYÛ[Ù[ÚY

BˆYˆ›İ[Ù[ÚY‚ˆSY\ÜØYÙP›ŞØ\›š[™ÊÙ[‹º*+yk¦ºc+ú*©‹¹ª(yg¢ùd#yéì9.#z ïy..¹ên¸à ˆŠBˆ™]\›‚ˆYˆÙ[‹œ˜[™ÛWÛZ[‹˜[YJ
HˆÙ[‹œ˜[™ÛWÛX^˜[YJ
N‚ˆSY\ÜØYÙP›ŞØ\›š[™ÊÙ[‹º*+yk¦ºc+ú*©‹ºfª9ªgú*"¹ kù§ 9çëze¤úf¥9.#z ïyi)ù¥¯9§ :emúe¤úf¥8à ˆŠBˆ™]\›‚ˆN‚ˆ›İšY\—ÚYHÙ[‹˜İ\œ™[Ü›İšY\—ÚY

BˆYˆÙ[‹˜\WÚÙ^K^

Kœİš\

N‚ˆÙ]Ø\WÚÙ^JÙ[‹˜\WÚÙ^K^

K›İšY\—ÚY
BˆÙ[‹˜\WÚÙ^K˜ÛX\Š
Bˆ˜[Y\ÈHÂˆ˜\Kœ›İšY\ˆˆ›İšY\—ÚYˆ˜\K˜˜\ÙWİ\›ˆÙ[‹˜˜\ÙWİ\›^

Kœİš\

Kˆ˜\K›[Ù[ˆ[Ù[ÚYˆˆ˜\Kœ›Ùš[\ËÜ›İšY\—ÚYK˜˜\ÙWİ\›ˆÙ[‹˜˜\ÙWİ\›^

Kœİš\

Kˆˆ˜\Kœ›Ùš[\ËÜ›İšY\—ÚYK›[Ù[ˆ[Ù[ÚYˆ˜\K[\\˜]\™HˆÙ[‹[\\˜]\™K˜[YJ
Kˆ˜\K›X^İÚÙ[œÈˆÙ[‹›X^İÚÙ[œË˜[YJ
Kˆ˜\K[Y[İ]ˆÙ[‹[Y[İ]˜[YJ
Kˆœ\œÛÛ˜K›˜[YHˆÙ[‹˜ZWÛ˜[YK^

Kœİš\

HÜˆRH9/&y/-‹ˆœ\œÛÛ˜K\Ù\—Û˜[YHˆÙ[‹\Ù\—Û˜[YK^

Kœİš\

Kˆœ\œÛÛ˜K›[™İXYÙHˆÙ[‹›[™İXYÙK^

Kœİš\

HÜˆ¹î`zjå9.+y¥¡È‹ˆœ\œÛÛ˜KœŞ\İ[WÜ›Û\ˆÙ[‹œŞ\İ[WÜ›Û\ÔZ[•^

Kœİš\

Kˆœ\œÛÛ˜Kœ›ØXİ]™WÜ›Û\ˆÙ[‹œ›ØXİ]™WÜ›Û\ÔZ[•^

Kœİš\

Kˆœ›ØXİ]™K™[˜X›YˆÙ[‹œ›ØXİ]™WÙ[˜X›Yš\ĞÚXÚÙY

Kˆœ›ØXİ]™KšYWÙ[˜X›YˆÙ[‹šYWÙ[˜X›Yš\ĞÚXÚÙY

Kˆœ›ØXİ]™KšYWÛZ[]\ÈˆÙ[‹šYWÛZ[]\Ë˜[YJ
Kˆœ›ØXİ]™Kœİ\\Ù[˜X›YˆÙ[‹œİ\\Ù[˜X›Yš\ĞÚXÚÙY

Kˆœ›ØXİ]™Kœİ\\ØÛÛÛİÛ—ÛZ[]\ÈˆÙ[‹œİ\\ØÛÛÛİÛ‹˜[YJ
Kˆœ›ØXİ]™Kœ˜[™ÛWÙ[˜X›YˆÙ[‹œ˜[™ÛWÙ[˜X›Yš\ĞÚXÚÙY

Kˆœ›ØXİ]™Kœ˜[™ÛWÜİ\ˆÙ[‹œ˜[™ÛWÜİ\[YJ
KÔİš[™Ê’›[HŠKˆœ›ØXİ]™Kœ˜[™ÛWÙ[™ˆÙ[‹œ˜[™ÛWÙ[™[YJ
KÔİš[™Ê’›[HŠKˆœ›ØXİ]™Kœ˜[™ÛWÛZ[—ÛZ[]\ÈˆÙ[‹œ˜[™ÛWÛZ[‹˜[YJ
Kˆœ›ØXİ]™Kœ˜[™ÛWÛX^ÛZ[]\ÈˆÙ[‹œ˜[™ÛWÛX^˜[YJ
Kˆœ›ØXİ]™K™Z[WÛ[Z]ˆÙ[‹™Z[WÛ[Z]˜[YJ
Kˆœ]ZY]™[˜X›YˆÙ[‹œ]ZY]Ù[˜X›Yš\ĞÚXÚÙY

Kˆœ]ZY]œİ\ˆÙ[‹œ]ZY]Üİ\[YJ
KÔİš[™Ê’›[HŠKˆœ]ZY]™[™ˆÙ[‹œ]ZY]Ù[™[YJ
KÔİš[™Ê’›[HŠKˆ˜Xİ]š]K™[˜X›YˆÙ[‹˜Xİ]š]WÙ[˜X›Yš\ĞÚXÚÙY

Kˆ˜Xİ]š]Kš[˜ÛYWÚ[—ØÚ]ˆÙ[‹˜Xİ]š]WØÚ]š\ĞÚXÚÙY

Kˆ˜Xİ]š]KœÚ\™WİÚ[™İ×İ]\ÈˆÙ[‹˜Xİ]š]Wİ]\Ëš\ĞÚXÚÙY

Kˆ˜Xİ]š]KœØ[\WÜÙXÛÛ™ÈˆÙ[‹˜Xİ]š]WÜØ[\K˜[YJ
Kˆ˜Xİ]š]K™Ø[YWÙ]Xİ[Û—Ù[˜X›YˆÙ[‹˜Xİ]š]WÙØ[YWÙ]Xİ[Û‹š\ĞÚXÚÙY

Kˆ˜Xİ]š]K™Ø[YWØÚ]Ù[˜X›YˆÙ[‹˜Xİ]š]WÙØ[YWØÚ]š\ĞÚXÚÙY

Kˆ˜Xİ]š]K™Ø[YWØÚ]ØÛÛÛİÛ—ÛZ[]\ÈˆÙ[‹˜Xİ]š]WÙØ[YWØÛÛÛİÛ‹˜[YJ
Kˆ˜Xİ]š]K›ØœÙ\˜][Û—Ù[˜X›YˆÙ[‹˜Xİ]š]WÛØœÙ\˜][Û‹š\ĞÚXÚÙY

Kˆ˜Xİ]š]K˜[İÙYØ\ÈˆÙ[‹˜Xİ]š]WØ[İÙYØ\Ë^

Kœİš\

Kˆ˜Xİ]š]K›ØœÙ\˜][Û—Ú[\˜[ÜÙXÛÛ™ÈˆÙ[‹˜Xİ]š]WÛØœÙ\˜][Û—Ú[\˜[˜[YJ
Kˆ˜Xİ]š]Kœ™][[Û—ÛZ[]\ÈˆÙ[‹˜Xİ]š]WÜ™][[Û‹˜[YJ
Kˆ˜Xİ]š]K™^ÛYYİ\›\ÈˆÙ[‹˜Xİ]š]WÙ^ÛYYİ\›\ËÔZ[•^

Kœİš\

Kˆ˜Xİ]š]K™^ÛYYØ\ÈˆÙ[‹˜Xİ]š]WÙ^ÛYYØ\Ë^

Kœİš\

KˆË™[˜X›YˆÙ[‹×Ù[˜X›Yš\ĞÚXÚÙY

KˆËœ›ØXİ]™WÛÛ›HˆÙ[‹×Ü›ØXİ]™Kš\ĞÚXÚÙY

KˆË˜˜XÚÙ[™ˆÙ[‹×Ø˜XÚÙ[™˜İ\œ™[]J
KˆËœ˜]HˆÙ[‹×Ü˜]K˜[YJ
KˆË›Û[YHˆÙ[‹×İ›Û[YK˜[YJ
KˆË›ÚXÙHˆÙ[‹×İ›ÚXÙK^

Kœİš\

KˆË›ŞÜWØ]]×Üİ\ˆÙ[‹×İ›ŞÜWØ]]×Üİ\š\ĞÚXÚÙY

KˆË›ŞÜWÜ]ÛˆˆÙ[‹×İ›ŞÜWÜ]Û‹^

Kœİš\

KˆË›ŞÜWİ\›ˆÙ[‹×İ›ŞÜWİ\›^

Kœİš\

KˆË›ŞÜWØÛÛ›ÛˆÙ[‹×İ›ŞÜWØÛÛ›ÛÔZ[•^

Kœİš\

Kˆ™\ÚİÜÜ]™[˜X›YˆÙ[‹œ]Ù[˜X›Yš\ĞÚXÚÙY

Kˆ™\ÚİÜÜ]Ø[™\—Ù[˜X›YˆÙ[‹œ]İØ[™\‹š\ĞÚXÚÙY

Kˆ™\ÚİÜÜ]˜ZWÙ[[İ[Û—ØÛÛ›ÛˆÙ[‹œ]ØZWÙ[[İ[Û‹š\ĞÚXÚÙY

Kˆ™\ÚİÜÜ]œÚ^™HˆÙ[‹œ]ÜÚ^™K˜[YJ
Kˆ™\ÚİÜÜ]˜[š[X][Û—ÜÜYYÜ\˜Ù[ˆÙ[‹œ]Ø[š[X][Û—ÜÜYY˜[YJ
Kˆ™\ÚİÜÜ]›[İ[Û—Ú[[œÚ]WÜ\˜Ù[ˆÙ[‹œ]Û[İ[Û—Ú[[œÚ]K˜[YJ
Kˆ™\ÚİÜÜ]Ø[×ÜÜYYÜ^[ÈˆÙ[‹œ]İØ[×ÜÜYY˜[YJ
Kˆ™\ÚİÜÜ]Ø[™\—Ü]\ÙWÜÙXÛÛ™ÈˆÙ[‹œ]İØ[™\—Ü]\ÙK˜[YJ
Kˆ™\ÚİÜÜ]šYWØXİ[Û—Ú[\˜[ÜÙXÛÛ™ÈˆÙ[‹œ]ÚYWØXİ[Û—Ú[\˜[˜[YJ
Kˆ™\ÚİÜÜ]œÛY\Ş—Ù[˜X›YˆÙ[‹œ]ÜÛY\Ş‹š\ĞÚXÚÙY

Kˆ™\ÚİÜÜ]š™X[İ\×ÛZ[]\ÈˆÙ[‹œ]Ú™X[İ\×ÛZ[]\Ë˜[YJ
Kˆ™Ù[™\˜[[YHˆÙ[‹[YK˜İ\œ™[]J
Kˆ™Ù[™\˜[™›ÛÜÚ^™HˆÙ[‹™›ÛÜÚ^™K˜[YJ
Kˆ˜Ú]˜˜XÚÙÜ›İ[™Ù[˜X›YˆÙ[‹˜Ú]Ø˜XÚÙÜ›İ[™Ù[˜X›Yš\ĞÚXÚÙY

Kˆ˜Ú]˜˜XÚÙÜ›İ[™Ú[XYÙHˆÙ[‹˜Ú]Ø˜XÚÙÜ›İ[™˜İ\œ™[]J
HÜˆ^KZÛYKœİ™È‹ˆ˜Ú]˜˜XÚÙÜ›İ[™ÛÜXÚ]HˆÙ[‹˜Ú]Ø˜XÚÙÜ›İ[™ÛÜXÚ]K˜[YJ
Kˆ™Ù[™\˜[˜ÛÜÙWİ×İ˜^HˆÙ[‹˜ÛÜÙWİ×İ˜^Kš\ĞÚXÚÙY

Kˆ™Ù[™\˜[˜]]Üİ\ˆÙ[‹˜]]Üİ\š\ĞÚXÚÙY

KˆBˆ›ÜˆXİ[Û‹ÛÛ›Û[ˆÙ[‹œ]ÚÛYWØ[š[X][Û—İÙZYÚËš][\Ê
N‚ˆ˜[Y\ÖÙˆ™\ÚİÜÜ]šÛYWØ[š[X][Û—İÙZYÚËØXİ[ÛŸH—HHÛÛ›Û˜[YJ
Bˆ›ÜˆÙ^K˜[YH[ˆ˜[Y\Ëš][\Ê
N‚ˆÙ[‹œÙ][™ÜËœÙ]
Ù^K˜[YKØ]™OQ˜[ÙJBˆÙ[‹œÙ][™ÜËœØ]™J
BˆÙ]Ø]]Üİ\
Ù[‹˜]]Üİ\š\ĞÚXÚÙY

JBˆÙ[‹šÙ^WÜİ]\ËœÙ]^
X\ÚÙYÚÙ^J›İšY\—ÚY
JBˆÙ[‹œØ]™Y™[Z]

BˆSY\ÜØYÙP›Şš[™›Ü›X][ÛŠÙ[‹º*+yk¦ˆ‹º*+yk¦¹mì¹k¢yaj9a,¹kf8à ˆŠBˆ^Ù\
Ü™Y[X[\œ›Ü‹ÔÑ\œ›ÜŠH\È^Î‚ˆSY\ÜØYÙP›Ş˜Üš]XØ[
Ù[‹¹á(y¬åya,¹kf‹İŠ^ÊJB‚ˆYˆÙ]Û[Ù[ÜÙ[Xİ[ÛŠÙ[‹[Ù[ÚYˆİŠHOˆ›Û™N‚ˆˆˆ”ÚİÈHØ]™Y[Ù[Ú]İ]\ØØ\™[™ÈÛÛ\]X›Hİ\İÛH[Ù[QËˆˆˆ‚ˆ[Ù[ÚYH[Ù[ÚYœİš\

Bˆ[™^HÙ[‹›[Ù[™š[™]J[Ù[ÚY
BˆYˆ[™^H‚ˆÙ[‹›[Ù[œÙ]İ\œ™[[™^
[™^
Bˆ[ÙN‚ˆÙ[‹›[Ù[œÙ]İ\œ™[[™^
LJBˆÙ[‹›[Ù[œÙ]Y]^
[Ù[ÚY
B‚ˆYˆÙ]Ü›İšY\—ÜÙ[Xİ[ÛŠÙ[‹›İšY\—ÚYˆİŠHOˆ›Û™N‚ˆ[™^HÙ[‹œ›İšY\‹™š[™]J›İšY\—ÚY
BˆYˆ[™^‚ˆ™]\›‚ˆÙ[‹œ›İšY\‹˜›ØÚÔÚYÛ˜[ÊYJBˆÙ[‹œ›İšY\‹œÙ]İ\œ™[[™^
[™^
BˆÙ[‹œ›İšY\‹˜›ØÚÔÚYÛ˜[Ê˜[ÙJBˆÙ[‹—ÛØYÜ›İšY\—Ü›Ùš[J›İšY\—ÚY
B‚ˆYˆÙ[XİYÛ[Ù[ÚY
Ù[ŠHOˆİ‚ˆˆˆ”™]\›ˆHTHY[YšY\ˆ˜]\ˆ[ˆHœšY[™H›ÜYİÛˆX™[ˆˆˆ‚ˆYˆÙ[‹›[Ù[˜İ\œ™[[™^

HH‚ˆ™]\›ˆİŠÙ[‹›[Ù[˜İ\œ™[]J
HÜˆˆŠKœİš\

Bˆ™]\›ˆÙ[‹›[Ù[˜İ\œ™[^

Kœİš\

B‚ˆYˆYÛØœÙ\˜][Û—İ\™Ù]
Ù[‹\XØ][ÛˆİŠHOˆ›Û™N‚ˆ\™Ù]H\XØ][Û‹œİš\

BˆYˆ›İ\™Ù]‚ˆ™]\›‚ˆ^\İ[™ÈHÜ\œİš\

H›Üˆ\[ˆÙ[‹˜Xİ]š]WØ[İÙYØ\Ë^

Kœ™\XÙJ»ï#‹‹ŠKœÜ]
‹ŠHYˆ\œİš\

WBˆYˆ\™Ù]˜Ø\ÙY›Û

H›İ[ˆÜ\˜Ø\ÙY›Û

H›Üˆ\[ˆ^\İ[™ßN‚ˆ^\İ[™Ë˜\[™
\™Ù]
BˆÙ[‹˜Xİ]š]WØ[İÙYØ\ËœÙ]^
‹‹š›Ú[Š^\İ[™ÊJBˆÙ[‹˜Xİ]š]WÙ[˜X›YœÙ]ÚXÚÙY
YJBˆÙ[‹˜Xİ]š]WÛØœÙ\˜][Û‹œÙ]ÚXÚÙY
YJBˆÙ[‹˜Xİ]š]WÜİ]\ËœÙ]^
ˆ¹mìº`"y¢êHİ\™Ù]{ï&ú+íù£"x '9`ª9kf9aj:`ê:+¯¹ïk¸ 'yo 9iâú)à¹kçøà ˆŠB‚ˆYˆÙ]ØXİ]š]WÜİ]\ÊÙ[‹Y\ÜØYÙNˆİŠHOˆ›Û™N‚ˆÙ[‹˜Xİ]š]WÜİ]\ËœÙ]^
Y\ÜØYÙJB