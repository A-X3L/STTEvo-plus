from __future__ import annotations

import argparse
import ctypes
import gc
import sys
import threading
import time
from pathlib import Path
from typing import Any

# Racine du dépôt (main.py, config.py, core/, ui/)
PACKAGE_ROOT = Path(__file__).resolve().parent.parent
if str(PACKAGE_ROOT) not in sys.path:
    sys.path.insert(0, str(PACKAGE_ROOT))

CONFIG_PATH = PACKAGE_ROOT / "config.json"

DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_SYSTEMBACKDROP_TYPE = 38
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000


def _query_dwm_attribute(hwnd: int, attr_id: int, c_type: Any) -> tuple[bool, int]:
    try:
        dwmapi = ctypes.windll.dwmapi
        get_attr = dwmapi.DwmGetWindowAttribute
        get_attr.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint32]
        get_attr.restype = ctypes.c_long
        val = c_type(0)
        hr = int(get_attr(int(hwnd), int(attr_id), ctypes.byref(val), ctypes.sizeof(val)))
        if (hr & 0xFFFFFFFF) == 0:
            return True, int(val.value)
        return False, hr & 0xFFFFFFFF
    except Exception:
        return False, 0x80004005


def _get_ex_style(hwnd: int) -> int:
    try:
        user32 = ctypes.windll.user32
        get_long = user32.GetWindowLongW
        get_long.argtypes = [ctypes.c_void_p, ctypes.c_int]
        get_long.restype = ctypes.c_long
        return int(get_long(int(hwnd), GWL_EXSTYLE)) & 0xFFFFFFFF
    except Exception:
        return 0


def _verify_acrylic_surface(
    hwnd: int,
    *,
    label: str,
    rounded: bool,
    acrylic_opacity: float,
    build: int,
    errors: list[str],
) -> None:
    from ui.acrylic import compute_dwm_gradient_alpha, configure_dwm_acrylic_window

    ok = configure_dwm_acrylic_window(
        int(hwnd),
        rounded_corners=rounded,
        no_activate=True,
        acrylic_opacity=acrylic_opacity,
    )
    if not ok:
        errors.append(f"{label}: configure_dwm_acrylic_window() a retourné False")

    if build >= 22621:
        ex_style = _get_ex_style(hwnd)
        if not (ex_style & WS_EX_LAYERED):
            errors.append(
                f"{label}: WS_EX_LAYERED inactif sur Windows 11 "
                "(attendu WS_EX_LAYERED=True pour le flou SWCA temps réel avec canal alpha Qt)"
            )

        ok_dark, val_dark = _query_dwm_attribute(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.c_int)
        if not ok_dark or val_dark != 1:
            errors.append(f"{label}: DWMWA_USE_IMMERSIVE_DARK_MODE={val_dark} (attendu 1)")

        expected_corner = 2 if rounded else 1
        ok_corner, val_corner = _query_dwm_attribute(
            hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.c_uint32
        )
        if not ok_corner or val_corner != expected_corner:
            errors.append(
                f"{label}: DWMWA_WINDOW_CORNER_PREFERENCE={val_corner} "
                f"(attendu {expected_corner})"
            )

        # Le flou temps réel est porté par SWCA sur fenêtre WS_EX_LAYERED (Windows 11) ou layered
        # (Windows 10). DWMSBT_TRANSIENTWINDOW est neutralisé (NONE = 1).
        ok_backdrop, val_backdrop = _query_dwm_attribute(
            hwnd, DWMWA_SYSTEMBACKDROP_TYPE, ctypes.c_uint32
        )
        if not ok_backdrop or val_backdrop != 1:
            errors.append(
                f"{label}: DWMWA_SYSTEMBACKDROP_TYPE={val_backdrop} (attendu 1 = NONE, flou SWCA temps réel)"
            )
    else:
        # Windows 10 : le chemin SetWindowCompositionAttribute porte l'acrylique.
        gradient_alpha = compute_dwm_gradient_alpha(acrylic_opacity)
        if gradient_alpha <= 0:
            errors.append(f"{label}: gradient SWCA nul (alpha={gradient_alpha})")
        ex_style = _get_ex_style(hwnd)
        if not (ex_style & WS_EX_LAYERED):
            errors.append(f"{label}: WS_EX_LAYERED inactif sur Windows 10")


