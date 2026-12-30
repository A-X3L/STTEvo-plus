from __future__ import annotations

import sys
import threading
from typing import Any

from PyQt6.QtCore import QEvent, QPointF, Qt, QTimer
from PyQt6.QtGui import QColor, QCursor, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from config import (
    ASSETS_DIR,
    DEFAULT_GROQ_LLM_MODEL,
    DEFAULT_GROQ_STT_MODEL,
    GROQ_LLM_MODELS,
    GROQ_STT_MODELS,
    SOUND_EVENT_KEYS,
    get_all_config,
    get_all_target_languages,
    get_config,
    get_msg,
    hud_bridge,
    normalize_groq_llm_model,
    normalize_groq_stt_model,
    reset_config,
    set_config,
    update_config,
)
from core.audio import get_windows_mic_volume, list_input_devices, set_windows_mic_volume
from core.byok_speech import test_byok_connection, test_gemini_connection
from core.groq_speech import test_groq_connection
from core.inputs import GlobalInputManager, format_gamepad_display, format_hotkey_display
from core.text_processing import (
    ensure_moderation_base_async,
    flatten_filter_rules,
    load_filters,
    load_moderation_base_terms,
    load_personal_dictionary,
    save_filters,
    save_personal_dictionary,
    unflatten_filter_rules,
)
from ui.activity_state import COLOR_ACCENT_DEFAULT, build_accent_tokens, read_windows_accent_color
from ui.help import HelpPanel


def _apply_dark_titlebar(hwnd: int) -> None:
    if sys.platform != "win32" or not hwnd:
        return
    try:
        from ctypes import byref, c_int, sizeof, windll

        windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, byref(c_int(1)), sizeof(c_int))
    except Exception:
        pass


_WIN32_CURSOR_IDS = {
    Qt.CursorShape.ArrowCursor: 32512,
    Qt.CursorShape.IBeamCursor: 32513,
    Qt.CursorShape.WaitCursor: 32514,
    Qt.CursorShape.CrossCursor: 32515,
    Qt.CursorShape.UpArrowCursor: 32516,
    Qt.CursorShape.SizeVerCursor: 32645,
    Qt.CursorShape.SizeHorCursor: 32644,
    Qt.CursorShape.SizeFDiagCursor: 32642,
    Qt.CursorShape.SizeBDiagCursor: 32643,
    Qt.CursorShape.SizeAllCursor: 32646,
    Qt.CursorShape.SplitVCursor: 32645,
    Qt.CursorShape.SplitHCursor: 32644,
    Qt.CursorShape.PointingHandCursor: 32649,
    Qt.CursorShape.ForbiddenCursor: 32648,
    Qt.CursorShape.OpenHandCursor: 32649,
    Qt.CursorShape.ClosedHandCursor: 32649,
}


def _load_win32_cursor(shape: Qt.CursorShape) -> int:
    """Charge le curseur système Windows correspondant à une forme Qt (0 si indisponible)."""
    if sys.platform != "win32":
        return 0
    try:
        import ctypes

        cursor_id = _WIN32_CURSOR_IDS.get(shape, 32512)
        user32 = ctypes.windll.user32
        user32.LoadCursorW.restype = ctypes.c_void_p
        user32.LoadCursorW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        handle = user32.LoadCursorW(None, ctypes.c_void_p(cursor_id))
        return int(handle or 0)
    except Exception:
        return 0


def _create_globe_pixmap(size_px: int = 16, accent_hex: str | None = None) -> QPixmap:
    pix = QPixmap(size_px, size_px)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    col_hex = accent_hex or build_accent_tokens()["highlight"]
    pen = QPen(QColor(col_hex), 1.35)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    m = 1.5
    d = size_px - 2 * m
    p.drawEllipse(int(m), int(m), int(d), int(d))
    p.drawEllipse(int(m + d * 0.25), int(m), int(d * 0.5), int(d))
    p.drawLine(QPointF(m, size_px * 0.5), QPointF(size_px - m, size_px * 0.5))
    p.end()
    return pix


