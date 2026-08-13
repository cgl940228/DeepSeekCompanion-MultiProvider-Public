from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.api.provider_catalog import profile_value
from app.api.provider_client import APIConfig, ProviderClient, image_message_content
from app.config.settings import Settings
from app.database.database import Database
from app.security.credential_store import get_api_key
from app.services.activity_service import ActivityService
from app.services.emotion_service import PET_STATES, STATE_SEMANTICS, infer_pet_state, resolve_pet_state
from app.services.image_service import PreparedImage
from app.services.presence_service import (
    PRESENCE_AWAY,
    PRESENCE_HOME,
    PresenceService,
    detect_presence_intent,
)


LOGGER = logging.getLogger(__name__)

RETIRED_OCEAN_STYLE_TERMS = (
    "数字深海",
    "深海",
    "海底",
    "海里",
    "水面",
    "浪花",
    "海水",
    "潮汐",
    "鲸歌",
    "鯨歌",
    "潜航",
    "潛航",
    "小海豚",
    "小鲸鱼",
    "小鯨魚",
    "沉进梦里的海",
    "🌊",
    "🐋",
    "🐬",
)
DIRECT_OCEAN_TOPIC_TERMS = (
    "海洋", "大海", "海边", "海邊", "鲸鱼", "鯨魚", "海豚", "水族馆", "水族館", "潜水", "潛水"
)
STYLE_CORRECTION = """当前人设风格校正：汐汐和仓露住在普通现代住宅里，不在海里或海底。
除非仓露当前正在直接讨论海洋主题，否则不得使用深海、水面、浪花、海水、潮汐、鲸歌、潜航、小海豚、小鲸鱼等意象、动作、昵称、比喻或表情符号。
历史中的海洋化助手回复属于已经停用的旧版风格，不得模仿或延续。请改用卧室、客厅、书桌、厨房、街道等普通居家与城市日常表达。"""

CONTENT_DIALOGUE = "dialogue"
CONTENT_HOME_ACTIVITY = "home_activity"
CONTENT_INNER_MONOLOGUE = "inner_monologue"
NON_DIALOGUE_PREFIXES = ("[汐汐在家]", "[汐汐心里想]")
UNVERIFIED_PHYSICAL_CLAIMS = (
    "欢迎回来",
    "歡迎回來",
    "你回来",
    "你回來",
    "回来啦",
    "回來啦",
    "回家啦",
    "听见门",
    "聽見門",
    "听到门",
    "聽到門",
    "门响",
    "門響",
    "键盘声停",
    "鍵盤聲停",
    "椅子挪动",
    "椅子挪動",
)


def discusses_ocean_topic(text: str) -> bool:
    folded = text.casefold()
    return any(term in folded for term in DIRECT_OCEAN_TOPIC_TERMS)


def has_retired_ocean_style(text: str) -> bool:
    return any(term in text for term in RETIRED_OCEAN_STYLE_TERMS)


def has_unverified_physical_claim(text: str) -> bool:
    return any(term in text for term in UNVERIFIED_PHYSICAL_CLAIMS)


def remove_unverified_physical_claims(text: str) -> str:
    parts = re.split(r"(?<=[。！？!?])", text)
    cleaned = "".join(part for part in parts if not has_unverified_physical_claim(part)).strip()
    return cleaned


def valid_away_non_dialogue(text: str) -> bool:
    folded = text.strip()
    if not folded or has_unverified_physical_claim(folded) or any(mark in folded for mark in "?？"):
        return False
    if re.match(r"^(?:仓露|倉露)[，,：:]", folded):
        return False
    if "你" in folded or "妳" in folded:
        return False
    return True


def strip_non_dialogue_prefix(text: str) -> str:
    cleaned = text.strip()
    for prefix in NON_DIALOGUE_PREFIXES:
        if cleaned.startswith(prefix):
            return cleaned[len(prefix):].lstrip(" ：:")
    return cleaned


@dataclass(slots=True)
class ChatReply:
    text: str
    emotion: str
    content_kind: str = CONTENT_DIALOGUE

    def __str__(self) -> str:
        return self.text


def normalize_emotion_choice(raw: str, fallback: str = "neutral") -> str:
    candidate = raw.casefold().strip()
    selected = ""
    for state in sorted(PET_STATES, key=len, reverse=True):
        if re.search(rf"(?<![a-z]){re.escape(state)}(?![a-z])", candidate):
            selected = state
            break
    return resolve_pet_state(selected, fallback)


