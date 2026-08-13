"""Prepare user-confirmed images for one-shot multimodal API requests."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QColor, QImage, QImageReader, QPainter


IMAGE_DIALOG_FILTER = "图片 (*.png *.jpg *.jpeg *.webp *.bmp *.gif);;所有文件 (*)"
SUPPORTED_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
MAX_SOURCE_BYTES = 25 * 1024 * 1024
MAX_SOURCE_PIXELS = 60_000_000
MAX_DIMENSION = 2048
MAX_PREPARED_BYTES = 8 * 1024 * 1024


class ImageReadError(RuntimeError):
    pass


@dataclass(slots=True)
class PreparedImage:
    name: str
    media_type: str
    data: bytes
    image: QImage

    @property
    def width(self) -> int:
        return self.image.width()

    @property
    def height(self) -> int:
        return self.image.height()


class ImageService:
    """Decode, resize, orient, and re-encode images without persistent files."""

    def read_file(self, selected: str | Path) -> PreparedImage:
        path = Path(selected)
        if not path.is_file():
            raise ImageReadError("找不到所选图片。")
        if path.suffix.casefold() not in SUPPORTED_SUFFIXES:
            raise ImageReadError("不支持这种图片格式；请使用 PNG、JPG、WebP、BMP 或 GIF。")
        if path.stat().st_size > MAX_SOURCE_BYTES:
            raise ImageReadError("图片超过 25 MB，请先缩小后再传送。")

        reader = QImageReader(str(path))
        reader.setAutoTransform(True)
        size = reader.size()
        if size.isValid() and size.width() * size.height() > MAX_SOURCE_PIXELS:
            raise ImageReadError("图片像素过大，请先缩小后再传送。")
        image = reader.read()
        if image.isNull():
            raise ImageReadError(f"无法读取图片：{reader.errorString() or '格式损坏'}")
        return self.prepare_image(image, path.name, prefer_png=path.suffix.casefold() == ".png")

    def prepare_image(
        self,
        image: QImage,
        name: str = "clipboard.png",
        *,
        prefer_png: bool = False,
    ) -> PreparedImage:
        if image.isNull():
            raise ImageReadError("图片资料是空的。")
        if image.width() * image.height() > MAX_SOURCE_PIXELS:
            raise ImageReadError("图片像素过大，请先缩小后再传送。")

        normalized = image
        if max(image.width(), image.height()) > MAX_DIMENSION:
            normalized = image.scaled(
                MAX_DIMENSION,
                MAX_DIMENSION,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )

        if prefer_png:
            payload = self._encode(normalized, "PNG")
            if payload and len(payload) <= MAX_PREPARED_BYTES:
                return PreparedImage(Path(name).name or "image.png", "image/png", payload, normalized)

        opaque = self._on_white_background(normalized)
        payload = self._encode(opaque, "JPG", quality=88)
        if not payload:
            raise ImageReadError("无法准备图片资料。")
        if len(payload) > MAX_PREPARED_BYTES:
            raise ImageReadError("缩放后的图片仍超过 8 MB，请再缩小后重试。")
        output_name = Path(name).name or "image.jpg"
        return PreparedImage(output_name, "image/jpeg", payload, opaque)

    @staticmethod
    def _on_white_background(image: QImage) -> QImage:
        result = QImage(image.size(), QImage.Format.Format_RGB32)
        result.fill(QColor("white"))
        painter = QPainter(result)
        painter.drawImage(0, 0, image)
        painter.end()
        return result

    @staticmethod
    def _encode(image: QImage, image_format: str, *, quality: int = -1) -> bytes:
        data = QByteArray()
        buffer = QBuffer(data)
        if not buffer.open(QIODevice.OpenModeFlag.WriteOnly):
            return b""
        ok = image.save(buffer, image_format, quality)
        buffer.close()
        return bytes(data) if ok else b""


def is_supported_image_path(path: str | Path) -> bool:
    return Path(path).suffix.casefold() in SUPPORTED_SUFFIXES