class SettingsWindow(QDialog):
    """Entité 2 : L'Atelier de Configuration indépendant, regroupant paramètres et aide."""

    HELP_TAB_INDEX = 6

    def __init__(self, input_manager: GlobalInputManager | None = None, parent=None) -> None:
        super().__init__(parent)
        self._input_manager = input_manager
        self._gamepad_countdown = 0
        self._gamepad_timer = QTimer(self)
        self._gamepad_timer.setInterval(1000)
        self._gamepad_timer.timeout.connect(self._on_gamepad_tick)
        self._custom_accent_hex = COLOR_ACCENT_DEFAULT
        self._applying_theme = False
        self._last_stylesheet = ""

        self._pending_win_vol = int(get_config("MIC_WINDOWS_VOLUME", 100))
        self._mic_vol_timer = QTimer(self)
        self._mic_vol_timer.setSingleShot(True)
        self._mic_vol_timer.setInterval(50)
        self._mic_vol_timer.timeout.connect(self._apply_windows_mic_volume_async)

        self.setMinimumSize(760, 560)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self._apply_stylesheet()
        self._build_ui()
        self._apply_initial_size()
        self.load_from_config()

        hud_bridge.hotkey_captured.connect(self._on_hotkey_captured)
        hud_bridge.gamepad_captured.connect(self._on_gamepad_captured)
        hud_bridge.config_updated.connect(self._on_config_updated)
        hud_bridge.byok_test_finished.connect(self._on_byok_test_finished)
        hud_bridge.gemini_test_finished.connect(self._on_gemini_test_finished)
        hud_bridge.groq_test_finished.connect(self._on_groq_test_finished)
        hud_bridge.mic_volume_changed.connect(self._on_external_mic_volume_changed)
        hud_bridge.moderation_base_updated.connect(self._on_moderation_base_updated)

    def _apply_initial_size(self) -> None:
        """Choisit une largeur d'ouverture suffisante sans dépasser l'écran disponible."""
        width = max(920, self.minimumSizeHint().width())
        height = 660
        screen = QApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            width = min(width, max(self.minimumWidth(), available.width()))
            height = min(height, max(self.minimumHeight(), available.height()))
        self.resize(width, height)

    def nativeEvent(self, event_type, message):
        """Réapplique le curseur client après un passage par un bord de redimensionnement natif."""
        if sys.platform == "win32" and bytes(event_type) == b"windows_generic_MSG":
            try:
                import ctypes
                from ctypes import wintypes

                msg = ctypes.cast(int(message), ctypes.POINTER(wintypes.MSG)).contents
                if msg.message == 0x0020 and (msg.lParam & 0xFFFF) == 1:  # WM_SETCURSOR / HTCLIENT
                    widget = QApplication.widgetAt(QCursor.pos())
                    shape = widget.cursor().shape() if widget is not None else Qt.CursorShape.ArrowCursor
                    handle = _load_win32_cursor(shape)
                    if handle:
                        ctypes.windll.user32.SetCursor(ctypes.c_void_p(handle))
                        return True, 1
            except Exception:
                pass
        return False, 0

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        _apply_dark_titlebar(int(self.winId()))
        self._refresh_theme()
        self.load_from_config()

    def changeEvent(self, event: QEvent) -> None:
        theme_evt = getattr(QEvent.Type, "ThemeChange", None)
        if event.type() == QEvent.Type.ApplicationPaletteChange or (
            theme_evt is not None and event.type() == theme_evt
        ):
            self._refresh_theme()
        super().changeEvent(event)

    def enterEvent(self, event: QEvent) -> None:
        self.setCursor(Qt.CursorShape.ArrowCursor)
        super().enterEvent(event)

    def closeEvent(self, event) -> None:
        self._cancel_any_capture()
        super().closeEvent(event)

    def open_tab(self, index: int) -> None:
        if 0 <= index < self._tabs.count():
            self._tabs.setCurrentIndex(index)

    def open_help_tab(self) -> None:
        self._help_panel.refresh_language()
        self.open_tab(self.HELP_TAB_INDEX)

    def _on_config_updated(self) -> None:
        self._refresh_texts()
        self._refresh_theme()

    def _apply_stylesheet(self) -> None:
        tokens = build_accent_tokens()
        accent = tokens["accent"]
        highlight = tokens["highlight"]
        pressed = tokens["pressed"]
        contrast_fg = tokens["contrast_fg"]
        arrow_down_url = (ASSETS_DIR / "icons" / "arrow_down.svg").resolve().as_posix()
        arrow_up_url = (ASSETS_DIR / "icons" / "arrow_up.svg").resolve().as_posix()
        qss = f"""
            QDialog {{
                background-color: #1f1f1f;
                color: #f1f5f9;
                font-family: "Segoe UI", sans-serif;
            }}
            QTabWidget::pane {{
                border: 1px solid #2e3440;
                background-color: #161b22;
                border-radius: 10px;
                padding: 10px;
            }}
            QTabBar::tab {{
                background-color: #252a34;
                color: #94a3b8;
                border: 1px solid #2e3440;
                border-bottom: none;
                border-top-left-radius: 8px;
                border-top-right-radius: 8px;
                padding: 9px 13px;
                margin-right: 4px;
                font-weight: 600;
            }}
            QTabBar::tab:selected {{
                background-color: #161b22;
                color: {accent};
                border-color: {accent};
            }}
            QGroupBox {{
                border: 1px solid #2e3440;
                border-radius: 8px;
                margin-top: 10px;
                padding: 12px;
                font-weight: 600;
                color: {highlight};
            }}
            QGroupBox::title {{
                subcontrol-origin: margin;
                left: 12px;
                padding: 0 6px;
            }}
            QLabel {{
                color: #cbd5e1;
                font-size: 13px;
            }}
            QLineEdit {{
                background-color: #0f172a;
                color: #f8fafc;
                border: 1px solid #334155;
                border-radius: 6px;
                padding: 6px 10px;
                min-height: 24px;
            }}
            QComboBox {{
                background-color: #0f172a;
                color: #f8fafc;
                border: 1px solid #334155;
                border-radius: 6px;
                padding: 6px 30px 6px 10px;
                min-height: 24px;
            }}
            QComboBox::drop-down {{
                subcontrol-origin: padding;
                subcontrol-position: top right;
                width: 26px;
                background-color: #1e293b;
                border: none;
                border-left: 1px solid #334155;
                border-top-right-radius: 6px;
                border-bottom-right-radius: 6px;
            }}
            QComboBox::drop-down:hover {{
                background-color: #2b3a4f;
            }}
            QComboBox::down-arrow {{
                image: url({arrow_down_url});
                width: 12px;
                height: 12px;
            }}
            QSpinBox {{
                background-color: #0f172a;
                color: #f8fafc;
                border: 1px solid #334155;
                border-radius: 6px;
                padding: 5px 28px 5px 10px;
                min-height: 24px;
            }}
            QSpinBox::up-button {{
                subcontrol-origin: border;
                subcontrol-position: top right;
                width: 22px;
                margin: 1px 1px 0px 0px;
                background-color: #1e293b;
                border: none;
                border-left: 1px solid #334155;
                border-bottom: 1px solid #334155;
                border-top-right-radius: 5px;
            }}
            QSpinBox::down-button {{
                subcontrol-origin: border;
                subcontrol-position: bottom right;
                width: 22px;
                margin: 0px 1px 1px 0px;
                background-color: #1e293b;
                border: none;
                border-left: 1px solid #334155;
                border-bottom-right-radius: 5px;
            }}
            QSpinBox::up-button:hover, QSpinBox::down-button:hover {{
                background-color: #2b3a4f;
            }}
            QSpinBox::up-button:pressed, QSpinBox::down-button:pressed {{
                background-color: {accent};
            }}
            QSpinBox::up-arrow {{
                image: url({arrow_up_url});
                width: 10px;
                height: 10px;
            }}
            QSpinBox::down-arrow {{
                image: url({arrow_down_url});
                width: 10px;
                height: 10px;
            }}
            QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{
                border-color: {accent};
            }}
            QScrollArea, QWidget#ScrollContent {{
                background-color: transparent;
                border: none;
            }}
            QTableWidget {{
                background-color: #0f172a;
                color: #f8fafc;
                border: 1px solid #334155;
                border-radius: 6px;
                gridline-color: #1e293b;
            }}
            QTableWidget::item:selected {{
                background-color: {tokens['soft_bg']};
                color: {highlight};
            }}
            QHeaderView::section {{
                background-color: #1e293b;
                color: #e2e8f0;
                border: none;
                border-bottom: 1px solid #334155;
                padding: 6px 8px;
                font-weight: 600;
            }}
            QCheckBox, QRadioButton {{
                color: #e2e8f0;
                spacing: 8px;
                font-size: 13px;
            }}
            QCheckBox::indicator {{
                width: 18px;
                height: 18px;
                border-radius: 4px;
                border: 1px solid #475569;
                background-color: #0f172a;
            }}
            QCheckBox::indicator:checked {{
                background-color: {accent};
                border-color: {accent};
            }}
            QRadioButton::indicator {{
                width: 18px;
                height: 18px;
                border-radius: 4px;
                border: 1px solid #475569;
                background-color: #0f172a;
            }}
            QRadioButton::indicator:checked {{
                background-color: {accent};
                border-color: {accent};
            }}
            QSlider::groove:horizontal {{
                height: 6px;
                background: #0f172a;
                border-radius: 3px;
            }}
            QSlider::sub-page:horizontal {{
                background: {accent};
                border-radius: 3px;
            }}
            QSlider::handle:horizontal {{
                background: {highlight};
                width: 14px;
                height: 14px;
                margin: -4px 0;
                border-radius: 7px;
            }}
            QPushButton {{
                background-color: #1e293b;
                color: #f1f5f9;
                border: 1px solid #334155;
                border-radius: 7px;
                padding: 7px 14px;
                font-weight: 600;
            }}
            QPushButton:hover {{
                border-color: {accent};
                color: {highlight};
                background-color: #263244;
            }}
            QPushButton:pressed {{
                background-color: #0f172a;
                border-color: {highlight};
                padding-top: 8px;
                padding-bottom: 6px;
            }}
            QPushButton#PrimaryBtn {{
                background-color: {accent};
                color: {contrast_fg};
                border: none;
            }}
            QPushButton#PrimaryBtn:hover {{
                background-color: {highlight};
                color: {contrast_fg};
            }}
            QPushButton#PrimaryBtn:pressed {{
                background-color: {pressed};
                padding-top: 8px;
                padding-bottom: 6px;
            }}
            """
        if qss != self._last_stylesheet:
            self._last_stylesheet = qss
            self.setStyleSheet(qss)

    def _build_ui(self) -> None:
        self.setWindowTitle(get_msg("settings_title"))
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(14)

        self._tabs = QTabWidget()
        self._tabs.addTab(self._build_general_tab(), get_msg("tab_general"))
        self._tabs.addTab(self._build_engines_tab(), get_msg("tab_engines"))
        self._tabs.addTab(self._build_audio_tab(), get_msg("tab_audio"))
        self._tabs.addTab(self._build_inputs_tab(), get_msg("tab_inputs"))
        self._tabs.addTab(self._build_dict_mod_tab(), get_msg("tab_dict_mod"))
        self._tabs.addTab(self._build_appearance_tab(), get_msg("tab_appearance"))

        self._help_panel = HelpPanel(self)
        self._tabs.addTab(self._help_panel, get_msg("tab_help"))
        root.addWidget(self._tabs)

        actions = QHBoxLayout()
        self._btn_reset = QPushButton(get_msg("btn_reset"))
        self._btn_reset.clicked.connect(self._on_reset_clicked)
        actions.addWidget(self._btn_reset)
        actions.addStretch(1)

        self._btn_cancel = QPushButton(get_msg("btn_cancel"))
        self._btn_cancel.clicked.connect(self.reject)
        actions.addWidget(self._btn_cancel)

        self._btn_apply = QPushButton(get_msg("btn_apply"))
        self._btn_apply.clicked.connect(self._on_apply_clicked)
        actions.addWidget(self._btn_apply)

        self._btn_save = QPushButton(get_msg("btn_save"))
        self._btn_save.setObjectName("PrimaryBtn")
        self._btn_save.clicked.connect(self._on_save_clicked)
        actions.addWidget(self._btn_save)
        root.addLayout(actions)

    def _build_general_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        form = QFormLayout()
        form.setSpacing(12)

        ui_lbl_row = QWidget()
        ui_lbl_layout = QHBoxLayout(ui_lbl_row)
        ui_lbl_layout.setContentsMargins(0, 0, 0, 0)
        ui_lbl_layout.setSpacing(6)
        self._globe_lbl = QLabel()
        self._globe_lbl.setPixmap(_create_globe_pixmap(16))
        self._lbl_ui_lang_text = QLabel(get_msg("lbl_ui_lang"))
        ui_lbl_layout.addWidget(self._globe_lbl)
        ui_lbl_layout.addWidget(self._lbl_ui_lang_text)

        self._cmb_ui_lang = QComboBox()
        self._cmb_ui_lang.addItem("Français (FR)", "fr")
        self._cmb_ui_lang.addItem("English (EN)", "en")
        form.addRow(ui_lbl_row, self._cmb_ui_lang)

        self._lbl_target_lang = QLabel(get_msg("lbl_target_lang"))
        self._cmb_target_lang = QComboBox()
        self._populate_target_languages()
        form.addRow(self._lbl_target_lang, self._cmb_target_lang)

        self._chk_show_flag = QCheckBox(get_msg("lbl_show_lang_selector"))
        form.addRow("", self._chk_show_flag)

        self._lbl_injection_method = QLabel(get_msg("lbl_injection_method"))
        self._cmb_injection = QComboBox()
        self._cmb_injection.addItem(get_msg("inj_clipboard"), "clipboard_paste")
        self._cmb_injection.addItem(get_msg("inj_type"), "type_text")
        form.addRow(self._lbl_injection_method, self._cmb_injection)

        self._chk_auto_enter = QCheckBox(get_msg("lbl_auto_enter"))
        form.addRow("", self._chk_auto_enter)

        layout.addLayout(form)
        layout.addStretch(1)
        return tab

    def _populate_target_languages(self) -> None:
        current = self._cmb_target_lang.currentData()
        self._cmb_target_lang.clear()
        for item in get_all_target_languages():
            self._cmb_target_lang.addItem(
                f"{item['code'].upper()} — {item['fr']} / {item['en']}",
                item["code"],
            )
        if current is not None:
            self._set_combo_data(self._cmb_target_lang, current)

    def _build_engines_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        content.setObjectName("ScrollContent")
        layout = QVBoxLayout(content)
        layout.setSpacing(10)

        top_form = QFormLayout()
        self._lbl_engine = QLabel(get_msg("lbl_engine"))
        self._cmb_engine = QComboBox()
        self._cmb_engine.addItem(get_msg("engine_gemini"), "gemini")
        self._cmb_engine.addItem(get_msg("engine_groq"), "groq")
        self._cmb_engine.addItem(get_msg("engine_byok"), "byok")
        top_form.addRow(self._lbl_engine, self._cmb_engine)
        layout.addLayout(top_form)

        # 1) Google Gemini
        self._grp_gemini = QGroupBox(get_msg("grp_gemini"))
        gem_form = QFormLayout(self._grp_gemini)
        gem_form.setSpacing(8)

        gem_key_row = QHBoxLayout()
        self._edt_gemini_key = QLineEdit()
        self._edt_gemini_key.setEchoMode(QLineEdit.EchoMode.Password)
        self._chk_show_gem = QCheckBox(get_msg("lbl_show_key"))
        self._chk_show_gem.toggled.connect(
            lambda checked: self._edt_gemini_key.setEchoMode(
                QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
            )
        )
        gem_key_row.addWidget(self._edt_gemini_key, 1)
        gem_key_row.addWidget(self._chk_show_gem)
        self._lbl_gemini_key = QLabel(get_msg("lbl_gemini_key"))
        gem_form.addRow(self._lbl_gemini_key, gem_key_row)

        self._lbl_gemini_model = QLabel(get_msg("lbl_gemini_model"))
        self._cmb_gemini_model = QComboBox()
        self._cmb_gemini_model.setEditable(True)
        for model_id in ("gemini-flash-lite-latest", "gemini-2.5-flash-lite"):
            self._cmb_gemini_model.addItem(model_id, model_id)
        gem_form.addRow(self._lbl_gemini_model, self._cmb_gemini_model)

        gem_test_row = QHBoxLayout()
        self._btn_test_gemini = QPushButton(get_msg("btn_test_connection"))
        self._btn_test_gemini.clicked.connect(self._on_test_gemini_clicked)
        self._lbl_gemini_status = QLabel("")
        self._lbl_gemini_status.setWordWrap(True)
        gem_test_row.addWidget(self._btn_test_gemini)
        gem_test_row.addWidget(self._lbl_gemini_status, 1)
        gem_form.addRow("", gem_test_row)
        layout.addWidget(self._grp_gemini)

        # 2) Groq
        self._grp_groq = QGroupBox(get_msg("grp_groq"))
        groq_form = QFormLayout(self._grp_groq)
        groq_form.setSpacing(8)

        groq_key_row = QHBoxLayout()
        self._edt_groq_key = QLineEdit()
        self._edt_groq_key.setEchoMode(QLineEdit.EchoMode.Password)
        self._chk_show_groq = QCheckBox(get_msg("lbl_show_key"))
        self._chk_show_groq.toggled.connect(
            lambda checked: self._edt_groq_key.setEchoMode(
                QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
            )
        )
        groq_key_row.addWidget(self._edt_groq_key, 1)
        groq_key_row.addWidget(self._chk_show_groq)
        self._lbl_groq_key = QLabel(get_msg("lbl_groq_key"))
        groq_form.addRow(self._lbl_groq_key, groq_key_row)

        self._lbl_groq_stt_model = QLabel(get_msg("lbl_groq_stt_model"))
        self._cmb_groq_stt_model = QComboBox()
        self._cmb_groq_stt_model.setEditable(True)
        for stt_id in GROQ_STT_MODELS:
            self._cmb_groq_stt_model.addItem(stt_id, stt_id)
        groq_form.addRow(self._lbl_groq_stt_model, self._cmb_groq_stt_model)

        self._lbl_groq_llm_model = QLabel(get_msg("lbl_groq_llm_model"))
        self._cmb_groq_llm_model = QComboBox()
        self._cmb_groq_llm_model.setEditable(True)
        for llm_id in GROQ_LLM_MODELS:
            self._cmb_groq_llm_model.addItem(llm_id, llm_id)
        groq_form.addRow(self._lbl_groq_llm_model, self._cmb_groq_llm_model)

        groq_test_row = QHBoxLayout()
        self._btn_test_groq = QPushButton(get_msg("btn_test_connection"))
        self._btn_test_groq.clicked.connect(self._on_test_groq_clicked)
        self._lbl_groq_status = QLabel("")
        self._lbl_groq_status.setWordWrap(True)
        groq_test_row.addWidget(self._btn_test_groq)
        groq_test_row.addWidget(self._lbl_groq_status, 1)
        groq_form.addRow("", groq_test_row)
        layout.addWidget(self._grp_groq)

        # 3) BYOK
        self._grp_byok = QGroupBox(get_msg("grp_byok"))
        byok_form = QFormLayout(self._grp_byok)
        byok_form.setSpacing(8)

        self._lbl_byok_endpoint = QLabel(get_msg("lbl_byok_endpoint"))
        self._edt_byok_endpoint = QLineEdit()
        self._edt_byok_endpoint.setPlaceholderText("https://api.deepseek.com/v1/chat/completions")
        byok_form.addRow(self._lbl_byok_endpoint, self._edt_byok_endpoint)

        byok_key_row = QHBoxLayout()
        self._edt_byok_key = QLineEdit()
        self._edt_byok_key.setEchoMode(QLineEdit.EchoMode.Password)
        self._chk_show_byok = QCheckBox(get_msg("lbl_show_key"))
        self._chk_show_byok.toggled.connect(
            lambda checked: self._edt_byok_key.setEchoMode(
                QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
            )
        )
        byok_key_row.addWidget(self._edt_byok_key, 1)
        byok_key_row.addWidget(self._chk_show_byok)
        self._lbl_byok_key = QLabel(get_msg("lbl_byok_key"))
        byok_form.addRow(self._lbl_byok_key, byok_key_row)

        self._lbl_byok_model = QLabel(get_msg("lbl_byok_model"))
        self._edt_byok_model = QLineEdit()
        self._edt_byok_model.setPlaceholderText("deepseek-chat")
        byok_form.addRow(self._lbl_byok_model, self._edt_byok_model)

        self._lbl_byok_input_mode = QLabel(get_msg("lbl_byok_input_mode"))
        self._cmb_byok_input_mode = QComboBox()
        self._cmb_byok_input_mode.addItem(get_msg("byok_mode_text"), "text")
        self._cmb_byok_input_mode.addItem(get_msg("byok_mode_audio"), "audio")
        byok_form.addRow(self._lbl_byok_input_mode, self._cmb_byok_input_mode)

        self._lbl_byok_audio_provider = QLabel(get_msg("lbl_byok_audio_provider"))
        self._cmb_byok_audio_provider = QComboBox()
        self._cmb_byok_audio_provider.addItem(get_msg("provider_gemini"), "gemini")
        self._cmb_byok_audio_provider.addItem(get_msg("provider_groq"), "groq")
        byok_form.addRow(self._lbl_byok_audio_provider, self._cmb_byok_audio_provider)

        test_row = QHBoxLayout()
        self._btn_test_byok = QPushButton(get_msg("btn_test_byok"))
        self._btn_test_byok.clicked.connect(self._on_test_byok_clicked)
        self._lbl_byok_status = QLabel("")
        self._lbl_byok_status.setWordWrap(True)
        test_row.addWidget(self._btn_test_byok)
        test_row.addWidget(self._lbl_byok_status, 1)
        byok_form.addRow("", test_row)
        layout.addWidget(self._grp_byok)

        # 4) Post-traitement & Sécurité
        self._grp_postproc = QGroupBox(get_msg("grp_postproc"))
        sec_form = QFormLayout(self._grp_postproc)
        sec_form.setSpacing(8)

        self._lbl_punctuation_cleanup = QLabel(get_msg("lbl_punctuation_cleanup"))
        self._cmb_punctuation_cleanup = QComboBox()
        self._cmb_punctuation_cleanup.addItem(get_msg("punct_prompt_and_strip"), "prompt_and_strip")
        self._cmb_punctuation_cleanup.addItem(get_msg("punct_prompt_only"), "prompt_only")
        self._cmb_punctuation_cleanup.addItem(get_msg("punct_off"), "off")
        sec_form.addRow(self._lbl_punctuation_cleanup, self._cmb_punctuation_cleanup)

        self._lbl_key_storage = QLabel(get_msg("lbl_key_storage"))
        self._cmb_key_storage = QComboBox()
        self._cmb_key_storage.addItem(get_msg("key_storage_dpapi"), "dpapi")
        self._cmb_key_storage.addItem(get_msg("key_storage_plain"), "plain")
        sec_form.addRow(self._lbl_key_storage, self._cmb_key_storage)
        layout.addWidget(self._grp_postproc)

        layout.addStretch(1)
        scroll.setWidget(content)
        return scroll

    def _build_audio_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        content.setObjectName("ScrollContent")
        layout = QVBoxLayout(content)
        layout.setSpacing(12)

        form = QFormLayout()
        form.setSpacing(12)

        dev_row = QHBoxLayout()
        self._cmb_input_device = QComboBox()
        self._btn_refresh_devices = QPushButton(get_msg("btn_refresh_devices"))
        self._btn_refresh_devices.clicked.connect(self._populate_audio_devices)
        dev_row.addWidget(self._cmb_input_device, 1)
        dev_row.addWidget(self._btn_refresh_devices)
        self._lbl_input_device = QLabel(get_msg("lbl_input_device"))
        form.addRow(self._lbl_input_device, dev_row)

        self._lbl_sample_rate = QLabel(get_msg("lbl_sample_rate"))
        self._cmb_sample_rate = QComboBox()
        for rate in (16000, 24000, 44100, 48000):
            self._cmb_sample_rate.addItem(f"{rate} Hz", rate)
        form.addRow(self._lbl_sample_rate, self._cmb_sample_rate)

        win_vol_row = QHBoxLayout()
        self._sld_mic_win_vol = QSlider(Qt.Orientation.Horizontal)
        self._sld_mic_win_vol.setRange(0, 100)
        self._lbl_mic_win_vol_val = QLabel("100%")
        self._sld_mic_win_vol.valueChanged.connect(self._on_settings_mic_win_vol_changed)
        win_vol_row.addWidget(self._sld_mic_win_vol, 1)
        win_vol_row.addWidget(self._lbl_mic_win_vol_val)
        self._lbl_mic_win_vol = QLabel(get_msg("lbl_mic_win_volume"))
        form.addRow(self._lbl_mic_win_vol, win_vol_row)

        gain_row = QHBoxLayout()
        self._sld_mic_gain = QSlider(Qt.Orientation.Horizontal)
        self._sld_mic_gain.setRange(10, 300)
        self._lbl_mic_gain_val = QLabel("1.00x")
        self._sld_mic_gain.valueChanged.connect(
            lambda v: self._lbl_mic_gain_val.setText(f"{v / 100.0:.2f}x")
        )
        gain_row.addWidget(self._sld_mic_gain, 1)
        gain_row.addWidget(self._lbl_mic_gain_val)
        self._lbl_mic_gain = QLabel(get_msg("lbl_mic_gain"))
        form.addRow(self._lbl_mic_gain, gain_row)

        duck_row = QHBoxLayout()
        self._sld_ducking = QSlider(Qt.Orientation.Horizontal)
        self._sld_ducking.setRange(0, 100)
        self._lbl_ducking_val = QLabel("50%")
        self._sld_ducking.valueChanged.connect(
            lambda v: self._lbl_ducking_val.setText(f"{v}%")
        )
        duck_row.addWidget(self._sld_ducking, 1)
        duck_row.addWidget(self._lbl_ducking_val)
        self._lbl_ducking_level = QLabel(get_msg("lbl_ducking_level"))
        form.addRow(self._lbl_ducking_level, duck_row)

        self._chk_muted = QCheckBox(get_msg("lbl_is_muted"))
        form.addRow("", self._chk_muted)

        layout.addLayout(form)

        # Section Sons de déclenchement
        self._grp_sounds = QGroupBox(get_msg("grp_sounds"))
        snd_form = QFormLayout(self._grp_sounds)
        snd_form.setSpacing(10)

        self._chk_sounds_enabled = QCheckBox(get_msg("lbl_sounds_enabled"))
        snd_form.addRow("", self._chk_sounds_enabled)

        snd_vol_row = QHBoxLayout()
        self._sld_sounds_volume = QSlider(Qt.Orientation.Horizontal)
        self._sld_sounds_volume.setRange(0, 100)
        self._lbl_sounds_volume_val = QLabel("70%")
        self._sld_sounds_volume.valueChanged.connect(
            lambda v: self._lbl_sounds_volume_val.setText(f"{v}%")
        )
        snd_vol_row.addWidget(self._sld_sounds_volume, 1)
        snd_vol_row.addWidget(self._lbl_sounds_volume_val)
        self._lbl_sounds_volume = QLabel(get_msg("lbl_sounds_volume"))
        snd_form.addRow(self._lbl_sounds_volume, snd_vol_row)

        self._sound_event_lbl_keys: dict[str, str] = {
            "dictation_start": "lbl_sound_dictation_start",
            "dictation_stop": "lbl_sound_dictation_stop",
            "command_enter": "lbl_sound_command_enter",
            "command_exit": "lbl_sound_command_exit",
        }
        self._sound_rows: dict[str, tuple[QLabel, QLineEdit, QPushButton]] = {}
        for event_name, lbl_key in self._sound_event_lbl_keys.items():
            lbl = QLabel(get_msg(lbl_key))
            edt = QLineEdit()
            edt.setReadOnly(True)
            edt.setPlaceholderText(get_msg("sound_default_label"))
            btn = QPushButton(get_msg("btn_browse"))
            btn.clicked.connect(lambda _checked=False, ev=event_name: self._on_browse_sound_file(ev))
            row_layout = QHBoxLayout()
            row_layout.addWidget(edt, 1)
            row_layout.addWidget(btn)
            snd_form.addRow(lbl, row_layout)
            self._sound_rows[event_name] = (lbl, edt, btn)

        self._btn_reset_sounds = QPushButton(get_msg("btn_reset_sounds"))
        self._btn_reset_sounds.clicked.connect(self._on_reset_sounds_clicked)
        reset_snd_row = QHBoxLayout()
        reset_snd_row.addWidget(self._btn_reset_sounds)
        reset_snd_row.addStretch(1)
        snd_form.addRow("", reset_snd_row)

        layout.addWidget(self._grp_sounds)
        layout.addStretch(1)
        scroll.setWidget(content)
        return scroll

    def _on_browse_sound_file(self, event_name: str) -> None:
        lbl_key = self._sound_event_lbl_keys.get(event_name, "grp_sounds")
        path, _ = QFileDialog.getOpenFileName(
            self,
            get_msg(lbl_key),
            "",
            get_msg("sound_dialog_filter"),
        )
        if path and event_name in self._sound_rows:
            self._sound_rows[event_name][1].setText(path)

    def _on_reset_sounds_clicked(self) -> None:
        for _lbl, edt, _btn in self._sound_rows.values():
            edt.setText("")

    def _on_settings_mic_win_vol_changed(self, value: int) -> None:
        clamped = max(0, min(100, int(value)))
        self._lbl_mic_win_vol_val.setText(f"{clamped}%")
        set_config("MIC_WINDOWS_VOLUME", clamped, save=True, notify=False)
        self._pending_win_vol = clamped
        self._mic_vol_timer.start()
        hud_bridge.mic_volume_changed.emit(clamped)

    def _apply_windows_mic_volume_async(self) -> None:
        vol = self._pending_win_vol
        threading.Thread(
            target=set_windows_mic_volume,
            args=(vol,),
            name="settings_win_mic_vol",
            daemon=True,
        ).start()

    def _on_external_mic_volume_changed(self, value: int) -> None:
        clamped = max(0, min(100, int(value)))
        if hasattr(self, "_sld_mic_win_vol") and self._sld_mic_win_vol.value() != clamped:
            self._sld_mic_win_vol.blockSignals(True)
            self._sld_mic_win_vol.setValue(clamped)
            self._sld_mic_win_vol.blockSignals(False)
            self._lbl_mic_win_vol_val.setText(f"{clamped}%")

    def _build_inputs_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        form = QFormLayout()
        form.setSpacing(14)

        self._lbl_record_mode = QLabel(get_msg("lbl_record_mode"))
        self._cmb_record_mode = QComboBox()
        self._cmb_record_mode.addItem(get_msg("mode_hold"), "hold")
        self._cmb_record_mode.addItem(get_msg("mode_toggle"), "toggle")
        form.addRow(self._lbl_record_mode, self._cmb_record_mode)

        hk_row = QHBoxLayout()
        self._edt_hotkey = QLineEdit()
        self._edt_hotkey.setReadOnly(True)
        self._btn_capture_hotkey = QPushButton(get_msg("btn_capture_hotkey"))
        self._btn_capture_hotkey.clicked.connect(self._start_hotkey_capture)
        self._btn_clear_hk = QPushButton(get_msg("btn_clear"))
        self._btn_clear_hk.clicked.connect(lambda: self._edt_hotkey.setText(""))
        hk_row.addWidget(self._edt_hotkey, 1)
        hk_row.addWidget(self._btn_capture_hotkey)
        hk_row.addWidget(self._btn_clear_hk)
        self._lbl_hotkey = QLabel(get_msg("lbl_hotkey"))
        form.addRow(self._lbl_hotkey, hk_row)

        gp_row = QHBoxLayout()
        self._edt_gamepad = QLineEdit()
        self._edt_gamepad.setReadOnly(True)
        self._btn_capture_gamepad = QPushButton(get_msg("btn_capture_gamepad"))
        self._btn_capture_gamepad.clicked.connect(self._start_gamepad_capture)
        self._btn_clear_gp = QPushButton(get_msg("btn_clear"))
        self._btn_clear_gp.clicked.connect(lambda: self._edt_gamepad.setText(""))
        gp_row.addWidget(self._edt_gamepad, 1)
        gp_row.addWidget(self._btn_capture_gamepad)
        gp_row.addWidget(self._btn_clear_gp)
        self._lbl_gamepad = QLabel(get_msg("lbl_gamepad"))
        form.addRow(self._lbl_gamepad, gp_row)

        layout.addLayout(form)

        self._grp_command_mode = QGroupBox(get_msg("grp_command_mode"))
        cmd_form = QFormLayout(self._grp_command_mode)
        cmd_form.setSpacing(10)

        self._chk_magic_phrase = QCheckBox(get_msg("lbl_magic_phrase_enabled"))
        cmd_form.addRow("", self._chk_magic_phrase)

        self._lbl_magic_phrase = QLabel(get_msg("lbl_magic_phrase"))
        self._edt_magic_phrase = QLineEdit()
        self._edt_magic_phrase.setPlaceholderText("evo changement de mode")
        cmd_form.addRow(self._lbl_magic_phrase, self._edt_magic_phrase)

        self._lbl_command_timeout = QLabel(get_msg("lbl_command_timeout"))
        self._spn_command_timeout = QSpinBox()
        self._spn_command_timeout.setRange(0, 120)
        self._spn_command_timeout.setSuffix(" s")
        cmd_form.addRow(self._lbl_command_timeout, self._spn_command_timeout)

        layout.addWidget(self._grp_command_mode)
        layout.addStretch(1)
        return tab

    def _build_dict_mod_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        content = QWidget()
        content.setObjectName("ScrollContent")
        layout = QVBoxLayout(content)
        layout.setSpacing(10)

        # 1) Dictionnaire personnel
        self._grp_personal_dict = QGroupBox(get_msg("grp_personal_dict"))
        dict_layout = QVBoxLayout(self._grp_personal_dict)
        dict_layout.setSpacing(8)

        self._tbl_dict = QTableWidget(0, 3)
        self._tbl_dict.setHorizontalHeaderLabels(
            [get_msg("col_wrong"), get_msg("col_correct"), get_msg("col_case_sensitive")]
        )
        self._tbl_dict.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._tbl_dict.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
            | QAbstractItemView.EditTrigger.SelectedClicked
        )
        self._tbl_dict.setToolTip(get_msg("tooltip_table_editable"))
        self._tbl_dict.setMinimumHeight(140)
        hdr_dict = self._tbl_dict.horizontalHeader()
        if hdr_dict is not None:
            hdr_dict.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
            hdr_dict.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
            hdr_dict.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        dict_layout.addWidget(self._tbl_dict)

        dict_btns = QHBoxLayout()
        self._btn_add_dict = QPushButton(get_msg("btn_add_row"))
        self._btn_add_dict.clicked.connect(lambda: self._append_dict_row("", "", False, start_edit=True))
        self._btn_edit_dict = QPushButton(get_msg("btn_edit_row"))
        self._btn_edit_dict.clicked.connect(lambda: self._edit_selected_row(self._tbl_dict, 0))
        self._btn_del_dict = QPushButton(get_msg("btn_remove_row"))
        self._btn_del_dict.clicked.connect(lambda: self._remove_selected_rows(self._tbl_dict))
        dict_btns.addWidget(self._btn_add_dict)
        dict_btns.addWidget(self._btn_edit_dict)
        dict_btns.addWidget(self._btn_del_dict)
        dict_btns.addStretch(1)
        dict_layout.addLayout(dict_btns)
        layout.addWidget(self._grp_personal_dict)

        # 2) Modération 100 % locale
        self._grp_moderation = QGroupBox(get_msg("grp_moderation"))
        mod_layout = QVBoxLayout(self._grp_moderation)
        mod_layout.setSpacing(8)

        mod_top = QFormLayout()
        self._chk_moderation_enabled = QCheckBox(get_msg("lbl_moderation_enabled"))
        mod_top.addRow("", self._chk_moderation_enabled)

        self._lbl_moderation_mode = QLabel(get_msg("lbl_moderation_mode"))
        self._cmb_moderation_mode = QComboBox()
        self._cmb_moderation_mode.addItem(get_msg("mod_mask"), "mask")
        self._cmb_moderation_mode.addItem(get_msg("mod_replace"), "replace")
        self._cmb_moderation_mode.addItem(get_msg("mod_block"), "block")
        mod_top.addRow(self._lbl_moderation_mode, self._cmb_moderation_mode)
        mod_layout.addLayout(mod_top)

        base_row = QHBoxLayout()
        self._btn_update_mod_base = QPushButton(get_msg("btn_update_mod_base"))
        self._btn_update_mod_base.clicked.connect(self._on_update_mod_base_clicked)
        self._lbl_mod_base_status = QLabel("")
        self._lbl_mod_base_status.setWordWrap(True)
        base_row.addWidget(self._btn_update_mod_base)
        base_row.addWidget(self._lbl_mod_base_status, 1)
        mod_layout.addLayout(base_row)
        self._update_mod_base_status_label()

        self._tbl_filters = QTableWidget(0, 4)
        self._tbl_filters.setHorizontalHeaderLabels(
            [
                get_msg("col_category"),
                get_msg("col_pattern"),
                get_msg("col_is_regex"),
                get_msg("col_replacement"),
            ]
        )
        self._tbl_filters.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._tbl_filters.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
            | QAbstractItemView.EditTrigger.SelectedClicked
        )
        self._tbl_filters.setToolTip(get_msg("tooltip_table_editable"))
        self._tbl_filters.setMinimumHeight(165)
        hdr_flt = self._tbl_filters.horizontalHeader()
        if hdr_flt is not None:
            hdr_flt.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
            hdr_flt.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
            hdr_flt.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
            hdr_flt.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        regex_hdr = self._tbl_filters.horizontalHeaderItem(2)
        if regex_hdr is not None:
            regex_hdr.setToolTip(get_msg("tooltip_advanced_pattern"))
        mod_layout.addWidget(self._tbl_filters)

        flt_btns = QHBoxLayout()
        self._btn_add_flt = QPushButton(get_msg("btn_add_row"))
        self._btn_add_flt.clicked.connect(
            lambda: self._append_filter_row("insults", "", False, "***", start_edit=True)
        )
        self._btn_edit_flt = QPushButton(get_msg("btn_edit_row"))
        self._btn_edit_flt.clicked.connect(lambda: self._edit_selected_row(self._tbl_filters, 1))
        self._btn_del_flt = QPushButton(get_msg("btn_remove_row"))
        self._btn_del_flt.clicked.connect(lambda: self._remove_selected_rows(self._tbl_filters))
        flt_btns.addWidget(self._btn_add_flt)
        flt_btns.addWidget(self._btn_edit_flt)
        flt_btns.addWidget(self._btn_del_flt)
        flt_btns.addStretch(1)
        mod_layout.addLayout(flt_btns)
        layout.addWidget(self._grp_moderation)

        layout.addStretch(1)
        scroll.setWidget(content)
        return scroll

    def _append_dict_row(
        self, wrong: str, correct: str, case_sensitive: bool, start_edit: bool = False
    ) -> None:
        row = self._tbl_dict.rowCount()
        self._tbl_dict.insertRow(row)
        w_item = QTableWidgetItem(str(wrong))
        c_item = QTableWidgetItem(str(correct))
        self._tbl_dict.setItem(row, 0, w_item)
        self._tbl_dict.setItem(row, 1, c_item)
        chk_item = QTableWidgetItem()
        chk_item.setFlags(
            Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        )
        chk_item.setCheckState(Qt.CheckState.Checked if case_sensitive else Qt.CheckState.Unchecked)
        self._tbl_dict.setItem(row, 2, chk_item)
        if start_edit:
            self._tbl_dict.setCurrentCell(row, 0)
            self._tbl_dict.editItem(w_item)

    def _append_filter_row(
        self,
        category: str,
        pattern: str,
        is_regex: bool,
        replacement: str,
        start_edit: bool = False,
    ) -> None:
        row = self._tbl_filters.rowCount()
        self._tbl_filters.insertRow(row)
        cat_item = QTableWidgetItem(str(category or "insults"))
        pat_item = QTableWidgetItem(str(pattern))
        self._tbl_filters.setItem(row, 0, cat_item)
        self._tbl_filters.setItem(row, 1, pat_item)
        chk_item = QTableWidgetItem()
        chk_item.setFlags(
            Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        )
        chk_item.setToolTip(get_msg("tooltip_advanced_pattern"))
        chk_item.setCheckState(Qt.CheckState.Checked if is_regex else Qt.CheckState.Unchecked)
        self._tbl_filters.setItem(row, 2, chk_item)
        self._tbl_filters.setItem(row, 3, QTableWidgetItem(str(replacement or "***")))
        if start_edit:
            self._tbl_filters.setCurrentCell(row, 1)
            self._tbl_filters.editItem(pat_item)

    @staticmethod
    def _edit_selected_row(table: QTableWidget, default_col: int) -> None:
        row = table.currentRow()
        if row < 0 and table.rowCount() > 0:
            row = 0
        if row < 0:
            return
        col = table.currentColumn()
        if col < 0 or col == 2:
            col = default_col
        item = table.item(row, col)
        if item is not None:
            table.setCurrentCell(row, col)
            table.editItem(item)

    @staticmethod
    def _remove_selected_rows(table: QTableWidget) -> None:
        rows = sorted({idx.row() for idx in table.selectedIndexes()}, reverse=True)
        for r in rows:
            table.removeRow(r)

    def _update_mod_base_status_label(self) -> None:
        terms, has_file = load_moderation_base_terms()
        if has_file:
            self._lbl_mod_base_status.setStyleSheet("color: #94a3b8;")
            self._lbl_mod_base_status.setText(get_msg("mod_base_status_ok", count=len(terms)))
        else:
            self._lbl_mod_base_status.setStyleSheet("color: #fbbf24;")
            self._lbl_mod_base_status.setText(get_msg("mod_base_status_fallback", count=len(terms)))

    def _on_update_mod_base_clicked(self) -> None:
        self._btn_update_mod_base.setEnabled(False)
        self._lbl_mod_base_status.setStyleSheet("color: #cbd5e1;")
        self._lbl_mod_base_status.setText(get_msg("mod_base_updating"))
        ensure_moderation_base_async(force=True)

    def _on_moderation_base_updated(self, ok: bool, count: int, msg: str) -> None:
        self._btn_update_mod_base.setEnabled(True)
        if ok:
            self._lbl_mod_base_status.setStyleSheet("color: #4ade80;")
            self._lbl_mod_base_status.setText(get_msg("mod_base_status_ok", count=count))
        else:
            self._lbl_mod_base_status.setStyleSheet("color: #f87171;")
            self._lbl_mod_base_status.setText(msg)

    def _on_test_gemini_clicked(self) -> None:
        key = self._edt_gemini_key.text().strip()
        mdl = self._cmb_gemini_model.currentText().strip() or "gemini-flash-lite-latest"
        self._btn_test_gemini.setEnabled(False)
        self._lbl_gemini_status.setStyleSheet("color: #cbd5e1;")
        self._lbl_gemini_status.setText(get_msg("testing_connection"))

        def _worker() -> None:
            ok, msg = test_gemini_connection(key, mdl)
            hud_bridge.gemini_test_finished.emit(ok, msg)

        threading.Thread(target=_worker, name="gemini_ping_test", daemon=True).start()

    def _on_gemini_test_finished(self, ok: bool, msg: str) -> None:
        self._btn_test_gemini.setEnabled(True)
        self._lbl_gemini_status.setStyleSheet("color: #4ade80;" if ok else "color: #f87171;")
        self._lbl_gemini_status.setText(msg)

    def _on_test_groq_clicked(self) -> None:
        key = self._edt_groq_key.text().strip()
        mdl = normalize_groq_llm_model(self._cmb_groq_llm_model.currentText().strip())
        self._btn_test_groq.setEnabled(False)
        self._lbl_groq_status.setStyleSheet("color: #cbd5e1;")
        self._lbl_groq_status.setText(get_msg("testing_connection"))

        def _worker() -> None:
            ok, msg = test_groq_connection(key, mdl)
            hud_bridge.groq_test_finished.emit(ok, msg)

        threading.Thread(target=_worker, name="groq_ping_test", daemon=True).start()

    def _on_groq_test_finished(self, ok: bool, msg: str) -> None:
        self._btn_test_groq.setEnabled(True)
        self._lbl_groq_status.setStyleSheet("color: #4ade80;" if ok else "color: #f87171;")
        self._lbl_groq_status.setText(msg)

    def _on_test_byok_clicked(self) -> None:
        ep = self._edt_byok_endpoint.text().strip()
        key = self._edt_byok_key.text().strip()
        mdl = self._edt_byok_model.text().strip()
        self._btn_test_byok.setEnabled(False)
        self._lbl_byok_status.setStyleSheet("color: #cbd5e1;")
        self._lbl_byok_status.setText(get_msg("byok_testing"))

        def _worker() -> None:
            ok, msg = test_byok_connection(ep, key, mdl, timeout=30)
            hud_bridge.byok_test_finished.emit(ok, msg)

        threading.Thread(target=_worker, name="byok_ping_test", daemon=True).start()

    def _on_byok_test_finished(self, ok: bool, msg: str) -> None:
        self._btn_test_byok.setEnabled(True)
        self._lbl_byok_status.setStyleSheet("color: #4ade80;" if ok else "color: #f87171;")
        self._lbl_byok_status.setText(msg)

    def _build_appearance_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setSpacing(12)

        self._grp_glass = QGroupBox(get_msg("grp_appearance_glass"))
        glass_form = QFormLayout(self._grp_glass)
        glass_form.setSpacing(12)

        acr_row = QHBoxLayout()
        self._sld_acrylic_opacity = QSlider(Qt.Orientation.Horizontal)
        self._sld_acrylic_opacity.setRange(10, 95)
        self._lbl_acrylic_val = QLabel("72%")
        self._sld_acrylic_opacity.valueChanged.connect(
            lambda v: self._lbl_acrylic_val.setText(f"{v}%")
        )
        acr_row.addWidget(self._sld_acrylic_opacity, 1)
        acr_row.addWidget(self._lbl_acrylic_val)
        self._lbl_acrylic_opacity = QLabel(get_msg("lbl_acrylic_opacity"))
        glass_form.addRow(self._lbl_acrylic_opacity, acr_row)

        accent_row = QHBoxLayout()
        self._rad_accent_win = QRadioButton(get_msg("accent_windows"))
        self._rad_accent_custom = QRadioButton(get_msg("accent_custom"))
        self._btn_pick_color = QPushButton(get_msg("btn_pick_color"))
        self._btn_pick_color.clicked.connect(self._on_pick_accent_color)
        self._lbl_accent_swatch = QLabel()
        self._lbl_accent_swatch.setFixedSize(26, 26)
        self._rad_accent_win.toggled.connect(self._update_accent_swatch)
        accent_row.addWidget(self._rad_accent_win)
        accent_row.addWidget(self._rad_accent_custom)
        accent_row.addWidget(self._btn_pick_color)
        accent_row.addWidget(self._lbl_accent_swatch)
        accent_row.addStretch(1)
        self._lbl_accent_mode = QLabel(get_msg("lbl_accent_mode"))
        glass_form.addRow(self._lbl_accent_mode, accent_row)

        rainbow_box = QVBoxLayout()
        rainbow_box.setContentsMargins(0, 0, 0, 0)
        rainbow_box.setSpacing(3)
        rainbow_top = QHBoxLayout()
        self._sld_rainbow_speed = QSlider(Qt.Orientation.Horizontal)
        self._sld_rainbow_speed.setRange(20, 80)
        self._sld_rainbow_speed.setSingleStep(1)
        self._sld_rainbow_speed.setPageStep(5)
        self._lbl_rainbow_speed_val = QLabel("3.5 s")
        self._sld_rainbow_speed.valueChanged.connect(
            lambda v: self._lbl_rainbow_speed_val.setText(f"{v / 10.0:.1f} s")
        )
        rainbow_top.addWidget(self._sld_rainbow_speed, 1)
        rainbow_top.addWidget(self._lbl_rainbow_speed_val)
        rainbow_box.addLayout(rainbow_top)

        rainbow_ticks = QHBoxLayout()
        rainbow_ticks.setContentsMargins(0, 0, 38, 0)
        self._lbl_rainbow_fast = QLabel(get_msg("rainbow_fast"))
        self._lbl_rainbow_balanced = QLabel(get_msg("rainbow_balanced"))
        self._lbl_rainbow_slow = QLabel(get_msg("rainbow_slow"))
        for lbl_tick in (self._lbl_rainbow_fast, self._lbl_rainbow_balanced, self._lbl_rainbow_slow):
            lbl_tick.setStyleSheet("color: #94a3b8; font-size: 11px;")
        self._lbl_rainbow_balanced.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._lbl_rainbow_slow.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        rainbow_ticks.addWidget(self._lbl_rainbow_fast, 1)
        rainbow_ticks.addWidget(self._lbl_rainbow_balanced, 1)
        rainbow_ticks.addWidget(self._lbl_rainbow_slow, 1)
        rainbow_box.addLayout(rainbow_ticks)

        self._lbl_rainbow_speed = QLabel(get_msg("lbl_rainbow_speed"))
        glass_form.addRow(self._lbl_rainbow_speed, rainbow_box)

        layout.addWidget(self._grp_glass)

        self._grp_bg = QGroupBox(get_msg("grp_appearance_bg"))
        bg_form = QFormLayout(self._grp_bg)
        bg_form.setSpacing(12)

        self._chk_bg_image = QCheckBox(get_msg("lbl_bg_image_enabled"))
        bg_form.addRow("", self._chk_bg_image)

        img_row = QHBoxLayout()
        self._edt_bg_path = QLineEdit()
        self._edt_bg_path.setReadOnly(True)
        self._btn_browse_bg = QPushButton(get_msg("btn_browse"))
        self._btn_browse_bg.clicked.connect(self._on_browse_bg_image)
        self._btn_clear_img = QPushButton(get_msg("btn_clear"))
        self._btn_clear_img.clicked.connect(lambda: self._edt_bg_path.setText(""))
        img_row.addWidget(self._edt_bg_path, 1)
        img_row.addWidget(self._btn_browse_bg)
        img_row.addWidget(self._btn_clear_img)
        self._lbl_bg_image_path = QLabel(get_msg("lbl_bg_image_path"))
        bg_form.addRow(self._lbl_bg_image_path, img_row)

        img_op_row = QHBoxLayout()
        self._sld_bg_opacity = QSlider(Qt.Orientation.Horizontal)
        self._sld_bg_opacity.setRange(5, 85)
        self._lbl_bg_op_val = QLabel("35%")
        self._sld_bg_opacity.valueChanged.connect(
            lambda v: self._lbl_bg_op_val.setText(f"{v}%")
        )
        img_op_row.addWidget(self._sld_bg_opacity, 1)
        img_op_row.addWidget(self._lbl_bg_op_val)
        self._lbl_bg_image_opacity = QLabel(get_msg("lbl_bg_image_opacity"))
        bg_form.addRow(self._lbl_bg_image_opacity, img_op_row)

        layout.addWidget(self._grp_bg)
        layout.addStretch(1)
        return tab

    def _update_accent_swatch(self) -> None:
        is_custom = self._rad_accent_custom.isChecked()
        self._btn_pick_color.setEnabled(is_custom)
        col = QColor(self._custom_accent_hex) if is_custom else read_windows_accent_color()
        if not col.isValid():
            col = QColor(COLOR_ACCENT_DEFAULT)
        self._lbl_accent_swatch.setStyleSheet(
            f"background-color: {col.name()}; border: 1px solid #475569; border-radius: 6px;"
        )

    def _on_pick_accent_color(self) -> None:
        initial = QColor(self._custom_accent_hex)
        chosen = QColorDialog.getColor(initial, self, get_msg("lbl_accent_mode"))
        if chosen.isValid():
            self._custom_accent_hex = chosen.name()
            self._rad_accent_custom.setChecked(True)
            self._update_accent_swatch()

    def _on_browse_bg_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            get_msg("lbl_bg_image_path"),
            "",
            "Images (*.png *.jpg *.jpeg *.webp *.bmp)",
        )
        if path:
            self._edt_bg_path.setText(path)
            self._chk_bg_image.setChecked(True)

    def _populate_audio_devices(self) -> None:
        current_dev = self._cmb_input_device.currentData()
        self._cmb_input_device.clear()
        self._cmb_input_device.addItem(get_msg("device_default"), None)
        for dev in list_input_devices():
            self._cmb_input_device.addItem(
                f"[{dev['index']}] {dev['name']}",
                dev["index"],
            )
        idx = self._cmb_input_device.findData(current_dev)
        if idx >= 0:
            self._cmb_input_device.setCurrentIndex(idx)

    def load_from_config(self) -> None:
        cfg = get_all_config()
        self._set_combo_data(self._cmb_ui_lang, cfg.get("UI_LANG", "fr"))
        self._populate_target_languages()
        self._set_combo_data(self._cmb_target_lang, cfg.get("TARGET_LANG", "en"))
        self._chk_show_flag.setChecked(bool(cfg.get("SHOW_LANG_SELECTOR", True)))
        self._set_combo_data(self._cmb_injection, cfg.get("INJECTION_METHOD", "clipboard_paste"))
        self._chk_auto_enter.setChecked(bool(cfg.get("AUTO_ENTER", False)))

        self._set_combo_data(self._cmb_engine, cfg.get("SPEECH_ENGINE", "gemini"))
        self._edt_gemini_key.setText(str(cfg.get("GEMINI_API_KEY", "")))
        self._cmb_gemini_model.setCurrentText(str(cfg.get("GEMINI_MODEL", "gemini-flash-lite-latest")))
        self._lbl_gemini_status.setText("")

        self._edt_groq_key.setText(str(cfg.get("GROQ_API_KEY", "")))
        self._cmb_groq_stt_model.setCurrentText(
            normalize_groq_stt_model(cfg.get("GROQ_STT_MODEL", DEFAULT_GROQ_STT_MODEL))
        )
        self._cmb_groq_llm_model.setCurrentText(
            normalize_groq_llm_model(cfg.get("GROQ_LLM_MODEL", DEFAULT_GROQ_LLM_MODEL))
        )
        self._lbl_groq_status.setText("")

        self._edt_byok_endpoint.setText(str(cfg.get("BYOK_ENDPOINT", "")))
        self._edt_byok_key.setText(str(cfg.get("BYOK_KEY", "")))
        self._edt_byok_model.setText(str(cfg.get("BYOK_MODEL", "")))
        self._set_combo_data(self._cmb_byok_input_mode, cfg.get("BYOK_INPUT_MODE", "text"))
        self._set_combo_data(self._cmb_byok_audio_provider, cfg.get("BYOK_AUDIO_PROVIDER", "gemini"))
        self._lbl_byok_status.setText("")

        self._set_combo_data(self._cmb_punctuation_cleanup, cfg.get("PUNCTUATION_CLEANUP", "prompt_and_strip"))
        self._set_combo_data(self._cmb_key_storage, cfg.get("KEY_STORAGE", "dpapi"))

        self._populate_audio_devices()
        self._set_combo_data(self._cmb_input_device, cfg.get("INPUT_DEVICE", None))
        self._set_combo_data(self._cmb_sample_rate, int(cfg.get("SAMPLE_RATE", 16000)))

        win_vol = get_windows_mic_volume()
        eff_vol = win_vol if win_vol is not None else int(cfg.get("MIC_WINDOWS_VOLUME", 100))
        eff_vol = max(0, min(100, int(eff_vol)))
        self._sld_mic_win_vol.blockSignals(True)
        self._sld_mic_win_vol.setValue(eff_vol)
        self._sld_mic_win_vol.blockSignals(False)
        self._lbl_mic_win_vol_val.setText(f"{eff_vol}%")

        self._sld_mic_gain.setValue(int(round(float(cfg.get("MIC_GAIN", 1.0)) * 100)))
        self._sld_ducking.setValue(int(round(float(cfg.get("DUCKING_LEVEL", 0.5)) * 100)))
        self._chk_muted.setChecked(bool(cfg.get("IS_MUTED", False)))

        self._chk_sounds_enabled.setChecked(bool(cfg.get("SOUNDS_ENABLED", True)))
        snd_vol = max(0, min(100, int(cfg.get("SOUNDS_VOLUME", 70))))
        self._sld_sounds_volume.setValue(snd_vol)
        self._lbl_sounds_volume_val.setText(f"{snd_vol}%")
        for event_name, (cfg_key, _def_wav) in SOUND_EVENT_KEYS.items():
            if event_name in self._sound_rows:
                self._sound_rows[event_name][1].setText(str(cfg.get(cfg_key, "") or ""))

        self._set_combo_data(self._cmb_record_mode, cfg.get("RECORD_MODE", "hold"))
        self._edt_hotkey.setText(format_hotkey_display(str(cfg.get("HOTKEY", "f8"))))
        self._edt_gamepad.setText(format_gamepad_display(str(cfg.get("GAMEPAD_BUTTON", "R_THUMB"))))
        self._chk_magic_phrase.setChecked(bool(cfg.get("MAGIC_PHRASE_ENABLED", True)))
        self._edt_magic_phrase.setText(str(cfg.get("MAGIC_PHRASE", "evo changement de mode")))
        self._spn_command_timeout.setValue(max(0, min(120, int(cfg.get("COMMAND_MODE_TIMEOUT_SEC", 0)))))

        self._tbl_dict.setRowCount(0)
        for entry in load_personal_dictionary():
            self._append_dict_row(
                entry.get("wrong", ""),
                entry.get("correct", ""),
                bool(entry.get("case_sensitive", False)),
            )

        self._chk_moderation_enabled.setChecked(bool(cfg.get("MODERATION_ENABLED", False)))
        self._set_combo_data(self._cmb_moderation_mode, cfg.get("MODERATION_MODE", "mask"))
        self._update_mod_base_status_label()
        self._tbl_filters.setRowCount(0)
        for rule in flatten_filter_rules(load_filters()):
            self._append_filter_row(
                rule.get("category", "insults"),
                rule.get("pattern", ""),
                bool(rule.get("is_regex", False)),
                rule.get("replacement", "***"),
            )

        self._sld_acrylic_opacity.setValue(int(round(float(cfg.get("ACRYLIC_OPACITY", 0.72)) * 100)))
        self._custom_accent_hex = str(cfg.get("CUSTOM_ACCENT_COLOR", COLOR_ACCENT_DEFAULT))
        if str(cfg.get("ACCENT_COLOR_MODE", "windows")).lower() == "custom":
            self._rad_accent_custom.setChecked(True)
        else:
            self._rad_accent_win.setChecked(True)
        self._update_accent_swatch()

        cyc_tenths = max(20, min(80, int(round(float(cfg.get("COMMAND_RAINBOW_CYCLE_SEC", 3.5)) * 10))))
        self._sld_rainbow_speed.setValue(cyc_tenths)
        self._lbl_rainbow_speed_val.setText(f"{cyc_tenths / 10.0:.1f} s")

        self._chk_bg_image.setChecked(bool(cfg.get("BG_IMAGE_ENABLED", False)))
        self._edt_bg_path.setText(str(cfg.get("BG_IMAGE_PATH", "")))
        self._sld_bg_opacity.setValue(int(round(float(cfg.get("BG_IMAGE_OPACITY", 0.35)) * 100)))

        self._refresh_texts()

    @staticmethod
    def _set_combo_data(combo: QComboBox, value: Any) -> None:
        idx = combo.findData(value)
        if idx >= 0:
            combo.setCurrentIndex(idx)

    def _start_hotkey_capture(self) -> None:
        if self._input_manager is None:
            return
        self._cancel_any_capture()
        self._btn_capture_hotkey.setText(get_msg("btn_capturing_hotkey"))
        self._btn_capture_hotkey.setEnabled(False)
        self._input_manager.set_suspended(True)
        self._input_manager.begin_hotkey_capture()

    def _on_hotkey_captured(self, combo: str) -> None:
        if combo:
            self._edt_hotkey.setText(format_hotkey_display(combo))
        self._btn_capture_hotkey.setText(get_msg("btn_capture_hotkey"))
        self._btn_capture_hotkey.setEnabled(True)
        if self._input_manager is not None:
            self._input_manager.set_suspended(False)

    def _start_gamepad_capture(self) -> None:
        if self._input_manager is None:
            return
        self._cancel_any_capture()
        self._gamepad_countdown = 8
        self._btn_capture_gamepad.setEnabled(False)
        self._btn_capture_gamepad.setText(
            get_msg("btn_capturing_gamepad", sec=self._gamepad_countdown)
        )
        self._gamepad_timer.start()
        self._input_manager.set_suspended(True)
        self._input_manager.begin_gamepad_capture(timeout_seconds=8.0)

    def _on_gamepad_tick(self) -> None:
        self._gamepad_countdown -= 1
        if self._gamepad_countdown <= 0:
            self._gamepad_timer.stop()
            self._on_gamepad_captured("")
            return
        self._btn_capture_gamepad.setText(
            get_msg("btn_capturing_gamepad", sec=self._gamepad_countdown)
        )

    def _on_gamepad_captured(self, btn_name: str) -> None:
        self._gamepad_timer.stop()
        if btn_name:
            self._edt_gamepad.setText(format_gamepad_display(btn_name))
        self._btn_capture_gamepad.setText(get_msg("btn_capture_gamepad"))
        self._btn_capture_gamepad.setEnabled(True)
        if self._input_manager is not None:
            self._input_manager.cancel_gamepad_capture()
            self._input_manager.set_suspended(False)

    def _cancel_any_capture(self) -> None:
        self._gamepad_timer.stop()
        self._btn_capture_hotkey.setText(get_msg("btn_capture_hotkey"))
        self._btn_capture_hotkey.setEnabled(True)
        self._btn_capture_gamepad.setText(get_msg("btn_capture_gamepad"))
        self._btn_capture_gamepad.setEnabled(True)
        if self._input_manager is not None:
            self._input_manager.cancel_hotkey_capture()
            self._input_manager.cancel_gamepad_capture()
            self._input_manager.set_suspended(False)

    def _collect_and_apply_config(self) -> None:
        self._cancel_any_capture()
        raw_hk = self._edt_hotkey.text().replace(" ", "").strip().lower()
        raw_gp = self._edt_gamepad.text().replace(" ", "").strip().upper()
        payload: dict[str, Any] = {
            "UI_LANG": self._cmb_ui_lang.currentData(),
            "TARGET_LANG": self._cmb_target_lang.currentData(),
            "SHOW_LANG_SELECTOR": self._chk_show_flag.isChecked(),
            "INJECTION_METHOD": self._cmb_injection.currentData(),
            "AUTO_ENTER": self._chk_auto_enter.isChecked(),
            "SPEECH_ENGINE": self._cmb_engine.currentData(),
            "GEMINI_API_KEY": self._edt_gemini_key.text().strip(),
            "GEMINI_MODEL": self._cmb_gemini_model.currentText().strip() or "gemini-flash-lite-latest",
            "GROQ_API_KEY": self._edt_groq_key.text().strip(),
            "GROQ_STT_MODEL": normalize_groq_stt_model(self._cmb_groq_stt_model.currentText()),
            "GROQ_LLM_MODEL": normalize_groq_llm_model(self._cmb_groq_llm_model.currentText()),
            "BYOK_ENDPOINT": self._edt_byok_endpoint.text().strip(),
            "BYOK_KEY": self._edt_byok_key.text().strip(),
            "BYOK_MODEL": self._edt_byok_model.text().strip(),
            "BYOK_INPUT_MODE": self._cmb_byok_input_mode.currentData(),
            "BYOK_AUDIO_PROVIDER": self._cmb_byok_audio_provider.currentData(),
            "PUNCTUATION_CLEANUP": self._cmb_punctuation_cleanup.currentData(),
            "KEY_STORAGE": self._cmb_key_storage.currentData(),
            "INPUT_DEVICE": self._cmb_input_device.currentData(),
            "SAMPLE_RATE": int(self._cmb_sample_rate.currentData()),
            "MIC_WINDOWS_VOLUME": int(self._sld_mic_win_vol.value()),
            "MIC_GAIN": round(self._sld_mic_gain.value() / 100.0, 2),
            "DUCKING_LEVEL": round(self._sld_ducking.value() / 100.0, 2),
            "IS_MUTED": self._chk_muted.isChecked(),
            "SOUNDS_ENABLED": self._chk_sounds_enabled.isChecked(),
            "SOUNDS_VOLUME": int(self._sld_sounds_volume.value()),
            "RECORD_MODE": self._cmb_record_mode.currentData(),
            "HOTKEY": raw_hk,
            "GAMEPAD_BUTTON": raw_gp,
            "MAGIC_PHRASE_ENABLED": self._chk_magic_phrase.isChecked(),
            "MAGIC_PHRASE": self._edt_magic_phrase.text().strip() or "evo changement de mode",
            "COMMAND_MODE_TIMEOUT_SEC": int(self._spn_command_timeout.value()),
            "MODERATION_ENABLED": self._chk_moderation_enabled.isChecked(),
            "MODERATION_MODE": self._cmb_moderation_mode.currentData(),
            "ACRYLIC_OPACITY": round(self._sld_acrylic_opacity.value() / 100.0, 2),
            "ACCENT_COLOR_MODE": "custom" if self._rad_accent_custom.isChecked() else "windows",
            "CUSTOM_ACCENT_COLOR": self._custom_accent_hex,
            "COMMAND_RAINBOW_CYCLE_SEC": round(self._sld_rainbow_speed.value() / 10.0, 2),
            "BG_IMAGE_ENABLED": self._chk_bg_image.isChecked(),
            "BG_IMAGE_PATH": self._edt_bg_path.text().strip(),
            "BG_IMAGE_OPACITY": round(self._sld_bg_opacity.value() / 100.0, 2),
        }
        for event_name, (cfg_key, _def_wav) in SOUND_EVENT_KEYS.items():
            if event_name in self._sound_rows:
                payload[cfg_key] = self._sound_rows[event_name][1].text().strip()

        dict_entries: list[dict[str, Any]] = []
        for r in range(self._tbl_dict.rowCount()):
            w_item = self._tbl_dict.item(r, 0)
            c_item = self._tbl_dict.item(r, 1)
            cs_item = self._tbl_dict.item(r, 2)
            wrong = w_item.text().strip() if w_item else ""
            correct = c_item.text().strip() if c_item else ""
            if wrong and correct:
                dict_entries.append(
                    {
                        "wrong": wrong,
                        "correct": correct,
                        "case_sensitive": bool(cs_item and cs_item.checkState() == Qt.CheckState.Checked),
                    }
                )
        save_personal_dictionary(dict_entries)

        filter_rows: list[dict[str, Any]] = []
        for r in range(self._tbl_filters.rowCount()):
            cat_item = self._tbl_filters.item(r, 0)
            pat_item = self._tbl_filters.item(r, 1)
            reg_item = self._tbl_filters.item(r, 2)
            rep_item = self._tbl_filters.item(r, 3)
            pat = pat_item.text().strip() if pat_item else ""
            if pat:
                filter_rows.append(
                    {
                        "category": (cat_item.text().strip() if cat_item else "insults") or "insults",
                        "pattern": pat,
                        "is_regex": bool(reg_item and reg_item.checkState() == Qt.CheckState.Checked),
                        "replacement": (rep_item.text().strip() if rep_item else "***") or "***",
                    }
                )
        save_filters(unflatten_filter_rules(filter_rows))

        update_config(payload, save=True, notify=True)
        hud_bridge.muted_changed.emit(bool(payload["IS_MUTED"]))
        hud_bridge.mic_volume_changed.emit(int(payload["MIC_WINDOWS_VOLUME"]))
        hud_bridge.mic_gain_changed.emit(float(payload["MIC_GAIN"]))
        hud_bridge.target_lang_changed.emit(str(payload["TARGET_LANG"]))

    def _on_reset_clicked(self) -> None:
        self._cancel_any_capture()
        reset_config(save=True, notify=True)
        self.load_from_config()

    def _refresh_theme(self) -> None:
        if self._applying_theme:
            return
        self._applying_theme = True
        try:
            tokens = build_accent_tokens()
            self._apply_stylesheet()
            if hasattr(self, "_globe_lbl"):
                self._globe_lbl.setPixmap(_create_globe_pixmap(16, tokens["highlight"]))
            if hasattr(self, "_help_panel"):
                self._help_panel.refresh_language()
            if hasattr(self, "_lbl_accent_swatch"):
                self._update_accent_swatch()
        finally:
            self._applying_theme = False

    def _on_apply_clicked(self) -> None:
        self._collect_and_apply_config()
        self._refresh_texts()
        self._refresh_theme()

    def _on_save_clicked(self) -> None:
        self._collect_and_apply_config()
        self.accept()

    @staticmethod
    def _relabel_combo_items(combo: QComboBox, key_by_data: dict[str, str]) -> None:
        for i in range(combo.count()):
            data = combo.itemData(i)
            if data in key_by_data:
                combo.setItemText(i, get_msg(key_by_data[data]))

    def _refresh_texts(self) -> None:
        self.setWindowTitle(get_msg("settings_title"))
        self._tabs.setTabText(0, get_msg("tab_general"))
        self._tabs.setTabText(1, get_msg("tab_engines"))
        self._tabs.setTabText(2, get_msg("tab_audio"))
        self._tabs.setTabText(3, get_msg("tab_inputs"))
        self._tabs.setTabText(4, get_msg("tab_dict_mod"))
        self._tabs.setTabText(5, get_msg("tab_appearance"))
        self._tabs.setTabText(6, get_msg("tab_help"))

        # Onglet Général
        self._lbl_ui_lang_text.setText(get_msg("lbl_ui_lang"))
        self._lbl_target_lang.setText(get_msg("lbl_target_lang"))
        self._chk_show_flag.setText(get_msg("lbl_show_lang_selector"))
        self._lbl_injection_method.setText(get_msg("lbl_injection_method"))
        self._relabel_combo_items(
            self._cmb_injection,
            {"clipboard_paste": "inj_clipboard", "type_text": "inj_type"},
        )
        self._chk_auto_enter.setText(get_msg("lbl_auto_enter"))

        # Onglet Moteurs IA
        self._lbl_engine.setText(get_msg("lbl_engine"))
        self._relabel_combo_items(
            self._cmb_engine,
            {"gemini": "engine_gemini", "groq": "engine_groq", "byok": "engine_byok"},
        )
        self._grp_gemini.setTitle(get_msg("grp_gemini"))
        self._lbl_gemini_key.setText(get_msg("lbl_gemini_key"))
        self._chk_show_gem.setText(get_msg("lbl_show_key"))
        self._lbl_gemini_model.setText(get_msg("lbl_gemini_model"))
        self._btn_test_gemini.setText(get_msg("btn_test_connection"))

        self._grp_groq.setTitle(get_msg("grp_groq"))
        self._lbl_groq_key.setText(get_msg("lbl_groq_key"))
        self._chk_show_groq.setText(get_msg("lbl_show_key"))
        self._lbl_groq_stt_model.setText(get_msg("lbl_groq_stt_model"))
        self._lbl_groq_llm_model.setText(get_msg("lbl_groq_llm_model"))
        self._btn_test_groq.setText(get_msg("btn_test_connection"))

        self._grp_byok.setTitle(get_msg("grp_byok"))
        self._lbl_byok_endpoint.setText(get_msg("lbl_byok_endpoint"))
        self._lbl_byok_key.setText(get_msg("lbl_byok_key"))
        self._chk_show_byok.setText(get_msg("lbl_show_key"))
        self._lbl_byok_model.setText(get_msg("lbl_byok_model"))
        self._lbl_byok_input_mode.setText(get_msg("lbl_byok_input_mode"))
        self._relabel_combo_items(
            self._cmb_byok_input_mode,
            {"text": "byok_mode_text", "audio": "byok_mode_audio"},
        )
        self._lbl_byok_audio_provider.setText(get_msg("lbl_byok_audio_provider"))
        self._relabel_combo_items(
            self._cmb_byok_audio_provider,
            {"gemini": "provider_gemini", "groq": "provider_groq"},
        )
        self._btn_test_byok.setText(get_msg("btn_test_byok"))

        self._grp_postproc.setTitle(get_msg("grp_postproc"))
        self._lbl_punctuation_cleanup.setText(get_msg("lbl_punctuation_cleanup"))
        self._relabel_combo_items(
            self._cmb_punctuation_cleanup,
            {
                "prompt_and_strip": "punct_prompt_and_strip",
                "prompt_only": "punct_prompt_only",
                "off": "punct_off",
            },
        )
        self._lbl_key_storage.setText(get_msg("lbl_key_storage"))
        self._relabel_combo_items(
            self._cmb_key_storage,
            {"dpapi": "key_storage_dpapi", "plain": "key_storage_plain"},
        )

        # Onglet Audio
        self._lbl_input_device.setText(get_msg("lbl_input_device"))
        self._btn_refresh_devices.setText(get_msg("btn_refresh_devices"))
        if self._cmb_input_device.count() > 0 and self._cmb_input_device.itemData(0) is None:
            self._cmb_input_device.setItemText(0, get_msg("device_default"))
        self._lbl_sample_rate.setText(get_msg("lbl_sample_rate"))
        self._lbl_mic_win_vol.setText(get_msg("lbl_mic_win_volume"))
        self._lbl_mic_gain.setText(get_msg("lbl_mic_gain"))
        self._lbl_ducking_level.setText(get_msg("lbl_ducking_level"))
        self._chk_muted.setText(get_msg("lbl_is_muted"))

        self._grp_sounds.setTitle(get_msg("grp_sounds"))
        self._chk_sounds_enabled.setText(get_msg("lbl_sounds_enabled"))
        self._lbl_sounds_volume.setText(get_msg("lbl_sounds_volume"))
        for event_name, (lbl, edt, btn) in self._sound_rows.items():
            lbl.setText(get_msg(self._sound_event_lbl_keys[event_name]))
            edt.setPlaceholderText(get_msg("sound_default_label"))
            btn.setText(get_msg("btn_browse"))
        self._btn_reset_sounds.setText(get_msg("btn_reset_sounds"))

        # Onglet Raccourcis & Mode
        self._lbl_record_mode.setText(get_msg("lbl_record_mode"))
        self._relabel_combo_items(
            self._cmb_record_mode,
            {"hold": "mode_hold", "toggle": "mode_toggle"},
        )
        self._lbl_hotkey.setText(get_msg("lbl_hotkey"))
        if self._btn_capture_hotkey.isEnabled():
            self._btn_capture_hotkey.setText(get_msg("btn_capture_hotkey"))
        self._btn_clear_hk.setText(get_msg("btn_clear"))
        self._lbl_gamepad.setText(get_msg("lbl_gamepad"))
        if self._btn_capture_gamepad.isEnabled():
            self._btn_capture_gamepad.setText(get_msg("btn_capture_gamepad"))
        self._btn_clear_gp.setText(get_msg("btn_clear"))
        self._grp_command_mode.setTitle(get_msg("grp_command_mode"))
        self._chk_magic_phrase.setText(get_msg("lbl_magic_phrase_enabled"))
        self._lbl_magic_phrase.setText(get_msg("lbl_magic_phrase"))
        self._lbl_command_timeout.setText(get_msg("lbl_command_timeout"))

        # Onglet Dictionnaire & Modération
        self._grp_personal_dict.setTitle(get_msg("grp_personal_dict"))
        self._tbl_dict.setHorizontalHeaderLabels(
            [get_msg("col_wrong"), get_msg("col_correct"), get_msg("col_case_sensitive")]
        )
        self._tbl_dict.setToolTip(get_msg("tooltip_table_editable"))
        self._btn_add_dict.setText(get_msg("btn_add_row"))
        self._btn_edit_dict.setText(get_msg("btn_edit_row"))
        self._btn_del_dict.setText(get_msg("btn_remove_row"))

        self._grp_moderation.setTitle(get_msg("grp_moderation"))
        self._chk_moderation_enabled.setText(get_msg("lbl_moderation_enabled"))
        self._lbl_moderation_mode.setText(get_msg("lbl_moderation_mode"))
        self._relabel_combo_items(
            self._cmb_moderation_mode,
            {"mask": "mod_mask", "replace": "mod_replace", "block": "mod_block"},
        )
        self._btn_update_mod_base.setText(get_msg("btn_update_mod_base"))
        self._update_mod_base_status_label()
        self._tbl_filters.setHorizontalHeaderLabels(
            [
                get_msg("col_category"),
                get_msg("col_pattern"),
                get_msg("col_is_regex"),
                get_msg("col_replacement"),
            ]
        )
        regex_hdr = self._tbl_filters.horizontalHeaderItem(2)
        if regex_hdr is not None:
            regex_hdr.setToolTip(get_msg("tooltip_advanced_pattern"))
        self._tbl_filters.setToolTip(get_msg("tooltip_table_editable"))
        self._btn_add_flt.setText(get_msg("btn_add_row"))
        self._btn_edit_flt.setText(get_msg("btn_edit_row"))
        self._btn_del_flt.setText(get_msg("btn_remove_row"))

        # Onglet Apparence
        self._grp_glass.setTitle(get_msg("grp_appearance_glass"))
        self._lbl_acrylic_opacity.setText(get_msg("lbl_acrylic_opacity"))
        self._lbl_accent_mode.setText(get_msg("lbl_accent_mode"))
        self._rad_accent_win.setText(get_msg("accent_windows"))
        self._rad_accent_custom.setText(get_msg("accent_custom"))
        self._btn_pick_color.setText(get_msg("btn_pick_color"))
        self._lbl_rainbow_speed.setText(get_msg("lbl_rainbow_speed"))
        self._lbl_rainbow_fast.setText(get_msg("rainbow_fast"))
        self._lbl_rainbow_balanced.setText(get_msg("rainbow_balanced"))
        self._lbl_rainbow_slow.setText(get_msg("rainbow_slow"))

        self._grp_bg.setTitle(get_msg("grp_appearance_bg"))
        self._chk_bg_image.setText(get_msg("lbl_bg_image_enabled"))
        self._lbl_bg_image_path.setText(get_msg("lbl_bg_image_path"))
        self._btn_browse_bg.setText(get_msg("btn_browse"))
        self._btn_clear_img.setText(get_msg("btn_clear"))
        self._lbl_bg_image_opacity.setText(get_msg("lbl_bg_image_opacity"))

        # Boutons bas + Aide
        self._btn_reset.setText(get_msg("btn_reset"))
        self._btn_cancel.setText(get_msg("btn_cancel"))
        self._btn_apply.setText(get_msg("btn_apply"))
        self._btn_save.setText(get_msg("btn_save"))
        self._help_panel.refresh_language()
