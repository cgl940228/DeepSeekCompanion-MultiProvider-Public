from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.database.database import Database


class MemoryDialog(QDialog):
    def __init__(self, content: str = "", keywords: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("記憶")
        form = QFormLayout(self)
        self.content = QTextEdit(content)
        self.content.setMinimumWidth(420)
        self.keywords = QLineEdit(keywords)
        self.keywords.setPlaceholderText("用逗號分隔，例如：咖啡, 飲料")
        form.addRow("內容", self.content)
        form.addRow("關鍵字", self.keywords)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)


class MemoryPage(QWidget):
    def __init__(self, database: Database) -> None:
        super().__init__()
        self.database = database
        layout = QVBoxLayout(self)
        title = QLabel("長期記憶")
        title.setObjectName("sectionTitle")
        layout.addWidget(title)
        layout.addWidget(QLabel("依關鍵字選出與目前訊息相關的記憶，不會每次把全部內容傳給模型。"))
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["啟用", "內容", "關鍵字", "ID"])
        self.table.setColumnHidden(3, True)
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table)
        row = QHBoxLayout()
        for text, callback in (("新增", self.add), ("編輯", self.edit), ("切換啟用", self.toggle), ("刪除", self.delete)):
            button = QPushButton(text)
            button.clicked.connect(callback)
            row.addWidget(button)
        row.addStretch()
        layout.addLayout(row)
        self.refresh()

    def refresh(self) -> None:
        rows = self.database.memories()
        self.table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            for column, value in enumerate(("是" if row["enabled"] else "否", row["content"], row["keywords"], str(row["id"]))):
                self.table.setItem(index, column, QTableWidgetItem(value))
        self.table.resizeColumnsToContents()

    def selected(self) -> tuple[int, int] | None:
        row = self.table.currentRow()
        return (row, int(self.table.item(row, 3).text())) if row >= 0 else None

    def add(self) -> None:
        dialog = MemoryDialog(parent=self)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.content.toPlainText().strip():
            self.database.add_memory(dialog.content.toPlainText().strip(), dialog.keywords.text().strip())
            self.refresh()

    def edit(self) -> None:
        selected = self.selected()
        if not selected:
            return
        row, memory_id = selected
        dialog = MemoryDialog(self.table.item(row, 1).text(), self.table.item(row, 2).text(), self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            enabled = self.table.item(row, 0).text() == "是"
            self.database.update_memory(memory_id, dialog.content.toPlainText().strip(), dialog.keywords.text().strip(), enabled)
            self.refresh()

    def toggle(self) -> None:
        selected = self.selected()
        if selected:
            row, memory_id = selected
            current = self.table.item(row, 0).text() == "是"
            self.database.update_memory(memory_id, self.table.item(row, 1).text(), self.table.item(row, 2).text(), not current)
            self.refresh()

    def delete(self) -> None:
        selected = self.selected()
        if selected and QMessageBox.question(self, "刪除記憶", "確定刪除此記憶？") == QMessageBox.StandardButton.Yes:
            self.database.delete_memory(selected[1])
            self.refresh()
