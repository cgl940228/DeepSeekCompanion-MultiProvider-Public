from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import Qt, QTime
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateTimeEdit,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from app.database.database import Database


class ScheduleDialog(QDialog):
    def __init__(self, parent: QWidget | None = None, existing: object | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("新增排程")
        form = QFormLayout(self)
        self.name = QLineEdit("溫柔提醒")
        self.kind = QComboBox()
        self.kind.addItem("每天固定時間", "daily")
        self.kind.addItem("指定日期時間", "once")
        self.kind.addItem("每隔幾分鐘", "interval")
        self.daily_time = QTimeEdit(QTime.currentTime().addSecs(60))
        self.daily_time.setDisplayFormat("HH:mm")
        self.once_time = QDateTimeEdit(datetime.now().astimezone().replace(second=0, microsecond=0))
        self.once_time.setCalendarPopup(True)
        self.once_time.setDisplayFormat("yyyy-MM-dd HH:mm")
        self.interval = QSpinBox()
        self.interval.setRange(1, 10080)
        self.interval.setValue(180)
        self.prompt = QLineEdit()
        self.prompt.setPlaceholderText("例如：提醒我休息一下")
        form.addRow("名稱", self.name)
        form.addRow("類型", self.kind)
        form.addRow("每天時間", self.daily_time)
        form.addRow("指定時間", self.once_time)
        form.addRow("間隔（分鐘）", self.interval)
        form.addRow("提醒內容", self.prompt)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.kind.currentIndexChanged.connect(self._toggle)
        if existing is not None:
            self.setWindowTitle("編輯排程")
            self.name.setText(existing["name"])
            self.kind.setCurrentIndex(max(0, self.kind.findData(existing["kind"])))
            if existing["kind"] == "daily":
                self.daily_time.setTime(QTime.fromString(existing["time_value"], "HH:mm"))
            elif existing["kind"] == "once":
                self.once_time.setDateTime(datetime.fromisoformat(existing["time_value"]))
            else:
                self.interval.setValue(int(existing["time_value"]))
            self.prompt.setText(existing["prompt"])
        self._toggle()

    def _toggle(self) -> None:
        kind = self.kind.currentData()
        self.daily_time.setVisible(kind == "daily")
        self.once_time.setVisible(kind == "once")
        self.interval.setVisible(kind == "interval")

    def values(self) -> tuple[str, str, str, str]:
        kind = self.kind.currentData()
        if kind == "daily":
            value = self.daily_time.time().toString("HH:mm")
        elif kind == "once":
            value = self.once_time.dateTime().toPython().astimezone().isoformat(timespec="minutes")
        else:
            value = str(self.interval.value())
        return self.name.text().strip() or "未命名排程", kind, value, self.prompt.text().strip()


class SchedulePage(QWidget):
    def __init__(self, database: Database) -> None:
        super().__init__()
        self.database = database
        layout = QVBoxLayout(self)
        title = QLabel("排程管理")
        title.setObjectName("sectionTitle")
        layout.addWidget(title)
        layout.addWidget(QLabel("每天固定時間、指定日期時間，或依分鐘間隔讓 AI 主動陪伴。"))
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["啟用", "名稱", "類型", "時間/間隔", "提醒內容", "ID"])
        self.table.setColumnHidden(5, True)
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table)
        row = QHBoxLayout()
        add = QPushButton("新增排程")
        edit = QPushButton("編輯")
        toggle = QPushButton("切換啟用")
        delete = QPushButton("刪除")
        add.clicked.connect(self.add)
        edit.clicked.connect(self.edit)
        toggle.clicked.connect(self.toggle)
        delete.clicked.connect(self.delete)
        row.addWidget(add)
        row.addWidget(edit)
        row.addWidget(toggle)
        row.addWidget(delete)
        row.addStretch()
        layout.addLayout(row)
        self.refresh()

    def refresh(self) -> None:
        rows = self.database.schedules()
        self.table.setRowCount(len(rows))
        labels = {"daily": "每天", "once": "單次", "interval": "間隔"}
        for index, item in enumerate(rows):
            values = ["是" if item["enabled"] else "否", item["name"], labels[item["kind"]], item["time_value"], item["prompt"], str(item["id"])]
            for column, value in enumerate(values):
                cell = QTableWidgetItem(value)
                cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(index, column, cell)
        self.table.resizeColumnsToContents()

    def selected_id(self) -> int | None:
        row = self.table.currentRow()
        return int(self.table.item(row, 5).text()) if row >= 0 else None

    def add(self) -> None:
        dialog = ScheduleDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.database.add_schedule(*dialog.values())
            self.refresh()

    def edit(self) -> None:
        schedule_id = self.selected_id()
        if schedule_id is None:
            return
        rows = self.database.query("SELECT * FROM schedules WHERE id=?", (schedule_id,))
        if not rows:
            return
        dialog = ScheduleDialog(self, rows[0])
        if dialog.exec() == QDialog.DialogCode.Accepted:
            name, kind, value, prompt = dialog.values()
            self.database.update_schedule(
                schedule_id,
                name=name,
                kind=kind,
                time_value=value,
                prompt=prompt,
                last_fired_key="",
            )
            self.refresh()

    def toggle(self) -> None:
        schedule_id = self.selected_id()
        if schedule_id is None:
            return
        current = self.table.item(self.table.currentRow(), 0).text() == "是"
        self.database.update_schedule(schedule_id, enabled=int(not current))
        self.refresh()

    def delete(self) -> None:
        schedule_id = self.selected_id()
        if schedule_id is not None and QMessageBox.question(self, "刪除排程", "確定刪除此排程？") == QMessageBox.StandardButton.Yes:
            self.database.delete_schedule(schedule_id)
            self.refresh()
