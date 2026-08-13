from __future__ import annotations

import json
import os
from copy import deepcopy
from pathlib import Path
from typing import Any

from app.api.provider_catalog import default_profiles
from app.config.persona import PERSONA_PROFILE_VERSION


APP_NAME = "DeepSeekCompanionMultiProvider"
DISPLAY_NAME = "DeepSeek Companion MultiProvider"

DEFAULTS: dict[str, Any] = {
    "api": {
        "provider": "deepseek",
        "base_url": "https://api.deepseek.com",
        "model": "deepseek-v4-flash",
        "profiles": default_profiles(),
        "temperature": 0.8,
        "max_tokens": 1000,
        "timeout": 45,
    },
    "persona": {
        "profile_version": PERSONA_PROFILE_VERSION,
        "name": "AI 伙伴",
        "user_name": "",
        "language": "繁體中文",
        "system_prompt": "",
        "proactive_prompt": "",
    },
    "chat": {
        "context_messages": 30,
        "background_enabled": True,
        "background_image": "xixi-home.svg",
        "background_opacity": 24,
    },
    "proactive": {
        "enabled": False,
        "paused": False,
        "idle_minutes": 30,
        "idle_enabled": True,
        "idle_once_until_active": True,
        "startup_enabled": True,
        "startup_cooldown_minutes": 240,
        "startup_minimize": False,
        "random_enabled": True,
        "random_start": "09:00",
        "random_end": "23:30",
        "random_min_minutes": 45,
        "random_max_minutes": 90,
        "daily_limit": 10,
    },
    "quiet": {"manual": False, "enabled": False, "start": "03:00", "end": "08:30"},
    "presence": {
        "state": "unknown",
        "updated_at": "",
        "source": "",
    },
    "tts": {
        "enabled": True,
        "proactive_only": False,
        "backend": "voxcpm",
        "rate": 180,
        "volume": 0.9,
        "voice": "",
        "voxcpm_auto_start": True,
        "voxcpm_url": "http://127.0.0.1:8766",
        "voxcpm_python": r"C:\AI\VoxCPM\venv\Scripts\python.exe",
        "voxcpm_model": "openbmb/VoxCPM2",
        "voxcpm_reference_audio": "xixi-reference.wav",
        "voxcpm_prompt_text": "那个哥哥，我今晚可以待在你旁边吗？就一下下就好。",
        "voxcpm_gpu_memory_fraction": 0.75,
        "voxcpm_control": "语气自然，吐字清楚",
    },
    "activity": {
        "enabled": False,
        "include_in_chat": True,
        "share_window_titles": True,
        "sample_seconds": 10,
        "observation_enabled": False,
        "allowed_apps": "",
        "observation_interval_seconds": 30,
        "retention_minutes": 60,
        "game_detection_enabled": True,
        "game_chat_enabled": True,
        "game_chat_cooldown_minutes": 180,
        "game_outfit_enabled": False,
        "game_hold_minutes": 5,
        "excluded_terms": (
            "密码,密碼,password,passkey,credential,凭据,憑據,api key,密钥,密鑰,"
            "incognito,inprivate,无痕,無痕,deepseek companion"
        ),
        "excluded_apps": "1password,bitwarden,keepass,credentialuibroker",
    },
    "desktop_pet": {
        "enabled": True,
        "wander_enabled": True,
        "size": 270,
        "animation_speed_percent": 100,
        "motion_intensity_percent": 100,
        "walk_speed_pixels": 1,
        "wander_pause_seconds": 8,
        "idle_action_interval_seconds": 73,
        "home_animation_weights": {
            "pat": 2,
            "kiss": 1,
            "work": 4,
            "snack": 3,
            "daydream": 4,
            "welcome_home": 1,
        },
        "sleep_zzz_enabled": True,
        "jealous_minutes": 45,
        "position_x": -1,
        "position_y": -1,
        "last_interaction_epoch": 0,
        "ai_emotion_control": True,
    },
    "general": {
        "theme": "ocean",
        "font_size": 14,
        "close_to_tray": True,
        "autostart": False,
        "window_width": 1120,
        "window_height": 760,
    },
}

def app_data_dir() -> Path:
    base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    path = base / APP_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def logs_dir() -> Path:
    path = app_data_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result


class Settings:
    """JSON settings store. Secrets are deliberately excluded."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or app_data_dir() / "settings.json"
        self.data = deepcopy(DEFAULTS)
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            self.save()
            return
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            loaded_api = loaded.setdefault("api", {})
            if "profiles" not in loaded_api:
                profiles = default_profiles()
                profiles["deepseek"] = {
                    "base_url": str(loaded_api.get("base_url", "https://api.deepseek.com")),
                    "model": str(loaded_api.get("model", "deepseek-v4-flash")),
                }
                loaded_api["profiles"] = profiles
            loaded_api.setdefault("provider", "deepseek")
            persona = loaded.setdefault("persona", {})
            legacy_system = str(persona.get("system_prompt", ""))
            legacy_proactive = str(persona.get("proactive_prompt", ""))
            legacy_curated_profile = (
                persona.get("name") == "汐汐"
                and persona.get("user_name") in {"仓露", "倉露"}
                and "和仓露住在普通现代住宅里的鲸鱼娘恋人" in legacy_system
                and "请以汐汐的身份，主动对仓露" in legacy_proactive
            )
            if legacy_curated_profile:
                persona.update(
                    {
                        "profile_version": PERSONA_PROFILE_VERSION,
                        "name": "AI 伙伴",
                        "user_name": "",
                        "language": "繁體中文",
                        "system_prompt": "",
                        "proactive_prompt": "",
                    }
                )
            self.data = deep_merge(DEFAULTS, loaded)
            if legacy_curated_profile:
                self.save()
        except (OSError, json.JSONDecodeError):
            self.data = deepcopy(DEFAULTS)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(self.path)

    def get(self, dotted: str, default: Any = None) -> Any:
        value: Any = self.data
        for key in dotted.split("."):
            if not isinstance(value, dict) or key not in value:
                return default
            value = value[key]
        return value

    def set(self, dotted: str, value: Any, *, save: bool = True) -> None:
        target = self.data
        parts = dotted.split(".")
        for key in parts[:-1]:
            target = target.setdefault(key, {})
        target[parts[-1]] = value
        if save:
            self.save()


def assistant_display_name(settings: Settings) -> str:
    return str(settings.get("persona.name", "")).strip() or "AI 伙伴"


def user_display_name(settings: Settings) -> str:
    return str(settings.get("persona.user_name", "")).strip() or "使用者"
