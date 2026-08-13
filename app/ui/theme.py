"""Centralized visual tokens and Qt styles for DeepSeek Companion."""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtGui import QFont, QFontDatabase


OCEAN = {
    "background": "#0A1A2F",
    "surface": "#0D1F33",
    "surface_alt": "#102842",
    "text": "#E8F0F8",
    "muted": "#A0B8CC",
    "border": "#2A6B8A",
    "button_start": "#2A6B8A",
    "button_end": "#1B3B5C",
    "coral": "#FF8C5A",
    "user_bubble": "#234E69",
    "user_text": "#F1F7FB",
    "user_border": "#8A5A4A",
    "assistant_bubble": "rgba(30, 60, 90, 0.70)",
}

FONTS = {
    "ui": '"Noto Sans SC", "Microsoft YaHei UI", "Segoe UI"',
    "chat": '"Noto Serif SC", "Microsoft YaHei", serif',
    "mono": '"Consolas", "Cascadia Mono", monospace',
}


def companion_ui_font(point_size: int) -> QFont:
    """Return an explicit base font instead of inheriting Qt's Sans Serif."""
    font = QFont("Noto Sans SC")
    font.setPointSize(point_size)
    return font


def load_companion_fonts() -> list[str]:
    """Register installed CJK fonts explicitly for reliable frozen-app rendering."""
    fonts_dir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    candidates = (
        "NotoSansSC-VF.ttf",
        "NotoSerifSC-VF.ttf",
        "NotoSansTC-VF.ttf",
        "NotoSerifTC-VF.ttf",
        "msyh.ttc",
        "msjh.ttc",
    )
    loaded: list[str] = []
    for filename in candidates:
        path = fonts_dir / filename
        if path.is_file() and QFontDatabase.addApplicationFont(str(path)) >= 0:
            loaded.append(filename)
    return loaded


