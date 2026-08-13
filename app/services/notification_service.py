from __future__ import annotations

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QStyle, QSystemTrayIcon


class NotificationService:
    def __init__(self, tray: QSystemTrayIcon | None = None) -> None:
        self.tray = tray

    def notify(self, title: str, message: str) -> None:
        if self.tray and self.tray.isSystemTrayAvailable():
            self.tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, 10000)
            return
        # A transient tray icon is a fallback for installations where the main tray
        # icon has not been initialized yet.
        icon = QIcon(QApplication.style().standardIcon(QStyle.StandardPixmap.SP_MessageBoxInformation))
        transient = QSystemTrayIcon(icon)
        transient.show()
        transient.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, 10000)