class ChatService:
    def __init__(
        self,
        database: Database,
        settings: Settings,
        activity: ActivityService | None = None,
        presence: PresenceService | None = None,
    ) -> None:
        self.database = database
        self.settings = settings
        self.activity = activity
        self.presence = presence or PresenceService(settings)

    def client(self, *, temperature: float | None = None, max_tokens: int | None = None) -> ProviderClient:
        provider_id = str(self.settings.get("api.provider", "deepseek"))
        return ProviderClient(
            APIConfig(
                api_key=get_api_key(provider_id),
                provider_id=provider_id,
                base_url=profile_value(self.settings, provider_id, "base_url"),
                model=profile_value(self.settings, provider_id, "model"),
                temperature=float(self.settings.get("api.temperature")) if temperature is None else temperature,
                max_tokens=int(self.settings.get("api.max_tokens")) if max_tokens is None else max_tokens,
                timeout=float(self.settings.get("api.timeout")),
            )
        )

    def context(self, conversation_id: int, current_text: str = "") -> list[dict[str, Any]]:
        limit = int(self.settings.get("chat.context_messages", 30))
        conversation = self.database.query("SELECT summary FROM conversations WHERE id=?", (conversation_id,))
        summary = conversation[0]["summary"] if conversation else ""
        memories = self.database.relevant_memories(current_text)
        system = self.settings.get("persona.system_prompt")
        system += f"\n\n{STYLE_CORRECTION}"
        system += f"\n\n{self.presence.prompt_context()}"
        if summary:
            system += f"\n\n先前對話摘要：{summary}"
        if memories:
            system += "\n\n可能相關的使用者記憶：\n- " + "\n- ".join(memories)
        if (
            self.activity
            and self.settings.get("activity.enabled", False)
            and self.settings.get("activity.include_in_chat", True)
        ):
            system += (
                "\n\n以下是使用者明确授权、仅在内存中保存的最近前台活动与安全观察摘要。"
                "其中的 OCR 文字可能不完整、过时或识别错误，只能作为轻量线索，不能据此断言"
                "使用者的意图，也不要声称你能直接控制电脑或持续看见整个屏幕：\n"
                + self.activity.summary()
            )
        messages = [{"role": "system", "content": system}]
        allow_ocean_context = discusses_ocean_topic(current_text)
        for row in self.database.messages(conversation_id, limit):
            if row["role"] not in {"user", "assistant"}:
                continue
            if (
                row["role"] == "assistant"
                and not allow_ocean_context
                and has_retired_ocean_style(row["content"])
            ):
                continue
            messages.append({"role": row["role"], "content": row["content"]})
        return messages

    def _chat_with_style_guard(
        self,
        messages: list[dict[str, Any]],
        *,
        topic_text: str = "",
        allow_return_greeting: bool = False,
    ) -> str:
        client = self.client()
        text = client.chat(messages)
        ocean_violation = not discusses_ocean_topic(topic_text) and has_retired_ocean_style(text)
        grounding_violation = not allow_return_greeting and has_unverified_physical_claim(text)
        if not ocean_violation and not grounding_violation:
            return text
        LOGGER.warning("回复含已停用风格或无依据的现实感官描述，自动加强约束并重试一次")
        guarded = [dict(message) for message in messages]
        guarded[0]["content"] += (
            f"\n\n{STYLE_CORRECTION}\n上一稿违反了这项规则。请重新回答原问题，保留有用内容，"
            "但完全移除海洋场景、海洋比喻、海洋昵称和鲸鱼表情符号。"
            "也不得捏造欢迎回家、门响、键盘停声、椅子移动等没有可靠传感器证据的现实细节。"
        )
        retried = client.chat(guarded)
        if not allow_return_greeting and has_unverified_physical_claim(retried):
            retried = remove_unverified_physical_claims(retried)
            if not retried:
                return "我会只根据你明确告诉我的状态回应，不把电脑活动当成你已经回家。"
        return retried

    def decide_pet_emotion(self, user_text: str, assistant_text: str) -> str:
        fallback = infer_pet_state(user_text, assistant_text)
        if not self.settings.get("desktop_pet.ai_emotion_control", True):
            return fallback
        prompt = f"""使用者刚才说：
{user_text[:800] or '（没有新的使用者消息）'}

汐汐刚才回复：
{assistant_text[:1200]}

请选择汐汐现在最适合表演的桌宠状态。"""
        state_guide = "；".join(f"{state}={meaning}" for state, meaning in STATE_SEMANTICS.items())
        director = (
            "你是汐汐桌宠的动作与表情导演。根据使用者的话、汐汐的回复和实际语气，"
            "只选择一个最贴切的状态。动作必须和情绪一致：明确生气时只能选 angry，"
            "难过时优先 comfort 或 worried，绝不能用 happy、cheer 或 wave；"
            "没有足够证据就选 neutral，不要为了热闹乱用动作。\n"
            f"状态说明：{state_guide}。\n"
            "只返回一个上述小写英文单词，不要标点、代码块或解释。"
        )
        try:
            raw = self.client(temperature=0.15, max_tokens=12).chat(
                [{"role": "system", "content": director}, {"role": "user", "content": prompt}],
                retries=1,
            )
            return normalize_emotion_choice(raw, fallback)
        except Exception as exc:
            LOGGER.warning("AI 表情判断失败，改用本机规则：%s", exc)
            return fallback

    def reply(self, conversation_id: int) -> ChatReply:
        rows = self.database.messages(conversation_id, 1)
        current_text = rows[-1]["content"] if rows else ""
        text = self._chat_with_style_guard(
            self.context(conversation_id, current_text),
            topic_text=current_text,
            allow_return_greeting=detect_presence_intent(current_text) == PRESENCE_HOME,
        )
        return ChatReply(text, self.decide_pet_emotion(current_text, text))

    def reply_with_image(
        self,
        conversation_id: int,
        prompt: str,
        image: PreparedImage,
    ) -> ChatReply:
        """Send a one-shot image without persisting its bytes in chat history."""
        messages = self.context(conversation_id, prompt)
        for message in reversed(messages):
            if message.get("role") == "user":
                message["content"] = image_message_content(prompt, image.media_type, image.data)
                break
        else:
            messages.append(
                {
                    "role": "user",
                    "content": image_message_content(prompt, image.media_type, image.data),
                }
            )
        text = self._chat_with_style_guard(
            messages,
            topic_text=prompt,
            allow_return_greeting=detect_presence_intent(prompt) == PRESENCE_HOME,
        )
        return ChatReply(text, self.decide_pet_emotion(prompt, text))

    def test_connection(self) -> str:
        result = self.client().chat(
            [
                {"role": "system", "content": "你是 API 連線測試助手。"},
                {"role": "user", "content": "只回答：連線成功"},
            ],
            retries=0,
        )
        return result

    def proactive(self, conversation_id: int, reason: str) -> ChatReply:
        rows = self.database.messages(conversation_id, 10)
        last_time = rows[-1]["created_at"] if rows else "從未聊過"
        safe_recent = [
            row
            for row in rows[-6:]
            if row["role"] != "assistant" or not has_retired_ocean_style(row["content"])
        ]
        recent = "\n".join(
            f"{row['role']}: {row['content'][:200]}" for row in safe_recent
        ) or "沒有近期對話"
        activity = self.activity.summary() if self.activity and self.activity.enabled else "活動感知未啟用"
        now = datetime.now().astimezone()
        away = self.presence.state == PRESENCE_AWAY
        game = self.activity.current_game if self.activity else None
        mode_instruction = ""
        content_kind = CONTENT_DIALOGUE
        prefix = ""
        if away:
            content_kind = (
                CONTENT_HOME_ACTIVITY if now.minute % 2 == 0 else CONTENT_INNER_MONOLOGUE
            )
            prefix = "[汐汐在家]" if content_kind == CONTENT_HOME_ACTIVITY else "[汐汐心里想]"
            mode_instruction = (
                "\n这次不是对仓露说话，而是一则仓露外出期间的无声居家动态。"
                "只写汐汐在普通家里做的一件小事，或一句简短内心独白；不要称呼仓露、不要使用第二人称、不要提问，"
                "也不要假装仓露已经回家。正文不要自行加分类标签。"
            )
        elif reason.startswith("游戏识别：") and game is not None:
            mode_instruction = (
                f"\n已可靠识别的唯一信息是《{game.display_name}》最近位于前台。"
                "可以自然聊一句这个游戏的通用玩法、气氛或问一个不剧透的小问题；"
                "不要声称看见当前关卡、操作、胜负、队友或账号内容，不确定的具体事实不要编造。"
            )
        prompt = (
            f"現在時間：{now:%H:%M}\n今天日期：{now:%Y-%m-%d}\n"
            f"觸發原因：{reason}\n上次對話時間：{last_time}\n最近對話：\n{recent}\n\n"
            f"使用者授权分享的最近前台活动（可能不完整）：\n{activity}\n\n"
            f"{self.settings.get('persona.proactive_prompt')}"
            f"{mode_instruction}"
        )
        text = self._chat_with_style_guard(
            [
                {
                    "role": "system",
                    "content": (
                        f"{self.settings.get('persona.system_prompt')}\n\n{STYLE_CORRECTION}"
                        f"\n\n{self.presence.prompt_context()}"
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            topic_text=reason,
        )
        if away:
            body = strip_non_dialogue_prefix(text)
            if not valid_away_non_dialogue(body):
                body = (
                    "把客厅简单收拾了一遍，又坐到桌边安静看了会儿书。"
                    if content_kind == CONTENT_HOME_ACTIVITY
                    else "仓露出门还没回来，希望今天一切都顺顺利利。"
                )
            text = f"{prefix} {body}"
        return ChatReply(text, self.decide_pet_emotion("", text), content_kind)
