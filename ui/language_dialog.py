from __future__ import annotations

import sys

from PyQt6.QtCore import QEvent, QSize, Qt
from PyQt6.QtGui import QIcon, QPixmap
from PyQt6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from config import (
    add_custom_language,
    get_all_target_languages,
    get_config,
    get_msg,
    hud_bridge,
    set_config,
)
from core.flags import ensure_flag_async, get_flag_path
from ui.activity_state import build_accent_tokens


def _apply_dark_titlebar(hwnd: int) -> None:
    if sys.platform != "win32" or not hwnd:
        return
    try:
        from ctypes import byref, c_int, sizeof, windll

        windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, byref(c_int(1)), sizeof(c_int))
    except Exception:
        pass


class CustomPromptDialog(QDialog):
    """Fenêtre modale dédiée à l'édition du prompt système personnalisé."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(get_msg("custom_prompt_title"))
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setMinimumSize(500, 320)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self._last_stylesheet = ""
        self._applying_stylesheet = False
        self._apply_stylesheet()

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 16)
        root.setSpacing(10)

        self._lbl_hint = QLabel(get_msg("custom_prompt_hint"), self)
        self._lbl_hint.setWordWrap(True)
        root.addWidget(self._lbl_hint)

        self._edt_prompt = QPlainTextEdit(self)
        self._edt_prompt.setPlaceholderText(get_msg("custom_prompt_placeholder"))
        self._edt_prompt.setPlainText(str(get_config("CUSTOM_LLM_PROMPT", "") or ""))
        root.addWidget(self._edt_prompt, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self._btn_cancel = QPushButton(get_msg("btn_cancel"), self)
        self._btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_cancel.clicked.connect(self.reject)
        btn_row.addWidget(self._btn_cancel)

        self._btn_save = QPushButton(get_msg("btn_save"), self)
        self._btn_save.setObjectName("PrimaryBtn")
        self._btn_save.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_save.clicked.connect(self._on_save)
        btn_row.addWidget(self._btn_save)
        root.addLayout(btn_row)

    def _apply_stylesheet(self) -> None:
        if self._applying_stylesheet:
            return
        self._applying_stylesheet = True
        try:
            tokens = build_accent_tokens()
            qss = f"""
            QDialog {{
                background-color: #1f1f1f;
                color: #f1f5f9;
                border: 1px solid #334155;
            }}
            QLabel {{
                color: #cbd5e1;
                font-size: 13px;
            }}
            QPlainTextEdit {{
                background-color: #0f172a;
                color: #f8fafc;
                border: 1px solid #334155;
                border-radius: 8px;
                padding: 10px;
                font-size: 13px;
            }}
            QPlainTextEdit:focus {{
                border-color: {tokens['accent']};
            }}
            QPushButton {{
                background-color: #1e293b;
                color: #f8fafc;
                border: 1px solid #334155;
                border-radius: 7px;
                padding: 7px 16px;
                font-size: 12px;
                font-weight: 600;
            }}
            QPushButton:hover {{
                border-color: {tokens['accent']};
                background-color: #263244;
            }}
            QPushButton:pressed {{
                background-color: #0f172a;
                padding-top: 8px;
                padding-bottom: 6px;
            }}
            QPushButton#PrimaryBtn {{
                background-color: {tokens['accent']};
                color: {tokens['contrast_fg']};
                border: none;
            }}
            QPushButton#PrimaryBtn:hover {{
                background-color: {tokens['highlight']};
            }}
            QPushButton#PrimaryBtn:pressed {{
                background-color: {tokens['pressed']};
            }}
            """
            if qss != self._last_stylesheet:
                self._last_stylesheet = qss
                self.setStyleSheet(qss)
        finally:
            self._applying_stylesheet = False

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        _apply_dark_titlebar(int(self.winId()))
        self._apply_stylesheet()

    def _on_save(self) -> None:
        set_config("CUSTOM_LLM_PROMPT", self._edt_prompt.toPlainText().strip(), save=True, notify=False)
        self.accept()


class LanguageDialog(QDialog):
    """Sélecteur rapide de langue cible avec drapeaux en cache et ajout par code."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(get_msg("lang_dialog_title"))
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setMinimumWidth(540)
        self.setMaximumHeight(640)
        self.setCursor(Qt.CursorShape.ArrowCursor)

        self._buttons: dict[str, QPushButton] = {}
        self._style_radios: dict[str, QRadioButton] = {}
        self._applying_stylesheet = False
        self._last_stylesheet = ""
        self._apply_stylesheet()
        self._build_ui()
        hud_bridge.flag_loaded.connect(self._on_flag_loaded)
        hud_bridge.config_updated.connect(self._on_config_updated)

    def _on_config_updated(self) -> None:
        self._apply_stylesheet()
        self._refresh_texts()

    def _apply_stylesheet(self) -> None:
        if self._applying_stylesheet:
            return
        self._applying_stylesheet = True
        try:
            tokens = build_accent_tokens()
            qss = f"""
            QDialog {{
                background-color: #1f1f1f;
                color: #f1f5f9;
                border: 1px solid #334155;
            }}
            QLabel {{
                color: #cbd5e1;
                font-size: 13px;
            }}
            QScrollArea {{
                border: none;
                background-color: transparent;
            }}
            QWidget#GridContainer {{
                background-color: #1f1f1f;
            }}
            QLineEdit {{
                background-color: #0f172a;
                color: #f8fafc;
                border: 1px solid #334155;
                border-radius: 7px;
                padding: 6px 10px;
                font-size: 12px;
            }}
            QLineEdit:focus {{
                border-color: {tokens['accent']};
            }}
            QPushButton {{
                background-color: #161b22;
                color: #f8fafc;
                border: 1px solid #293548;
                border-radius: 8px;
                padding: 8px 10px;
                text-align: left;
                font-size: 12px;
                font-weight: 600;
            }}
            QPushButton:hover {{
                border-color: {tokens['accent']};
                background-color: #1e293b;
            }}
            QPushButton:pressed {{
                background-color: #0f172a;
                padding-top: 9px;
                padding-bottom: 7px;
            }}
            QPushButton[active="true"] {{
                border: 1.5px solid {tokens['accent']};
                background-color: {tokens['soft_bg']};
                color: {tokens['highlight']};
            }}
            QPushButton#AddLangBtn {{
                background-color: {tokens['accent']};
                color: {tokens['contrast_fg']};
                border: none;
                text-align: center;
                padding: 7px 14px;
            }}
            QPushButton#AddLangBtn:hover {{
                background-color: {tokens['highlight']};
            }}
            QPushButton#AddLangBtn:pressed {{
                background-color: {tokens['pressed']};
            }}
            QPushButton#EditPromptBtn {{
                text-align: center;
                padding: 5px 12px;
                border-radius: 6px;
            }}
            QGroupBox {{
                border: 1px solid #2e3440;
                border-radius: 8px;
                margin-top: 8px;
                padding: 12px 10px 10px 10px;
                font-size: 12px;
                font-weight: 600;
                color: {tokens['highlight']};
            }}
            QGroupBox::title {{
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 5px;
            }}
            QRadioButton {{
                color: #e2e8f0;
                spacing: 7px;
                padding: 2px 6px;
                font-size: 12px;
            }}
            QRadioButton::indicator {{
                width: 14px;
                height: 14px;
                border-radius: 7px;
                border: 2px solid #475569;
                background-color: #0f172a;
            }}
            QRadioButton::indicator:checked {{
                border: 4px solid {tokens['accent']};
                background-color: {tokens['highlight']};
            }}
            """
            if qss != self._last_stylesheet:
                self._last_stylesheet = qss
                self.setStyleSheet(qss)
        finally:
            self._applying_stylesheet = False

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        _apply_dark_titlebar(int(self.winId()))
        self._apply_stylesheet()

    def changeEvent(self, event: QEvent) -> None:
        theme_evt = getattr(QEvent.Type, "ThemeChange", None)
        if event.type() == QEvent.Type.ApplicationPaletteChange or (
            theme_evt is not None and event.type() == theme_evt
        ):
            self._apply_stylesheet()
        super().changeEvent(event)

    def enterEvent(self, event: QEvent) -> None:
        self.setCursor(Qt.CursorShape.ArrowCursor)
        super().enterEvent(event)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 16)
        root.setSpacing(10)

        self._lbl_hint = QLabel(get_msg("lang_dialog_hint"))
        root.addWidget(self._lbl_hint)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        self._grid_container = QWidget()
        self._grid_container.setObjectName("GridContainer")
        self._grid = QGridLayout(self._grid_container)
        self._grid.setSpacing(8)
        scroll.setWidget(self._grid_container)
        root.addWidget(scroll, 1)

        self._populate_language_grid()

        self._style_group_box = QGroupBox(get_msg("lbl_llm_style"), self)
        style_grid = QGridLayout(self._style_group_box)
        style_grid.setContentsMargins(10, 12, 10, 8)
        style_grid.setHorizontalSpacing(16)
        style_grid.setVerticalSpacing(8)
        self._style_group = QButtonGroup(self)
        current_style = str(get_config("LLM_STYLE", "standard")).lower()
        if current_style not in ("standard", "formal", "casual", "custom"):
            current_style = "standard"

        positions = (
            ("standard", "style_standard", 0, 0),
            ("formal", "style_formal", 0, 1),
            ("casual", "style_casual", 1, 0),
        )
        for style_key, msg_key, r, c in positions:
            rad = QRadioButton(get_msg(msg_key), self._style_group_box)
            rad.setCursor(Qt.CursorShape.PointingHandCursor)
            rad.setChecked(style_key == current_style)
            rad.toggled.connect(lambda checked, s=style_key: self._on_style_toggled(s, checked))
            self._style_group.addButton(rad)
            style_grid.addWidget(rad, r, c)
            self._style_radios[style_key] = rad

        custom_cell = QHBoxLayout()
        custom_cell.setContentsMargins(0, 0, 0, 0)
        custom_cell.setSpacing(8)
        rad_custom = QRadioButton(get_msg("style_custom"), self._style_group_box)
        rad_custom.setCursor(Qt.CursorShape.PointingHandCursor)
        rad_custom.setChecked(current_style == "custom")
        rad_custom.toggled.connect(lambda checked: self._on_style_toggled("custom", checked))
        rad_custom.clicked.connect(self._open_custom_prompt_dialog)
        self._style_group.addButton(rad_custom)
        self._style_radios["custom"] = rad_custom

        self._btn_edit_custom = QPushButton(get_msg("btn_edit_custom_prompt"), self._style_group_box)
        self._btn_edit_custom.setObjectName("EditPromptBtn")
        self._btn_edit_custom.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_edit_custom.clicked.connect(self._open_custom_prompt_dialog)
        custom_cell.addWidget(rad_custom)
        custom_cell.addWidget(self._btn_edit_custom)
        custom_cell.addStretch(1)
        style_grid.addLayout(custom_cell, 1, 1)

        root.addWidget(self._style_group_box)

        add_row = QHBoxLayout()
        add_row.setSpacing(8)
        self._edt_custom_code = QLineEdit()
        self._edt_custom_code.setPlaceholderText(get_msg("lang_add_placeholder"))
        self._edt_custom_code.returnPressed.connect(self._on_add_custom_language)
        self._btn_add = QPushButton(get_msg("lang_add_btn"))
        self._btn_add.setObjectName("AddLangBtn")
        self._btn_add.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_add.clicked.connect(self._on_add_custom_language)
        add_row.addWidget(self._edt_custom_code, 1)
        add_row.addWidget(self._btn_add)
        root.addLayout(add_row)

    def _refresh_texts(self) -> None:
        self.setWindowTitle(get_msg("lang_dialog_title"))
        self._lbl_hint.setText(get_msg("lang_dialog_hint"))
        self._style_group_box.setTitle(get_msg("lbl_llm_style"))
        for key, msg_key in (
            ("standard", "style_standard"),
            ("formal", "style_formal"),
            ("casual", "style_casual"),
            ("custom", "style_custom"),
        ):
            if key in self._style_radios:
                self._style_radios[key].setText(get_msg(msg_key))
        self._btn_edit_custom.setText(get_msg("btn_edit_custom_prompt"))
        self._edt_custom_code.setPlaceholderText(get_msg("lang_add_placeholder"))
        self._btn_add.setText(get_msg("lang_add_btn"))
        self._populate_language_grid()

    def _open_custom_prompt_dialog(self) -> None:
        rad = self._style_radios.get("custom")
        if rad is not None and not rad.isChecked():
            rad.setChecked(True)
        set_config("LLM_STYLE", "custom", save=True, notify=False)
        dlg = CustomPromptDialog(self)
        dlg.exec()

    def _populate_language_grid(self) -> None:
        while self._grid.count():
            item = self._grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._buttons.clear()

        ui_lang = str(get_config("UI_LANG", "fr")).lower()
        current_target = str(get_config("TARGET_LANG", "en")).lower()

        for idx, lang in enumerate(get_all_target_languages()):
            code = lang["code"]
            label = lang.get(ui_lang, lang["en"])
            btn = QPushButton(f"  {code.upper()} — {label}")
            btn.setProperty("active", code == current_target)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setIconSize(QSize(22, 16))
            self._apply_flag_icon(btn, code)
            ensure_flag_async(code)
            btn.clicked.connect(lambda checked=False, c=code: self._select_language(c))
            self._buttons[code] = btn
            self._grid.addWidget(btn, idx // 2, idx % 2)

    def _apply_flag_icon(self, btn: QPushButton, code: str) -> None:
        path = get_flag_path(code)
        if path.exists() and path.stat().st_size > 100:
            pix = QPixmap(str(path))
            if not pix.isNull():
                btn.setIcon(QIcon(pix))

    def _on_flag_loaded(self, code: str, path_str: str) -> None:
        btn = self._buttons.get(code.lower())
        if btn is not None:
            pix = QPixmap(path_str)
            if not pix.isNull():
                btn.setIcon(QIcon(pix))

    def _on_add_custom_language(self) -> None:
        raw = self._edt_custom_code.text().strip()
        if not raw:
            return
        entry = add_custom_language(raw)
        if entry is None:
            return
        self._edt_custom_code.clear()
        self._select_language(entry["code"])

    def _on_style_toggled(self, style_key: str, checked: bool) -> None:
        if checked:
            set_config("LLM_STYLE", style_key, save=True, notify=False)

    def _select_language(self, code: str) -> None:
        set_config("TARGET_LANG", code, save=True, notify=False)
        hud_bridge.target_lang_changed.emit(code)
        self.accept()
