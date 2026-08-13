from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QLineEdit,
    QVBoxLayout,
)


class ScreenPreviewDialog(QDialog):
    def __init__(
        self,
        screenshot: QPixmap,
        application: str,
        title: str,
        provider_label: str,
        direct_vision: bool,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("讓 AI 看看 · 截圖確認")
        self.setModal(True)
        self.resize(1040, 760)
        layout = QVBoxLayout(self)

        source = application + (f" — {title}" if title else "")
        heading = QLabel(f"將分析滑鼠所在螢幕 · 前景視窗：{source or '未知'}")
        heading.setObjectName("sectionTitle")
        heading.setWordWrap(True)
        layout.addWidget(heading)

        preview = QLabel()
        preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        preview.setMinimumSize(640, 400)
        preview.setPixmap(
            screenshot.scaled(
                980,
                590,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )
        layout.addWidget(preview, 1)

        if direct_vision:
            notice_text = (
                f"确认后会把截图直接传给 {provider_label} 做视觉理解。截图不会写入磁盘或聊天资料库，"
                "但原始画面会离开本机；请先确认画面中没有不想上传的敏感内容。"
            )
            confirm_text = "确认，发送截图并分析"
        else:
            notice_text = (
                "目前模型未启用图片输入。确认后只在本机提取画面文字；截图不会写入磁盘或上传。"
                "提取文字会先遮蔽常见 API Key、电子邮件与可能的卡号。"
            )
            confirm_text = "确认，以本机 OCR 分析"
        notice = QLabel(notice_text)
        notice.setWordWrap(True)
        layout.addWidget(notice)

        self.focus_input = QLineEdit()
        self.focus_input.setPlaceholderText("選填：希望 AI 特別留意什麼？例如『幫我看看錯誤訊息』")
        layout.addWidget(self.focus_input)

        buttons = QDialogButtonBox()
        cancel = buttons.addButton("取消並丟棄", QDialogButtonBox.ButtonRole.RejectRole)
        confirm = buttons.addButton(confirm_text, QDialogButtonBox.ButtonRole.AcceptRole)
        confirm.setObjectName("primaryButton")
        cancel.clicked.connect(self.reject)
        confirm.clicked.connect(self.accept)
        layout.addWidget(buttons)

    def focus_request(self) -> str:
        return self.focus_input.text().strip()
