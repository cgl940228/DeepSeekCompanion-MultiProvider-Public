from __future__ import annotations

import html

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTextEdit,
    QVBoxLayout,
)


class AutoDiscussionDialog(QDialog):
    login_requested = Signal()
    start_requested = Signal(str, str, int)

    def __init__(self, assistant_name: str = "AI 伙伴", user_name: str = "使用者", parent: object | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{assistant_name} × Codex 自动讨论")
        self.resize(620, 430)
        self.setModal(False)

        layout = QVBoxLayout(self)
        title = QLabel(f"让{assistant_name}和 Codex 轮流讨论")
        title.setObjectName("sectionTitle")
        layout.addWidget(title)
        note = QLabel(
            "默认 3 轮。Codex 使用独立、临时且只读的对话，不会进入目前这条 Codex 任务，"
            "也不能修改电脑或文件。"
        )
        note.setWordWrap(True)
        layout.addWidget(note)

        layout.addWidget(QLabel("讨论主题"))
        self.topic = QTextEdit()
        self.topic.setPlaceholderText(f"例如：帮{user_name}讨论一套不会打扰工作的桌面整理方式")
        self.topic.setMaximumHeight(130)
        layout.addWidget(self.topic)

        options = QHBoxLayout()
        options.addWidget(QLabel("方式"))
        self.mode = QComboBox()
        self.mode.addItem("脑力激荡", "brainstorm")
        self.mode.addItem("分析问题", "analysis")
        self.mode.addItem("不同意见", "debate")
        self.mode.addItem("轻松聊天", "casual")
        options.addWidget(self.mode, 1)
        options.addWidget(QLabel("回合"))
        self.rounds = QSpinBox()
        self.rounds.setRange(1, 10)
        self.rounds.setValue(3)
        self.rounds.setToolTip(f"每回合包含{assistant_name}一次、Codex 一次")
        options.addWidget(self.rounds)
        layout.addLayout(options)

        self.account_status = QLabel("正在检查 Codex 登录状态…")
        self.account_status.setWordWrap(True)
        self.account_status.setOpenExternalLinks(True)
        layout.addWidget(self.account_status)

        self.code_row = QHBoxLayout()
        self.login_code = QLineEdit()
        self.login_code.setReadOnly(True)
        self.login_code.setPlaceholderText("一次性登入代码")
        self.copy_code_button = QPushButton("复制代码")
        self.copy_code_button.clicked.connect(
            lambda: QApplication.clipboard().setText(self.login_code.text())
        )
        self.code_row.addWidget(self.login_code, 1)
        self.code_row.addWidget(self.copy_code_button)
        layout.addLayout(self.code_row)
        self.login_code.hide()
        self.copy_code_button.hide()

        buttons = QHBoxLayout()
        self.login_button = QPushButton("登入 Codex")
        self.login_button.setEnabled(False)
        self.login_button.clicked.connect(self.login_requested.emit)
        self.cancel_button = QPushButton("取消")
        self.cancel_button.clicked.connect(self.reject)
        self.start_button = QPushButton("开始 3 轮讨论")
        self.start_button.setObjectName("primaryButton")
        self.start_button.setEnabled(False)
        self.start_button.clicked.connect(self._start)
        self.rounds.valueChanged.connect(
            lambda value: self.start_button.setText(f"开始 {value} 轮讨论")
        )
        buttons.addWidget(self.login_button)
        buttons.addStretch()
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.start_button)
        layout.addLayout(buttons)

    def set_account_state(self, ready: bool, message: str) -> None:
        self.account_status.setText(html.escape(message))
        self.login_button.setEnabled(not ready)
        self.start_button.setEnabled(ready)
        if ready:
            self.login_code.hide()
            self.copy_code_button.hide()

    def set_checking(self, message: str) -> None:
        self.account_status.setText(html.escape(message))
        self.login_button.setEnabled(False)
        self.start_button.setEnabled(False)
        self.login_code.hide()
        self.copy_code_button.hide()

    def set_login_info(self, url: str, user_code: str) -> None:
        safe_url = html.escape(url, quote=True)
        self.account_status.setText(
            f'已在浏览器开启官方登录页。请贴上或输入下方一次性代码；完成后回到这里等待。'
            f'若页面没有开启，可<a href="{safe_url}">点此登入</a>。'
        )
        self.login_code.setText(user_code)
        self.login_code.show()
        self.copy_code_button.show()
        self.login_code.selectAll()
        self.login_button.setEnabled(False)
        self.start_button.setEnabled(False)

    def _start(self) -> None:
        topic = self.topic.toPlainText().strip()
        if not topic:
            self.account_status.setText("请先输入讨论主题。")
            return
        self.start_requested.emit(topic, str(self.mode.currentData()), int(self.rounds.value()))
