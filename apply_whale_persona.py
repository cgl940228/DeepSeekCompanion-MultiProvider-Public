"""Apply the curated cohabiting whale-girl persona to local settings."""

from __future__ import annotations

from app.config.persona import PERSONA_PROFILE_VERSION, PROACTIVE_PROMPT, SYSTEM_PROMPT
from app.config.settings import Settings


def main() -> None:
    settings = Settings()
    values = {
        "persona.profile_version": PERSONA_PROFILE_VERSION,
        "persona.name": "汐汐",
        "persona.user_name": "仓露",
        "persona.language": "简体中文",
        "persona.system_prompt": SYSTEM_PROMPT.strip(),
        "persona.proactive_prompt": PROACTIVE_PROMPT.strip(),
    }
    for key, value in values.items():
        settings.set(key, value, save=False)
    settings.save()
    print(f"persona={settings.get('persona.name')}")
    print(f"settings={settings.path}")


if __name__ == "__main__":
    main()
