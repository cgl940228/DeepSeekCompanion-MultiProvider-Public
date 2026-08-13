"""Manage user-replaceable chat background images."""

from __future__ import annotations

import shutil
from pathlib import Path

from app.config.settings import Settings


SUPPORTED_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".svg"}
DEFAULT_BACKGROUND_NAME = "xixi-home.svg"


def chat_backgrounds_dir(settings: Settings) -> Path:
    path = settings.path.parent / "chat_backgrounds"
    path.mkdir(parents=True, exist_ok=True)
    return path


def ensure_default_background(settings: Settings) -> Path:
    destination = chat_backgrounds_dir(settings) / DEFAULT_BACKGROUND_NAME
    if not destination.exists():
        source = Path(__file__).resolve().parents[1] / "resources" / "chat_backgrounds" / DEFAULT_BACKGROUND_NAME
        if source.exists():
            shutil.copyfile(source, destination)
    return destination


def available_backgrounds(settings: Settings) -> list[Path]:
    ensure_default_background(settings)
    return sorted(
        (
            path
            for path in chat_backgrounds_dir(settings).iterdir()
            if path.is_file() and path.suffix.casefold() in SUPPORTED_SUFFIXES
        ),
        key=lambda path: path.name.casefold(),
    )


def selected_background(settings: Settings) -> Path | None:
    if not settings.get("chat.background_enabled", True):
        return None
    backgrounds = available_backgrounds(settings)
    if not backgrounds:
        return None
    selected_name = Path(str(settings.get("chat.background_image", DEFAULT_BACKGROUND_NAME))).name
    return next((path for path in backgrounds if path.name == selected_name), backgrounds[0])
