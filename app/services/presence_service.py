from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from app.config.settings import Settings


PRESENCE_UNKNOWN = "unknown"
PRESENCE_HOME = "home"
PRESENCE_AWAY = "away"

_HOME_PATTERNS = (
    r"(?:我|咱|仓露|倉露)?(?:刚|剛|已经|已經|终于|終於)?(?:回到家|回家|到家)(?:了|啦|囉|咯|喽|嘍)?",
    r"(?:我|仓露|倉露)(?:刚|剛|已经|已經|终于|終於)?回来(?:了|啦|囉|咯|喽|嘍)",
)
_AWAY_PATTERNS = (
    r"(?:我|仓露|倉露)(?:先|要|得|准备|準備|现在|現在|马上|馬上)?(?:出门|出門|出去)(?:了|啦|一下|一趟)?",
    r"(?:我|仓露|倉露)(?:去|要去)(?:上班|上課|上课|买东西|買東西|办事|辦事|拿东西|拿東西|吃饭|吃飯|逛街)(?:了|啦)?",
    r"(?:我|仓露|倉露)(?:还|還)?在外面",
    r"(?:我|仓露|倉露)不在家",
    r"(?:今晚|今天|这晚|這晚)(?:我)?不回家",
)
_NEGATED_HOME = re.compile(
    r"(?:还没|還沒|尚未|没有|沒有|没|沒|不是|不會|不会)(?:回到家|回家|到家|回来|回來)"
)
_NEGATED_AWAY = re.compile(
    r"(?:还没|還沒|尚未|没有|沒有|没|沒|不|別|别)(?:出门|出門|出去)"
)


def detect_presence_intent(text: str) -> str | None:
    """Return only an explicit user-authored home/away transition."""
    normalized = " ".join(text.strip().split())
    if not normalized:
        return None
    if not _NEGATED_HOME.search(normalized):
        if any(re.search(pattern, normalized) for pattern in _HOME_PATTERNS):
            return PRESENCE_HOME
    if not _NEGATED_AWAY.search(normalized):
        if any(re.search(pattern, normalized) for pattern in _AWAY_PATTERNS):
            return PRESENCE_AWAY
    return None


@dataclass(frozen=True, slots=True)
class PresenceTransition:
    previous: str
    current: str

    @property
    def changed(self) -> bool:
        return self.previous != self.current


class PresenceService:
    """Persistent, explicit-only presence state; computer activity never changes it."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    @property
    def state(self) -> str:
        value = str(self.settings.get("presence.state", PRESENCE_UNKNOWN))
        return value if value in {PRESENCE_UNKNOWN, PRESENCE_HOME, PRESENCE_AWAY} else PRESENCE_UNKNOWN

    @property
    def is_away(self) -> bool:
        return self.state == PRESENCE_AWAY

    def observe_user_message(self, text: str) -> PresenceTransition | None:
        intent = detect_presence_intent(text)
        if intent is None:
            return None
        previous = self.state
        self.settings.set("presence.state", intent, save=False)
        self.settings.set("presence.updated_at", datetime.now().astimezone().isoformat(), save=False)
        self.settings.set("presence.source", "explicit_user_message", save=False)
        self.settings.save()
        return PresenceTransition(previous, intent)

    def prompt_context(self) -> str:
        common = (
            "【现实状态与证据边界】\n"
            "- 键盘、鼠标、前台应用、窗口标题或闲置结束，只能说明电脑有活动，不能证明仓露本人回家。\n"
            "- 除非仓露在当前或后续用户消息中明确说『我回来了／我到家了』，否则禁止说欢迎回来、你回来了、听见门响、"
            "听见键盘声停了、听到椅子移动等系统没有真实提供的感官细节。\n"
            "- 可以根据已授权摘要聊应用或游戏，但不得假装看见具体操作、比赛结果、账号资料或未提供的画面。"
        )
        if self.state == PRESENCE_AWAY:
            return (
                common
                + "\n- 当前持久状态：仓露已经明确外出，并且尚未明确说回家。即使电脑出现活动也必须继续视为外出。"
            )
        if self.state == PRESENCE_HOME:
            return common + "\n- 当前持久状态：仓露最近明确说已经到家。"
        return common + "\n- 当前持久状态：未知。不要自行断言仓露在家、刚回家或位于某个房间。"