OCEAN_STYLE = f"""
QWidget {{
  background-color: {OCEAN['background']};
  color: {OCEAN['text']};
  font-family: {FONTS['ui']};
}}
QMainWindow, QStackedWidget {{ background-color: {OCEAN['background']}; }}
QWidget#chatSidebar {{
  background-color: #0C2036;
  border-right: 1px solid rgba(255, 255, 255, 0.08);
}}
QWidget#chatMain {{ background-color: {OCEAN['background']}; }}
QToolTip {{
  background-color: #132C46; color: {OCEAN['text']};
  border: 1px solid {OCEAN['border']}; padding: 6px; border-radius: 6px;
}}
QListWidget, QTableWidget, QTextEdit, QTextBrowser, QLineEdit,
QSpinBox, QDoubleSpinBox, QTimeEdit, QDateTimeEdit, QComboBox {{
  background-color: {OCEAN['surface']};
  color: {OCEAN['text']};
  border: 1px solid {OCEAN['border']};
  border-radius: 9px;
  padding: 7px;
  selection-background-color: #214E6A;
  selection-color: {OCEAN['text']};
}}
QTextBrowser#chatHistory {{
  background-color: transparent;
  border: 1px solid rgba(255, 255, 255, 0.08);
  border-radius: 12px;
  padding: 2px;
  font-family: {FONTS['chat']};
}}
QTextEdit#messageInput {{
  background-color: {OCEAN['surface']};
  border: 1px solid {OCEAN['border']};
  border-radius: 12px;
  padding: 12px 14px;
  font-family: {FONTS['chat']};
  font-size: 15px;
}}
QLineEdit:focus, QTextEdit:focus, QComboBox:focus,
QSpinBox:focus, QDoubleSpinBox:focus, QTimeEdit:focus, QDateTimeEdit:focus {{
  border: 2px solid #3D86A7;
}}
QPushButton {{
  background-color: {OCEAN['surface_alt']};
  color: {OCEAN['text']};
  border: 1px solid rgba(160, 184, 204, 0.38);
  padding: 8px 14px;
  border-radius: 9px;
  font-weight: 500;
}}
QPushButton:hover {{
  background-color: {OCEAN['coral']};
  border-color: {OCEAN['coral']};
  color: #FFFFFF;
}}
QPushButton:pressed {{ background-color: #D96F42; }}
QPushButton:disabled {{
  background-color: #11263B; color: #61798D; border-color: #21384D;
}}
QPushButton#primaryButton {{
  background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
    stop:0 {OCEAN['button_start']}, stop:1 {OCEAN['button_end']});
  border: 1px solid #3B7897;
  color: #FFFFFF;
  font-weight: 600;
}}
QPushButton#primaryButton:hover {{
  background: {OCEAN['coral']}; border-color: #FFAA82;
}}
QLabel#sectionTitle {{
  color: {OCEAN['text']}; font-size: 20px; font-weight: 700; padding: 7px 0;
}}
QLabel#statusText {{ color: {OCEAN['muted']}; }}
QListWidget#conversationList {{
  background-color: transparent; border: 0; padding: 2px;
}}
QListWidget#conversationList::item {{
  padding: 11px 10px; margin: 2px 0; border-radius: 8px;
}}
QListWidget#conversationList::item:hover {{ background-color: #15334E; }}
QListWidget#conversationList::item:selected {{
  background-color: #1D4965; color: {OCEAN['text']};
}}
QListWidget#nav {{
  background-color: #071525;
  color: {OCEAN['muted']};
  border: 0;
  border-right: 1px solid rgba(255, 255, 255, 0.08);
  border-radius: 0;
  padding: 12px 8px;
}}
QListWidget#nav::item {{ padding: 13px 12px; margin: 3px 2px; border-radius: 9px; }}
QListWidget#nav::item:hover {{ background-color: #102C45; color: {OCEAN['text']}; }}
QListWidget#nav::item:selected {{
  background-color: #1B4967; color: {OCEAN['text']}; font-weight: 600;
}}
QTabWidget::pane {{
  background-color: {OCEAN['surface']}; border: 1px solid #244963; border-radius: 9px; top: -1px;
}}
QTabBar::tab {{
  background-color: #102842; color: {OCEAN['muted']};
  border: 1px solid #244963; padding: 9px 16px;
  margin-right: 3px; border-top-left-radius: 8px; border-top-right-radius: 8px;
}}
QTabBar::tab:hover {{ background-color: #173A55; color: {OCEAN['text']}; }}
QTabBar::tab:selected {{
  background-color: {OCEAN['surface']}; color: #75BCE0; font-weight: 600;
  border-bottom-color: {OCEAN['surface']};
}}
QHeaderView::section {{
  background-color: #12314A; color: {OCEAN['text']};
  padding: 8px; border: 0; border-right: 1px solid #244963; font-weight: 600;
}}
QTableWidget {{ gridline-color: #1B3B55; alternate-background-color: #0F253B; }}
QCheckBox {{ spacing: 7px; background: transparent; color: {OCEAN['text']}; }}
QCheckBox::indicator {{ width: 17px; height: 17px; }}
QScrollBar:vertical {{ background: #0B1D31; width: 11px; margin: 2px; border-radius: 5px; }}
QScrollBar::handle:vertical {{ background: #28556F; min-height: 28px; border-radius: 5px; }}
QScrollBar::handle:vertical:hover {{ background: {OCEAN['coral']}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QMenu {{ background-color: #10263B; border: 1px solid {OCEAN['border']}; padding: 6px; }}
QMenu::item {{ padding: 8px 24px 8px 12px; border-radius: 6px; }}
QMenu::item:selected {{ background-color: {OCEAN['coral']}; color: #FFFFFF; }}
QStatusBar {{
  background-color: #071525; color: {OCEAN['muted']};
  border-top: 1px solid rgba(255, 255, 255, 0.08);
}}
QSplitter::handle {{ background-color: rgba(255, 255, 255, 0.06); width: 1px; }}
"""
