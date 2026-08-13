from __future__ import annotations

import ctypes
import os
import re
from ctypes import wintypes
from pathlib import Path

import keyring

from app.api.provider_catalog import provider_template
from app.config.settings import app_data_dir


SERVICE_NAME = "DeepSeekCompanionMultiProvider"
LEGACY_SERVICE_NAME = "DeepSeekCompanion"
LEGACY_ACCOUNT_NAME = "DeepSeek API Key"


class CredentialError(RuntimeError):
    pass


class DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]


def _safe_provider_id(provider_id: str) -> str:
    safe = re.sub(r"[^a-z0-9_-]", "-", provider_id.casefold()).strip("-")
    return safe or "custom"


def _account_name(provider_id: str) -> str:
    return f"API Key - {_safe_provider_id(provider_id)}"


def _fallback_path(provider_id: str) -> Path:
    return app_data_dir() / f"api_key_{_safe_provider_id(provider_id)}.dat"


def _legacy_fallback_path() -> Path:
    base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    return base / "DeepSeekCompanion" / "api_key.dat"


def _dpapi_encrypt(value: str) -> bytes:
    raw = value.encode("utf-8")
    buffer = ctypes.create_string_buffer(raw)
    source = DATA_BLOB(len(raw), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte)))
    result = DATA_BLOB()
    if not ctypes.windll.crypt32.CryptProtectData(
        ctypes.byref(source), SERVICE_NAME, None, None, None, 0, ctypes.byref(result)
    ):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(result.pbData, result.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(result.pbData)


def _dpapi_decrypt(payload: bytes) -> str:
    buffer = ctypes.create_string_buffer(payload)
    source = DATA_BLOB(len(payload), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte)))
    result = DATA_BLOB()
    if not ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(source), None, None, None, None, 0, ctypes.byref(result)
    ):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(result.pbData, result.cbData).decode("utf-8")
    finally:
        ctypes.windll.kernel32.LocalFree(result.pbData)


def _read_stored_key(service: str, account: str, fallback: Path | None = None) -> str:
    try:
        value = keyring.get_password(service, account) or ""
        if value:
            return value
    except Exception:
        pass
    if fallback is None or not fallback.exists():
        return ""
    try:
        return _dpapi_decrypt(fallback.read_bytes())
    except (OSError, UnicodeDecodeError) as exc:
        raise CredentialError(f"无法解密本机 API Key：{exc}") from exc


def get_api_key(provider_id: str = "deepseek") -> str:
    provider_id = _safe_provider_id(provider_id)
    value = _read_stored_key(SERVICE_NAME, _account_name(provider_id), _fallback_path(provider_id))
    if value or provider_id != "deepseek":
        return value

    legacy = _read_stored_key(LEGACY_SERVICE_NAME, LEGACY_ACCOUNT_NAME, _legacy_fallback_path())
    if legacy:
        # Copy, never move: the official version keeps its original credential.
        set_api_key(legacy, "deepseek")
    return legacy


def set_api_key(value: str, provider_id: str = "deepseek") -> None:
    value = value.strip()
    provider_id = _safe_provider_id(provider_id)
    account = _account_name(provider_id)
    path = _fallback_path(provider_id)
    if not value:
        try:
            keyring.delete_password(SERVICE_NAME, account)
        except Exception:
            pass
        path.unlink(missing_ok=True)
        return
    try:
        keyring.set_password(SERVICE_NAME, account, value)
        if keyring.get_password(SERVICE_NAME, account) == value:
            path.unlink(missing_ok=True)
            return
    except Exception:
        pass
    try:
        encrypted = _dpapi_encrypt(value)
        temp = path.with_suffix(".tmp")
        temp.write_bytes(encrypted)
        temp.replace(path)
        if _dpapi_decrypt(path.read_bytes()) != value:
            raise CredentialError("DPAPI 写入后验证失败。")
    except (OSError, CredentialError) as exc:
        raise CredentialError(f"无法安全储存 API Key：{exc}") from exc


def masked_key(provider_id: str = "deepseek") -> str:
    key = get_api_key(provider_id)
    if not key:
        return f"尚未设定 {provider_template(provider_id).label} Key"
    return f"已安全储存：{key[:3]}••••••{key[-4:]}"
