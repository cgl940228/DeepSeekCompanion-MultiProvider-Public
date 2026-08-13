from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QVBoxLayout,
)

from app.services.file_service import FileContent


class FilePreviewDialog(QDialog):
    def __init__(self, content: FileContent, parent=None) -> None:
        super().__init__(parent)
        self.content = content
        self.setWindowTitle("确认交给 AI 的文件文字")
        self.resize(760, 620)
        layout = QVBoxLayout(self)

        summary = QLabel(
            f"文件：{content.name}\n"
            f"大小：{content.size_bytes / 1024:.1f} KB　提取文字：{content.extracted_chars:,} 字符"
        )
        summary.setWordWrap(True)
        layout.addWidget(summary)

        notice = QLabel(
            "请先检查预览。按“确认发送”后，下列文字会发送给 DeepSeek，并作为使用者消息保存在目前对话；"
            "原文件不会被修改或复制。"
        )
        notice.setWordWrap(True)
        notice.setStyleSheet("color: #8A5A2B; padding: 8px 0;")
        layout.addWidget(notice)

        if content.redacted:
            redacted = QLabel("已在本机自动遮蔽常见密钥、令牌、密码、电子邮件与可能的卡号。")
            redacted.setWordWrap(True)
            layout.addWidget(redacted)
        if content.truncated:
            truncated = QLabel("文件超过发送上限，只会发送前段内容。")
            truncated.setWordWrap(True)
            layout.addWidget(truncated)

        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setPlainText(content.preview())
        layout.addWidget(self.preview, 1)

        form = QFormLayout()
        self.focus = QLineEdit()
        self.focus.setPlaceholderText("例如：帮我摘要、检查错误、整理待办（可留空）")
        form.addRow("希望 AI 做什么", self.focus)
        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        ok.setText("确认发送")
        ok.setObjectName("primaryButton")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def focus_request(self) -> str:
        return self.focus.text().strip()
