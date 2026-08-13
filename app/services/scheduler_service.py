from __future__ import annotations

import random
from datetime import datetime, timedelta
from typing import Any

from PySide6.QtCore import QObject, QThreadPool, QTimer, Signal

from app.config.settings import Settings
from app.database.database import Database
from app.services.chat_service import ChatReply, ChatService
from app.services.idle_service import idle_seconds
from app.services.workers import FunctionWorker


STARTUP_REASON = "程式剛啟動"


def time_in_range(now_hm: str, start_hm: str, end_hm: str) -> bool:
    """Works for ordinary and overnight ranges."""
    if start_hm == end_hm:
        return True
    if start_hm < end_hm:
        return start_hm <= now_hm < end_hm
    return now_hm >= start_hm or now_hm < end_hm


def schedule_due(row: Any, now: datetime) -> tuple[bool, str]:
    kind, value = row["kind"], row["time_value"]
    if kind == "daily":
        fire_key = f"{now:%Y-%m-%d} {value}"
        due = now.strftime("%H:%M") == value and row["last_fired_key"] != fire_key
        return due, fire_key
    if kind == "once":
        try:
            target = datetime.fromisoformat(value)
            if target.tzinfo is None:
                target = target.replace(tzinfo=now.tzinfo)
            fire_key = target.isoformat(timespec="minutes")
            return now >= target and row["last_fired_key"] != fire_key, fire_key
        except ValueError:
            return False, ""
    if kind == "interval":
        try:
            minutes = max(1, int(value))
        except ValueError:
            return False, ""
        bucket = int(now.timestamp() // (minutes * 60))
        fire_key = f"interval:{minutes}:{bucket}"
        return row["last_fired_key"] != fire_key, fire_key
    return False, ""


def proactive_block_reason(
    *,
    enabled: bool,
    paused: bool,
    quiet: bool,
    busy: bool,
    daily_count: int,
    daily_limit: int,
    random_trigger: bool = False,
    random_enabled: bool = True,
) -> str | None:
    """Return the exact reason a proactive message cannot run."""
    if not enabled:
        return "主動訊息功能未啟用。"
    if paused:
        return "主動訊息目前已暫停。"
    if quiet:
        return "目前為勿擾模式或固定勿擾時段。"
    if busy:
        return "AI 伙伴正在處理另一則訊息。"
    if daily_count >= daily_limit:
        return "今日主動訊息已達上限。"
    if random_trigger and not random_enabled:
        return "隨機主動訊息未啟用。"
    return None


class SchedulerService(QObject):
    proactive_ready = Signal(str, str, str, str)
    error = Signal(str)
    status = Signal(str)

    def __init__(self, database: Database, settings: Settings, chat: ChatService) -> None:
        super().__init__()
        self.database = database
        self.settings = settings
        self.chat = chat
        self.pool = QThreadPool.globalInstance()
        self.timer = QTimer(self)
        self.timer.setInterval(15_000)
        self.timer.timeout.connect(self.check)
        self._busy = False
        self._workers: set[FunctionWorker] = set()
        self._idle_fired = False
        self._next_random: datetime | None = None

    def start(self) -> None:
        self.timer.start()
        if self.settings.get("proactive.startup_enabled", True):
            cooldown = max(30, int(self.settings.get("proactive.startup_cooldown_minutes", 240)))
            since = datetime.now().astimezone() - timedelta(minutes=cooldown)
            if self.database.proactive_count_since(STARTUP_REASON, since) == 0:
                QTimer.singleShot(2500, lambda: self.trigger(STARTUP_REASON))

    def stop(self) -> None:
        self.timer.stop()

    def quiet_now(self, now: datetime | None = None) -> bool:
        if self.settings.get("quiet.manual", False):
            return True
        if not self.settings.get("quiet.enabled", True):
            return False
        now = now or datetime.now().astimezone()
        return time_in_range(now.strftime("%H:%M"), self.settings.get("quiet.start"), self.settings.get("quiet.end"))

    def blocked_reason(self, *, random_trigger: bool = False) -> str | None:
        limit = int(self.settings.get("proactive.daily_limit", 5))
        return proactive_block_reason(
            enabled=bool(self.settings.get("proactive.enabled", True)),
            paused=bool(self.settings.get("proactive.paused", False)),
            quiet=self.quiet_now(),
            busy=self._busy,
            # Repeated launches are governed by their own cooldown and must not
            # consume the quota intended for random/idle/scheduled companionship.
            daily_count=self.database.proactive_count_today(excluded_reasons=(STARTUP_REASON,)),
            daily_limit=limit,
            random_trigger=random_trigger,
            random_enabled=bool(self.settings.get("proactive.random_enabled", False)),
        )

    def allowed(self, *, random_trigger: bool = False) -> bool:
        return self.blocked_reason(random_trigger=random_trigger) is None

    def check(self) -> None:
        now = datetime.now().astimezone()
        for row in self.database.schedules():
            if not row["enabled"]:
                continue
            due, fire_key = schedule_due(row, now)
            if due and self.allowed():
                # Claim before the API request so repeated timer ticks cannot duplicate it.
                self.database.update_schedule(row["id"], last_fired_key=fire_key)
                reason = f"排程「{row['name']}」"
                if row["prompt"]:
                    reason += f"；提醒內容：{row['prompt']}"
                self.trigger(reason)
                return

        idle = idle_seconds()
        threshold = max(1, int(self.settings.get("proactive.idle_minutes", 30))) * 60
        if idle < 30:
            self._idle_fired = False
        if self.settings.get("proactive.idle_enabled", True) and idle >= threshold and not self._idle_fired:
            if self.allowed():
                self._idle_fired = True
                self.trigger(f"使用者已閒置約 {int(idle // 60)} 分鐘")
                return

        if self.settings.get("proactive.random_enabled", False):
            start, end = self.settings.get("proactive.random_start"), self.settings.get("proactive.random_end")
            if time_in_range(now.strftime("%H:%M"), start, end):
                if self._next_random is None:
                    self._schedule_next_random(now)
                elif now >= self._next_random and self.allowed(random_trigger=True):
                    self._schedule_next_random(now)
                    self.trigger("隨機陪伴")

    def _schedule_next_random(self, now: datetime) -> None:
        minimum = max(1, int(self.settings.get("proactive.random_min_minutes", 120)))
        maximum = max(minimum, int(self.settings.get("proactive.random_max_minutes", 240)))
        self._next_random = now + timedelta(minutes=random.randint(minimum, maximum))

    def trigger(self, reason: str) -> None:
        blocked = self.blocked_reason()
        if blocked is not None:
            self.status.emit(blocked)
            return
        conversations = self.database.conversations()
        if not conversations:
            return
        conversation_id = int(conversations[0]["id"])
        self._busy = True
        worker = FunctionWorker(self.chat.proactive, conversation_id, reason)
        worker.setAutoDelete(False)
        self._workers.add(worker)

        def complete(message: object) -> None:
            reply = message if isinstance(message, ChatReply) else ChatReply(str(message), "neutral")
            text = reply.text
            message_id = self.database.add_message(conversation_id, "assistant", text, proactive=True)
            self.database.log_proactive(reason, message_id)
            self.proactive_ready.emit(text, reason, reply.emotion, reply.content_kind)

        worker.signals.result.connect(complete)
        worker.signals.error.connect(self.error.emit)
        worker.signals.finished.connect(lambda: setattr(self, "_busy", False))
        worker.signals.done.connect(self._release_worker)
        self.pool.start(worker)

    def _release_worker(self, worker: object) -> None:
        self._workers.discard(worker)
