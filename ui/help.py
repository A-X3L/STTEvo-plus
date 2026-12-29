from __future__ import annotations

import sys

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from config import get_msg, hud_bridge
from ui.activity_state import build_accent_tokens


def _apply_dark_titlebar(hwnd: int) -> None:
    if sys.platform != "win32" or not hwnd:
        return
    try:
        from ctypes import byref, c_int, sizeof, windll

        windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, byref(c_int(1)), sizeof(c_int))
    except Exception:
        pass


def build_help_html(accent: QColor | None = None) -> str:
    tokens = build_accent_tokens(accent)
    body = get_msg("help_body")
    return (
        "<html><head><style>"
        "body { font-family: 'Segoe UI', sans-serif; color: #e2e8f0; line-height: 1.55; }"
        f"h3 {{ color: {tokens['accent']}; margin-top: 14px; margin-bottom: 6px; }}"
        f"b {{ color: {tokens['highlight']}; }}"
        f"a {{ color: {tokens['highlight']}; text-decoration: underline; font-weight: 600; }}"
        "ol, ul { margin-top: 4px; padding-left: 20px; }"
        "li { margin-bottom: 6px; }"
        "</style></head><body>"
        f"{body}"
        "</body></html>"
    )


class HelpPanel(QWidget):
    """Panneau d'aide bilingue avec liens directs Google AI Studio, Groq & BYOK."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self._browser = QTextBrowser()
        self._browser.setOpenExternalLinks(True)
        self._browser.setStyleSheet(
            """
            QTextBrowser {
                background-color: #161b22;
                color: #e2e8f0;
                border: 1px solid #30363d;
                border-radius: 8px;
                padding: 14px;
                font-size: 13px;
            }
            """
        )
        self._browser.setHtml(build_help_html())
        layout.addWidget(self._browser)

    def refresh_language(self) -> None:
        self._browser.setHtml(build_help_html())


class HelpWindow(QDialog):
    """Fenêtre d'aide autonome (repli compatible si ouverte séparément)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(get_msg("help_title"))
        self.resize(640, 520)
        self.setCursor(Qt.CursorShape.ArrowCursor)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        self._panel = HelpPanel(self)
        layout.addWidget(self._panel)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        close_btn = QPushButton("OK")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

        self._applying_theme = False
        self._last_stylesheet = ""
        self._apply_stylesheet()
        hud_bridge.config_updated.connect(self.refresh_language)

    def _apply_stylesheet(self) -> None:
        tokens = build_accent_tokens()
        qss = f"""
            QDialog {{
                background-color: #1f1f1f;
                color: #e2e8f0;
            }}
            QPushButton {{
                background-color: {tokens['accent']};
                color: {tokens['contrast_fg']};
                border: none;
                border-radius: 7px;
                padding: 8px 20px;
                font-weight: 700;
            }}
            QPushButton:hover {{
                background-color: {tokens['highlight']};
            }}
            QPushButton:pressed {{
                background-color: {tokens['pressed']};
                padding-top: 9px;
                padding-bottom: 7px;
            }}
            """
        if qss != self._last_stylesheet:
            self._last_stylesheet = qss
            self.setStyleSheet(qss)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        _apply_dark_titlebar(int(self.winId()))
        self.refresh_language()

    def changeEvent(self, event: QEvent) -> None:
        theme_evt = getattr(QEvent.Type, "ThemeChange", None)
        if event.type() == QEvent.Type.ApplicationPaletteChange or (
            theme_evt is not None and event.type() == theme_evt
        ):
            self.refresh_language()
        super().changeEvent(event)

    def refresh_language(self) -> None:
        if self._applying_theme:
            return
        self._applying_theme = True
        try:
            self.setWindowTitle(get_msg("help_title"))
            self._apply_stylesheet()
            self._panel.refresh_language()
        finally:
            self._applying_theme = False
