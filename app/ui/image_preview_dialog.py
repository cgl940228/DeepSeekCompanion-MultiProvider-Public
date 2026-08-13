from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QLineEdit, QVBoxLayout

from app.services.image_service import PreparedImage


class ImagePreviewDialog(QDialog):
    def __init__(
        self,
        image: PreparedImage,
        provider_label: str,
        direct_vision: bool,
        initial_focus: str = "",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("图片附件 · 发送确认")
        self.setModal(True)
        self.resize(920, 720)
        layout = QVBoxLayout(self)

        heading = QLabel(f"{image.name} · {image.width} × {image.height}")
        heading.setObjectName("sectionTitle")
        heading.setWordWrap(True)
        layout.addWidget(heading)

        preview = QLabel()
        preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview.setMinimumSize(560, 380)
        preview.setPixmap(
            QPixmap.fromImage(image.image).scaled(
                850,
                510,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )
        layout.addWidget(preview, 1)

        if direct_vision:
            notice_text = (
                f"确认后会把这张图片直接传给 {provider_label} 做视觉理解。"
                "原图只用于这次请求，不会写入聊天资料库、日志或图片资料夹；"
                "聊天记录只保留文字标记。请先确认画面中没有不想上传的敏感内容。"
            )
            confirm_text = "确认，发送图片并分析"
        else:
            notice_text = (
                f"目前的 {provider_label} 模型未启用图片输入。确认后会先在本机执行 OCR，"
                "只把遮蔽敏感值后的文字送出；原图不会上传或保存。"
            )
            confirm_text = "确认，以本机 OCR 分析"
        notice = QLabel(notice_text)
        notice.setWordWrap(True)
        layout.addWidget(notice)

        self.focus_input = QLineEdit()
        self.focus_input.setPlaceholderText("选填：希望 AI 看什么？例如『帮我解释这个图表』")
        self.focus_input.setText(initial_focus)
        layout.addWidget(self.focus_input)

        buttons = QDialogButtonBox()
        cancel = buttons.addButton("取消并丢弃", QDialogButtonBox.ButtonRole.RejectRole)
        confirm = buttons.addButton(confirm_text, QDialogButtonBox.ButtonRole.AcceptRole)
        confirm.setObjectName("primaryButton")
        cancel.clicked.connect(self.reject)
        confirm.clicked.connect(self.accept)
        layout.addWidget(buttons)

    def focus_request(self) -> str:
        return self.focus_input.text().strip()
