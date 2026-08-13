# -*- mode: python ; coding: utf-8 -*-

import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules


vendor_path = str((Path.cwd() / "app" / "vendor").resolve())
if vendor_path not in sys.path:
    sys.path.insert(0, vendor_path)

codex_datas, codex_binaries, codex_hiddenimports = collect_all("codex_cli_bin")

hiddenimports = (
    collect_submodules("keyring.backends")
    + collect_submodules("pyttsx3.drivers")
    + collect_submodules("winrt")
    + collect_submodules("openai_codex")
    + codex_hiddenimports
)

a = Analysis(
    ["launcher.py"],
    pathex=[".", vendor_path],
    binaries=codex_binaries,
    datas=[
        ("app/resources/whale-icon.png", "app/resources"),
        ("app/resources/whale-icon.ico", "app/resources"),
        ("app/resources/whale-tail.svg", "app/resources"),
        ("app/resources/chat_backgrounds/deep-ocean.svg", "app/resources/chat_backgrounds"),
        ("app/resources/chat_backgrounds/xixi-home.svg", "app/resources/chat_backgrounds"),
        ("app/resources/voice/xixi-reference.wav", "app/resources/voice"),
        ("app/resources/pet/neutral.png", "app/resources/pet"),
        ("app/resources/pet/happy.png", "app/resources/pet"),
        ("app/resources/pet/shy.png", "app/resources/pet"),
        ("app/resources/pet/worried.png", "app/resources/pet"),
        ("app/resources/pet/jealous.png", "app/resources/pet"),
        ("app/resources/pet/sleepy.png", "app/resources/pet"),
        ("app/resources/pet/sleepy-lying.png", "app/resources/pet"),
        ("app/resources/pet/walk-1.png", "app/resources/pet"),
        ("app/resources/pet/walk-2.png", "app/resources/pet"),
        ("app/resources/pet/walk-3.png", "app/resources/pet"),
        ("app/resources/pet/walk-4.png", "app/resources/pet"),
        ("app/resources/pet/walk-5.png", "app/resources/pet"),
        ("app/resources/pet/walk-6.png", "app/resources/pet"),
        ("app/resources/pet/walk-7.png", "app/resources/pet"),
        ("app/resources/pet/walk-8.png", "app/resources/pet"),
        ("app/resources/pet/wave.png", "app/resources/pet"),
        ("app/resources/pet/cheer.png", "app/resources/pet"),
        ("app/resources/pet/comfort.png", "app/resources/pet"),
        ("app/resources/pet/angry.png", "app/resources/pet"),
        ("app/resources/pet/curious.png", "app/resources/pet"),
        ("app/resources/pet/hug.png", "app/resources/pet"),
        ("app/resources/pet/surprised.png", "app/resources/pet"),
        ("app/resources/pet/stretch.png", "app/resources/pet"),
        ("app/resources/pet/pat.png", "app/resources/pet"),
        ("app/resources/pet/kiss.png", "app/resources/pet"),
        ("app/resources/pet/work.png", "app/resources/pet"),
        ("app/resources/pet/snack.png", "app/resources/pet"),
        ("app/resources/pet/daydream.png", "app/resources/pet"),
        ("app/resources/pet/welcome_home.png", "app/resources/pet"),
        ("app/services/voxcpm_bridge_server.py", "app/services"),
    ] + codex_datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="DeepSeekCompanionMultiProvider",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=["app/resources/whale-icon.ico"],
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="DeepSeekCompanionMultiProvider",
)
