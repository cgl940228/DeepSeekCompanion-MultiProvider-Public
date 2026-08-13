from __future__ import annotations

import asyncio
import re

from winrt.windows.graphics.imaging import BitmapDecoder
from winrt.windows.media.ocr import OcrEngine
from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream


_API_KEY = re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b", re.IGNORECASE)
_GITHUB_TOKEN = re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b", re.IGNORECASE)
_AWS_KEY = re.compile(r"\bAKIA[A-Z0-9]{16}\b")
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_LONG_NUMBER = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}(?![\w.-])")
_SECRET_ASSIGNMENT = re.compile(
    r"(?i)(password|passcode|passwd|secret|token|api[ _-]?key|otp|pin|"
    r"密码|密碼|验证码|驗證碼|密钥|密鑰)\s*[:=：]\s*([^\s,，;；]{3,})"
)


def redact_sensitive_text(text: str) -> str:
    """Redact common secrets that OCR may pick up before text leaves the PC."""
    text = text.replace("\x00", "")
    # Mask explicit assignments first. Otherwise a token-specific replacement
    # may itself contain words such as "API Key" and be partially matched by
    # the assignment rule, leaving confusing fragments in the preview.
    text = _SECRET_ASSIGNMENT.sub(lambda match: f"{match.group(1)}: [已遮蔽敏感值]", text)
    text = _API_KEY.sub("[已遮蔽 API Key]", text)
    text = _GITHUB_TOKEN.sub("[已遮蔽存取令牌]", text)
    text = _AWS_KEY.sub("[已遮蔽云端存取金钥]", text)
    text = _JWT.sub("[已遮蔽登录令牌]", text)
    text = _LONG_NUMBER.sub("[已遮蔽可能的卡号]", text)
    return _EMAIL.sub("[已遮蔽电子邮件]", text)


class ScreenOcrService:
    """Run Windows.Media.Ocr against an in-memory PNG without writing a file."""

    def extract_text(self, png_data: bytes) -> str:
        if not png_data:
            raise ValueError("截圖資料是空的。")
        return asyncio.run(self._extract_text(png_data))

    async def _extract_text(self, png_data: bytes) -> str:
        stream = InMemoryRandomAccessStream()
        writer = DataWriter(stream)
        try:
            writer.write_bytes(png_data)
            await writer.store_async()
            await writer.flush_async()
            writer.detach_stream()
            stream.seek(0)
            decoder = await BitmapDecoder.create_async(stream)
            bitmap = await decoder.get_software_bitmap_async()
            engine = OcrEngine.try_create_from_user_profile_languages()
            if engine is None:
                raise RuntimeError("Windows 沒有可用的 OCR 語言，請先安裝中文或英文語言套件。")
            result = await engine.recognize_async(bitmap)
            text = redact_sensitive_text(result.text.strip())
            if len(text) > 8000:
                text = text[:8000].rstrip() + "\n[畫面文字過長，已截斷]"
            return text
        finally:
            try:
                writer.close()
            except OSError:
                pass
            stream.close()