def _com_worker(stop_event: threading.Event, errors: list[str]) -> None:
    from core import api, audio

    while not stop_event.is_set():
        try:
            audio.get_windows_mic_volume()
            api.adjust_system_volume(0.0)
        except Exception as exc:
            errors.append(f"Thread COM volume: {exc}")
        stop_event.wait(0.05)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Test de stabilité d'exécution réelle STTEvo+ (HUD, Centre de Contrôle, volume COM)."
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=10.0,
        help="Durée du test en secondes (défaut: 10)",
    )
    args = parser.parse_args(argv)
    duration = max(1.0, float(args.duration))

    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    if sys.platform != "win32":
        print("Test de stabilité STTEvo+ : ignoré hors Windows.")
        return 0

    original_config_bytes = CONFIG_PATH.read_bytes() if CONFIG_PATH.exists() else None

    from config import load_config, update_config
    import config as config_module

    load_config()
    original_write_config = config_module._write_config_file
    # Le test déplace les curseurs (qui demandent save=True) sans altérer config.json.
    config_module._write_config_file = lambda *args, **kwargs: None

    update_config(
        {
            "DOCK_EDGE": "top",
            "HUD_MODE": "docked_expanded",
            "ACRYLIC_OPACITY": 0.72,
            "BG_IMAGE_ENABLED": False,
        },
        save=False,
        notify=False,
    )

    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QApplication

    from core import api, audio
    from ui.activity_state import ActivityState
    from ui.hud import HudWindow
    from ui.settings import SettingsWindow

    build = int(getattr(sys.getwindowsversion(), "build", 0))
    acrylic_opacity = float(config_module.get_config("ACRYLIC_OPACITY", 0.72))
    errors: list[str] = []

    app = QApplication([sys.argv[0]])
    app.setQuitOnLastWindowClosed(False)

    original_mic_volume = audio.get_windows_mic_volume()

    state = ActivityState()
    state.set_etat("repos")
    hud = HudWindow(state)
    hud.show()
    app.processEvents()

    drawer = hud._drawer
    tab = hud._tab
    drawer_hwnd = int(drawer.winId())
    tab_hwnd = int(tab.winId())

    _verify_acrylic_surface(
        drawer_hwnd,
        label="HudDrawerWindow ancré",
        rounded=False,
        acrylic_opacity=acrylic_opacity,
        build=build,
        errors=errors,
    )
    _verify_acrylic_surface(
        drawer_hwnd,
        label="HudDrawerWindow flottant",
        rounded=True,
        acrylic_opacity=acrylic_opacity,
        build=build,
        errors=errors,
    )
    # Rétablit l'état ancré réel avant de laisser le HUD vivre.
    from ui.acrylic import configure_dwm_acrylic_window

    configure_dwm_acrylic_window(
        drawer_hwnd,
        rounded_corners=False,
        no_activate=True,
        acrylic_opacity=acrylic_opacity,
    )
    _verify_acrylic_surface(
        tab_hwnd,
        label="HudTabWindow",
        rounded=False,
        acrylic_opacity=acrylic_opacity,
        build=build,
        errors=errors,
    )

    # Exerce le ducking audio (COM render) une fois de façon séquentielle.
    try:
        with audio.AudioDucker(0.95):
            pass
    except Exception as exc:
        errors.append(f"AudioDucker: {exc}")

    # Ouvre le Centre de Contrôle (SettingsWindow) : get_windows_mic_volume() sur le thread UI.
    settings = SettingsWindow(input_manager=None)
    settings.show()
    app.processEvents()

    stop_event = threading.Event()
    workers = [
        threading.Thread(
            target=_com_worker,
            args=(stop_event, errors),
            name=f"stability_com_worker_{idx}",
            daemon=True,
        )
        for idx in range(2)
    ]
    for worker in workers:
        worker.start()

    original_vol = int(original_mic_volume) if original_mic_volume is not None else 50
    offsets = [0, -10, 10, -5, 5, -15, 15]
    ticks = {"count": 0}
    deadline = time.monotonic() + duration

    def _tick() -> None:
        now = time.monotonic()
        if now >= deadline:
            timer.stop()
            app.quit()
            return
        try:
            idx = ticks["count"]
            ticks["count"] = idx + 1
            target = max(1, min(100, original_vol + offsets[idx % len(offsets)]))
            if idx % 2 == 0:
                settings._sld_mic_win_vol.setValue(target)
            else:
                drawer._mic_vol_slider.setValue(target)

            if idx % 10 == 0:
                # Simule la lecture COM synchrone sur le thread UI (showEvent / load_from_config).
                audio.get_windows_mic_volume()

            if idx % 45 == 0 and idx > 0:
                # Réouverture logique du Centre de Contrôle (relecture config + volume micro).
                settings.load_from_config()

            app.processEvents()
        except Exception as exc:
            errors.append(f"Tick UI: {exc}")
            timer.stop()
            app.quit()

    timer = QTimer()
    timer.setInterval(60)
    timer.timeout.connect(_tick)
    timer.start()

    exec_rc = 0
    try:
        exec_rc = int(app.exec())
    finally:
        timer.stop()
        stop_event.set()
        for worker in workers:
            worker.join(timeout=2.0)

        # Attend les threads lancés par les curseurs (set_windows_mic_volume).
        join_deadline = time.monotonic() + 3.0
        while time.monotonic() < join_deadline:
            pending = [
                t
                for t in threading.enumerate()
                if t is not threading.current_thread()
                and t.name in ("settings_win_mic_vol", "hud_win_mic_vol")
                and t.is_alive()
            ]
            if not pending:
                break
            for t in pending:
                t.join(timeout=0.1)

        try:
            settings._mic_vol_timer.stop()
            settings.close()
            settings.deleteLater()
        except Exception:
            pass
        try:
            drawer._vol_apply_timer.stop()
            hud.stop()
        except Exception:
            pass
        try:
            app.processEvents()
        except Exception:
            pass

        # Restaure le volume micro matériel d'origine.
        if original_mic_volume is not None:
            audio.set_windows_mic_volume(int(original_mic_volume))

        config_module._write_config_file = original_write_config
        if original_config_bytes is not None:
            try:
                if CONFIG_PATH.read_bytes() != original_config_bytes:
                    CONFIG_PATH.write_bytes(original_config_bytes)
            except Exception:
                pass

        try:
            app.quit()
        except Exception:
            pass
        gc.collect()

    if exec_rc != 0:
        errors.append(f"QApplication.exec() a retourné {exec_rc}")

    print("=== Test de stabilité STTEvo+ ===")
    print(f"Durée                : {duration:.1f} s")
    print(f"Build Windows        : {build}")
    print(f"Volume micro initial : {original_mic_volume}")
    print(f"Ticks UI exécutés    : {ticks['count']}")
    print(f"Threads COM restants : {sum(1 for t in threading.enumerate() if t.name.startswith('stability_com_worker'))}")
    if errors:
        print("ÉCHEC :")
        for err in errors:
            print(f"  - {err}")
        return 1

    print("Résultat             : OK — aucune erreur de segmentation, code de sortie 0x00000000")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
