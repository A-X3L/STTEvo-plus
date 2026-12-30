from __future__ import annotations

import os
import sys

from config import (
    detect_legacy_azure_config,
    ensure_directories,
    get_config,
    get_msg,
    hud_bridge,
    load_config,
    log_msg,
    migrate_legacy_azure_config,
    set_config,
)


def _is_headless_environment() -> bool:
    if sys.platform == "win32":
        return False
    return not os.environ.get("DISPLAY") and not os.environ.get("QT_QPA_PLATFORM")


def _acquire_windows_single_instance():
    if sys.platform != "win32":
        return None
    try:
        from ctypes import windll

        mutex = windll.kernel32.CreateMutexW(None, False, "Global\\SpeechToTranslateSingletonMutex")
        ERROR_ALREADY_EXISTS = 183
        if windll.kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
            return False
        return mutex
    except Exception:
        return None


def main() -> int:
    load_config()
    ensure_directories()

    if "--check" in sys.argv or _is_headless_environment():
        if detect_legacy_azure_config():
            migrate_legacy_azure_config("gemini")
        log_msg(
            "Mode headless/vérification détecté : validation statique OK, boucle GUI et écouteurs matériels ignorés.",
            level="INFO",
        )
        return 0

    singleton = _acquire_windows_single_instance()
    if singleton is False:
        log_msg("Speech to Translate est déjà en cours d'exécution.", level="WARN")
        return 0

    from PyQt6.QtWidgets import QApplication, QMessageBox

    from core.api import get_command_mode_manager
    from core.audio import get_windows_mic_volume
    from core.inputs import GlobalInputManager
    from core.text_processing import ensure_moderation_base_async
    from ui.activity_state import ActivityState
    from ui.hud import HudWindow, TrayController, create_app_icon
    from ui.language_dialog import LanguageDialog
    from ui.settings import SettingsWindow

    app = QApplication(sys.argv)
    app.setApplicationName(get_msg("app_name"))
    from PyQt6.QtGui import QIcon as _QIcon
    from config import ASSETS_DIR as _ASSETS_DIR
    _icon_path = _ASSETS_DIR / "icons" / "STTEvo+.ico"
    app.setWindowIcon(_QIcon(str(_icon_path)) if _icon_path.exists() else create_app_icon())
    app.setQuitOnLastWindowClosed(False)

    should_open_engines_tab = False
    if detect_legacy_azure_config():
        box = QMessageBox()
        box.setWindowTitle(get_msg("azure_migration_title"))
        box.setText(get_msg("azure_migration_body"))
        box.setIcon(QMessageBox.Icon.Information)
        btn_gem = box.addButton(get_msg("azure_migration_gemini"), QMessageBox.ButtonRole.AcceptRole)
        btn_groq = box.addButton(get_msg("azure_migration_groq"), QMessageBox.ButtonRole.ActionRole)
        box.setDefaultButton(btn_gem)
        box.exec()
        chosen = "groq" if box.clickedButton() == btn_groq else "gemini"
        migrate_legacy_azure_config(chosen)
        key_field = "GROQ_API_KEY" if chosen == "groq" else "GEMINI_API_KEY"
        if not str(get_config(key_field, "")).strip():
            should_open_engines_tab = True

    win_vol = get_windows_mic_volume()
    if win_vol is not None:
        set_config("MIC_WINDOWS_VOLUME", int(win_vol), save=False, notify=False)
    ensure_moderation_base_async(force=False)

    activity_state = ActivityState()
    hud = HudWindow(activity_state)
    tray = TrayController(hud)
    input_manager = GlobalInputManager()

    settings_win: SettingsWindow | None = None
    lang_dialog: LanguageDialog | None = None

    def _ensure_settings_window() -> SettingsWindow:
        nonlocal settings_win
        if settings_win is None:
            settings_win = SettingsWindow(input_manager=input_manager)
        return settings_win

    def open_settings() -> None:
        win = _ensure_settings_window()
        win.open_tab(0)
        win.show()
        win.raise_()
        win.activateWindow()

    def open_help() -> None:
        win = _ensure_settings_window()
        win.open_help_tab()
        win.show()
        win.raise_()
        win.activateWindow()

    def open_lang_dialog() -> None:
        nonlocal lang_dialog
        lang_dialog = LanguageDialog()
        lang_dialog.exec()

    def toggle_hud_visibility() -> None:
        if hud.isVisible():
            hud.hide()
        else:
            hud.show()

    def cleanup_and_quit() -> None:
        get_command_mode_manager().stop()
        input_manager.stop()
        hud.stop()
        tray.hide()
        app.quit()

    hud_bridge.open_settings_requested.connect(open_settings)
    hud_bridge.open_help_requested.connect(open_help)
    hud_bridge.open_lang_dialog_requested.connect(open_lang_dialog)
    hud_bridge.toggle_hud_visibility_requested.connect(toggle_hud_visibility)
    hud_bridge.quit_requested.connect(cleanup_and_quit)

    app.aboutToQuit.connect(input_manager.stop)
    app.aboutToQuit.connect(get_command_mode_manager().stop)

    hud.show()
    input_manager.start()
    if should_open_engines_tab:
        win = _ensure_settings_window()
        win.open_tab(1)
        win.show()
        win.raise_()
        win.activateWindow()
    log_msg("Speech to Translate Evolution+ démarré.", level="INFO")
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
