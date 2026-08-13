from __future__ import annotations


# Every value is both an AI-director token and a matching sprite filename.
BASE_EMOTIONS = {
    "neutral",
    "happy",
    "shy",
    "worried",
    "jealous",
    "sleepy",
}
LEGACY_ACTION_STATES = {
    "wave",
    "cheer",
    "comfort",
    "angry",
    "curious",
    "hug",
    "surprised",
    "stretch",
}
HOME_ACTION_STATES = {
    "pat",
    "kiss",
    "work",
    "snack",
    "daydream",
    "welcome_home",
}
ACTION_STATES = LEGACY_ACTION_STATES | HOME_ACTION_STATES
PET_STATES = BASE_EMOTIONS | ACTION_STATES

# Kept as a compatibility alias for existing callers and settings.
EMOTIONS = PET_STATES


STATE_SEMANTICS: dict[str, str] = {
    "pat": "被使用者摸头、轻轻夸奖或需要亲昵回应",
    "kiss": "明确的亲亲、晚安吻或情侣间亲密回应",
    "work": "陪使用者办公、阅读文件、整理资料或安静做事",
    "snack": "一起吃点心、喝水、吃饭或居家休息",
    "daydream": "发呆、打哈欠、放空或短暂走神",
    "welcome_home": "使用者回家、重新出现或结束外出时迎接",
    "neutral": "平静聆听、一般说明、没有明显情绪",
    "happy": "轻松开心、友善微笑",
    "shy": "被亲密称赞、害羞或轻微心动",
    "worried": "错误、健康、安全、失败或需要认真关心",
    "jealous": "久未互动或无压力的可爱吃醋",
    "sleepy": "已经要睡觉、晚安、躺下休息",
    "wave": "见面、早安、欢迎回来或告别时挥手",
    "cheer": "明确成功、完成、庆祝或强烈鼓励",
    "comfort": "对方难过、受伤、哭泣时温柔安慰",
    "angry": "明确生气、愤怒、不满或被冒犯；绝不能用开心动作",
    "curious": "认真提问、探索、疑惑或等待说明",
    "hug": "对方明确要抱抱，或亲密且适合拥抱",
    "surprised": "真正出乎意料、震惊或突然发生的事",
    "stretch": "久坐、刚醒、稍累但还没有要睡觉",
}


_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("welcome_home", ("我回来了", "我回家了", "刚到家", "回到家了", "下班回家")),
    ("kiss", ("亲亲", "親親", "亲一下", "親一下", "吻我", "晚安吻", "啾", "😘", "💋")),
    ("pat", ("摸摸头", "摸头", "摸摸妳", "摸摸你", "揉揉头", "拍拍头")),
    ("work", ("陪我工作", "陪我办公", "一起工作", "看文件", "整理资料", "讀文件", "办公")),
    ("snack", ("吃点心", "吃東西", "吃东西", "喝水", "喝茶", "餅乾", "饼干", "零食")),
    ("daydream", ("发呆", "發呆", "打哈欠", "放空", "走神")),
    (
        "angry",
        (
            "生气", "生氣", "愤怒", "憤怒", "火大", "气死", "氣死", "冒火",
            "讨厌", "討厭", "烦死", "煩死", "恼火", "惱火", "被冒犯", "😠", "😡", "🤬",
        ),
    ),
    (
        "comfort",
        (
            "难过", "難過", "伤心", "傷心", "想哭", "哭了", "委屈", "心痛",
            "失恋", "失戀", "安慰我", "陪陪我", "😢", "😭", "😞",
        ),
    ),
    (
        "worried",
        (
            "焦虑", "焦慮", "害怕", "担心", "擔心", "生病", "不舒服", "受伤", "受傷",
            "失败", "失敗", "错误", "錯誤", "崩溃", "崩潰", "危险", "危險", "糟糕", "😟",
        ),
    ),
    (
        "sleepy",
        ("困了", "好困", "想睡", "晚安", "睡觉", "睡覺", "去睡", "躺下", "休息", "😴"),
    ),
    ("jealous", ("吃醋", "不理你", "忽略你", "冷落", "别的 ai", "別的 ai", "其他 ai", "哼")),
    ("hug", ("抱抱我", "抱我", "给我抱", "給我抱", "来抱抱", "來抱抱", "拥抱", "擁抱", "🫂")),
    (
        "shy",
        (
            "爱你", "愛你", "喜欢你", "喜歡你", "想你", "可爱", "可愛", "漂亮",
            "亲亲", "親親", "老婆", "宝贝", "寶貝", "心动", "心動", "🥰", "😘", "💕", "❤️",
        ),
    ),
    (
        "cheer",
        (
            "太好了", "成功", "完成了", "做到了", "通关", "通關", "赢了", "贏了",
            "恭喜", "好耶", "庆祝", "慶祝", "🎉", "🥳",
        ),
    ),
    ("surprised", ("吓一跳", "嚇一跳", "没想到", "沒想到", "居然", "竟然", "震惊", "震驚", "😲", "😮")),
    ("wave", ("你好", "早安", "早上好", "午安", "欢迎回来", "歡迎回來", "我回来了", "我回來了", "再见", "再見", "拜拜", "👋")),
    ("stretch", ("伸懒腰", "伸懶腰", "久坐", "刚睡醒", "剛睡醒", "活动一下", "活動一下", "🥱")),
    (
        "happy",
        (
            "开心", "開心", "高兴", "高興", "谢谢", "謝謝", "真棒", "哈哈", "嘿嘿",
            "笑", "真好", "😊", "😄", "✨",
        ),
    ),
    ("curious", ("为什么", "為什麼", "怎么会", "怎麼會", "好奇", "想知道", "不明白", "疑惑", "？", "?")),
)


_STRICT_COMPATIBILITY: dict[str, set[str]] = {
    "angry": {"angry"},
    "comfort": {"comfort", "worried", "hug"},
    "worried": {"worried", "comfort"},
    "sleepy": {"sleepy", "stretch"},
    "jealous": {"jealous"},
}


def infer_pet_state(*texts: str) -> str:
    """Infer one deterministic state, with emotionally important cues first."""
    combined = " ".join(text for text in texts if text).casefold()
    for state, keywords in _KEYWORDS:
        if any(keyword in combined for keyword in keywords):
            return state
    return "neutral"


def resolve_pet_state(candidate: str, fallback: str = "neutral") -> str:
    """Reject an AI choice when it conflicts with a strong local emotion cue."""
    selected = candidate if candidate in PET_STATES else fallback
    fallback = fallback if fallback in PET_STATES else "neutral"
    compatible = _STRICT_COMPATIBILITY.get(fallback)
    if compatible is not None and selected not in compatible:
        return fallback
    return selected if selected in PET_STATES else "neutral"


def infer_emotion(*texts: str) -> str:
    """Compatibility wrapper returning the full pet state, including actions."""
    return infer_pet_state(*texts)
