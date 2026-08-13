from __future__ import annotations

import argparse
import logging
import sys

from PySide6.QtCore import QLockFile, QStandardPaths, QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox

from app.config.settings import DISPLAY_NAME, Settings, app_data_dir
from app.database.database import Database
from app.services.logging_setup import configure_logging
from app.ui.main_window import MainWindow, apply_application_theme
from app.ui.theme import load_companion_fonts


ACTIVATION_SERVER_NAME = "DeepSeekCompanionMultiProvider.ActivateWindow.v1"


def activate_running_instance(timeout_ms: int = 800) -> bool:
    """Ask the already-running tray instance to reveal its main window."""
    socket = QLocalSocket()
    socket.connectToServer(ACTIVATION_SERVER_NAME)
    if not socket.waitForConnected(timeout_ms):
        return False
    socket.write(b"show")
    socket.flush()
    socket.waitForBytesWritten(timeout_ms)
    socket.disconnectFromServer()
    return True


def handle_activation(server: QLocalServer, window: MainWindow) -> None:
    requested = False
    while server.hasPendingConnections():
        connection = server.nextPendingConnection()
        if connection is None:
            continue
        connection.readAll()
        connection.disconnectFromServer()
        connection.deleteLater()
        requested = True
    if requested:
        window.show_from_tray()


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="DeepSeek Windows 桌面 AI 夥伴")
    parser.add_argument("--minimized", action="store_true", help="啟動後只顯示於系統匣")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv if argv is not None else sys.argv[1:])
    app = QApplication(sys.argv[:1])
    load_companion_fonts()
    app.setApplicationName("DeepSeekCompanionMultiProvider")
    app.setOrganizationName("DeepSeekCompanionMultiProvider")
    app.setQuitOnLastWindowClosed(False)
    lock = QLockFile(str(app_data_dir() / "application.lock"))
    lock.setStaleLockTime(10_000)
    if not lock.tryLock(100):
        if activate_running_instance():
            return 0
        QMessageBox.information(None, DISPLAY_NAME, "程式已在執行中，但暫時無法喚回視窗。")
        return 0
    configure_logging()
    logging.info("程式啟動")
    try:
        settings = Settings()
        apply_application_theme(settings)
        database = Database()
        window = MainWindow(database, settings)
        activation_server = QLocalServer(app)
        QLocalServer.removeServer(ACTIVATION_SERVER_NAME)
        if activation_server.listen(ACTIVATION_SERVER_NAME):
            activation_server.newConnection.connect(lambda: handle_activation(activation_server, window))
        else:
            logging.warning("無法啟動單一實例視窗喚回服務：%s", activation_server.errorString())
        if not args.minimized and not settings.get("proactive.startup_minimize", False):
            # Defer until the event loop starts, then use the same hardened path
            # as tray activation. This guarantees a native visible window.
            QTimer.singleShot(0, window.show_from_tray)
        return app.exec()
    except Exception:
        logging.exception("未處理例外")
        QMessageBox.critical(None, DISPLAY_NAME, "程式發生未預期錯誤，請查看日誌資料夾。")
        return 1
    finally:
        lock.unlock()


if __name__ == "__main__":
    raise SystemExit(main())
