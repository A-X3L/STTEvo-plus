from __future__ import annotations

import ctypes
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Racine du package Python (speech_to_translate/), où résident ui/, core/, config.py et main.py
PACKAGE_ROOT = Path(__file__).resolve().parent.parent
if str(PACKAGE_ROOT) not in sys.path:
    sys.path.insert(0, str(PACKAGE_ROOT))

REPORT_PATH = Path(__file__).resolve().parent / "diag_dwm_report.txt"

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080

DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_SYSTEMBACKDROP_TYPE = 38

_HRESULT_NAMES: dict[int, str] = {
    0x00000000: "S_OK",
    0x00000001: "S_FALSE",
    0x80004001: "E_NOTIMPL",
    0x80004005: "E_FAIL",
    0x80070005: "E_ACCESSDENIED",
    0x80070006: "E_HANDLE",
    0x80070057: "E_INVALIDARG",
    0x80263001: "DWM_E_COMPOSITIONDISABLED",
}

_CORNER_LABELS: dict[int, str] = {
    0: "DEFAULT",
    1: "DONOTROUND",
    2: "ROUND",
    3: "ROUNDSMALL",
}

_BACKDROP_LABELS: dict[int, str] = {
    0: "AUTO",
    1: "NONE",
    2: "MAINWINDOW (Mica)",
    3: "TRANSIENTWINDOW (Acrylic)",
    4: "TABBEDWINDOW (MicaAlt)",
}


def _fmt_hresult(hr_u32: int | None) -> str:
    if hr_u32 is None:
        return "NON APPELÉ"
    name = _HRESULT_NAMES.get(hr_u32, "ERROR" if (hr_u32 & 0x80000000) else "OK")
    return f"0x{hr_u32:08X} ({name})"


@dataclass
class _SetCallTrace:
    configure_returned: bool = False
    dwm_set_attrs: dict[int, int] = field(default_factory=dict)
    dwm_extend_frame_hr: int | None = None
    swca_called: bool = False
    swca_result: bool | None = None
    swca_raw_ret: int | None = None
    exception_msg: str | None = None


class _DllProxy:
    """Proxy transparent autour d'une WinDLL pour capturer les retours réels sans modifier ui/acrylic.py."""

    def __init__(self, target_dll: Any, hook_map: dict[str, Any]) -> None:
        self._target = target_dll
        self._hooks = hook_map

    def __getattr__(self, name: str) -> Any:
        real_attr = getattr(self._target, name)
        hook = self._hooks.get(name)
        if hook is None:
            return real_attr

        def _wrapped(*args: Any, **kwargs: Any) -> Any:
            ret = real_attr(*args, **kwargs)
            hook(args, ret)
            return ret

        return _wrapped


def _run_configure_and_trace(
    hwnd: int,
    rounded_corners: bool,
    acrylic_opacity: float,
) -> _SetCallTrace:
    from ui.acrylic import configure_dwm_acrylic_window

    trace = _SetCallTrace()
    if sys.platform != "win32":
        trace.configure_returned = configure_dwm_acrylic_window(
            hwnd,
            rounded_corners=rounded_corners,
            no_activate=True,
            acrylic_opacity=acrylic_opacity,
        )
        return trace

    try:
        real_dwmapi = ctypes.windll.dwmapi
        real_user32 = ctypes.windll.user32

        def _on_dwm_set_attr(args: tuple[Any, ...], ret: Any) -> None:
            if len(args) >= 2:
                try:
                    attr_id = int(args[1])
                    trace.dwm_set_attrs[attr_id] = int(ret) & 0xFFFFFFFF
                except Exception:
                    pass

        def _on_dwm_extend(_args: tuple[Any, ...], ret: Any) -> None:
            try:
                trace.dwm_extend_frame_hr = int(ret) & 0xFFFFFFFF
            except Exception:
                pass

        def _on_swca(_args: tuple[Any, ...], ret: Any) -> None:
            trace.swca_called = True
            try:
                raw = int(ret)
                trace.swca_raw_ret = raw
                trace.swca_result = bool(raw)
            except Exception:
                trace.swca_result = bool(ret)

        proxy_dwmapi = _DllProxy(
            real_dwmapi,
            {
                "DwmSetWindowAttribute": _on_dwm_set_attr,
                "DwmExtendFrameIntoClientArea": _on_dwm_extend,
            },
        )
        proxy_user32 = _DllProxy(
            real_user32,
            {
                "SetWindowCompositionAttribute": _on_swca,
            },
        )

        orig_dwmapi = ctypes.windll.__dict__.get("dwmapi", real_dwmapi)
        orig_user32 = ctypes.windll.__dict__.get("user32", real_user32)
        ctypes.windll.__dict__["dwmapi"] = proxy_dwmapi
        ctypes.windll.__dict__["user32"] = proxy_user32
        try:
            trace.configure_returned = configure_dwm_acrylic_window(
                hwnd,
                rounded_corners=rounded_corners,
                no_activate=True,
                acrylic_opacity=acrylic_opacity,
            )
        finally:
            ctypes.windll.__dict__["dwmapi"] = orig_dwmapi
            ctypes.windll.__dict__["user32"] = orig_user32
    except Exception as exc:
        trace.exception_msg = str(exc)
    return trace


def _get_windows_build() -> str:
    try:
        ver = sys.getwindowsversion()  # type: ignore[attr-defined]
        return f"{ver.build} (Windows {ver.major}.{ver.minor})"
    except Exception:
        return f"N/A (plateforme={sys.platform})"


def _query_window_meta(hwnd: int) -> tuple[str, str, bool | None]:
    if sys.platform != "win32" or not hwnd:
        return ("N/A", "N/A", None)
    try:
        user32 = ctypes.windll.user32
        cls_buf = ctypes.create_unicode_buffer(256)
        title_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls_buf, 256)
        user32.GetWindowTextW(hwnd, title_buf, 256)
        visible = bool(user32.IsWindowVisible(hwnd))
        return (cls_buf.value or "<vide>", title_buf.value or "<vide>", visible)
    except Exception as exc:
        return (f"<erreur: {exc}>", "<erreur>", None)


def _query_dwm_attribute(hwnd: int, attr_id: int, c_type: Any) -> tuple[bool, int]:
    if sys.platform != "win32" or not hwnd:
        return (False, 0x80004001)
    try:
        val = c_type(0)
        hr = int(
            ctypes.windll.dwmapi.DwmGetWindowAttribute(
                hwnd,
                attr_id,
                ctypes.byref(val),
                ctypes.sizeof(val),
            )
        )
        hr_u32 = hr & 0xFFFFFFFF
        if hr_u32 == 0:
            return (True, int(val.value))
        return (False, hr_u32)
    except Exception:
        return (False, 0x80004005)


def _query_ex_style(hwnd: int) -> int | None:
    if sys.platform != "win32" or not hwnd:
        return None
    try:
        raw = int(ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE))
        return raw & 0xFFFFFFFF
    except Exception:
        return None


def _format_window_report(
    window_name: str,
    mode_label: str,
    rounded_corners: bool,
    hwnd: int,
    trace: _SetCallTrace,
) -> list[str]:
    from ctypes import wintypes

    lines: list[str] = []
    win_build = _get_windows_build()
    cls_name, title, visible = _query_window_meta(hwnd)

    lines.append(f"=== {window_name} [{mode_label}] (HWND 0x{hwnd:08X}) ===")
    lines.append(f"Windows build          : {win_build}")
    lines.append(f'Classe / Titre         : "{cls_name}" / "{title}"')
    lines.append(f"Visible                : {visible} (IsWindowVisible)")
    lines.append(f"configure_dwm_acrylic  : {trace.configure_returned}")
    if trace.exception_msg:
        lines.append(f"Erreur capture trace   : {trace.exception_msg}")

    lines.append("")
    lines.append("--- HRESULT des appels Set ---")
    lines.append(
        "DwmSetWindowAttribute(DWMWA_USE_IMMERSIVE_DARK_MODE=20)    : "
        + _fmt_hresult(trace.dwm_set_attrs.get(DWMWA_USE_IMMERSIVE_DARK_MODE))
    )
    lines.append(
        "DwmSetWindowAttribute(DWMWA_WINDOW_CORNER_PREFERENCE=33)   : "
        + _fmt_hresult(trace.dwm_set_attrs.get(DWMWA_WINDOW_CORNER_PREFERENCE))
    )
    lines.append(
        "DwmSetWindowAttribute(DWMWA_SYSTEMBACKDROP_TYPE=38)        : "
        + _fmt_hresult(trace.dwm_set_attrs.get(DWMWA_SYSTEMBACKDROP_TYPE))
    )
    lines.append(
        "DwmExtendFrameIntoClientArea(-1,-1,-1,-1)                  : "
        + _fmt_hresult(trace.dwm_extend_frame_hr)
    )
    if trace.swca_called:
        swca_txt = f"{trace.swca_result} (ret={trace.swca_raw_ret}, exécuté)"
    else:
        swca_txt = "False (NON EXÉCUTÉ — court-circuité)"
    lines.append(f"SetWindowCompositionAttribute(ACCENT_ENABLE_ACRYLICBLURBEHIND) : {swca_txt}")

    lines.append("")
    lines.append("--- Lecture des attributs effectifs (DwmGetWindowAttribute) ---")
    if sys.platform == "win32":
        ok_dark, val_dark = _query_dwm_attribute(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, wintypes.BOOL)
        if ok_dark:
            lines.append(f"DWMWA_USE_IMMERSIVE_DARK_MODE   : {val_dark} (attendu 1)")
        else:
            lines.append(f"DWMWA_USE_IMMERSIVE_DARK_MODE   : non gettable (retourne {_fmt_hresult(val_dark)})")

        expected_corner = "2 = ROUND" if rounded_corners else "1 = DONOTROUND"
        ok_corner, val_corner = _query_dwm_attribute(hwnd, DWMWA_WINDOW_CORNER_PREFERENCE, wintypes.DWORD)
        if ok_corner:
            c_lbl = _CORNER_LABELS.get(val_corner, "INCONNU")
            lines.append(f"DWMWA_WINDOW_CORNER_PREFERENCE  : {val_corner} ({c_lbl}, attendu {expected_corner})")
        else:
            lines.append(f"DWMWA_WINDOW_CORNER_PREFERENCE  : non gettable (retourne {_fmt_hresult(val_corner)})")

        ok_bd, val_bd = _query_dwm_attribute(hwnd, DWMWA_SYSTEMBACKDROP_TYPE, wintypes.DWORD)
        if ok_bd:
            b_lbl = _BACKDROP_LABELS.get(val_bd, "INCONNU")
            lines.append(f"DWMWA_SYSTEMBACKDROP_TYPE       : {val_bd} ({b_lbl}, attendu 1 = NONE)")
        else:
            lines.append(f"DWMWA_SYSTEMBACKDROP_TYPE       : non gettable (retourne {_fmt_hresult(val_bd)})")
    else:
        lines.append("DwmGetWindowAttribute           : N/A (hors Windows)")

    lines.append("")
    lines.append("--- Styles étendus (GetWindowLongW GWL_EXSTYLE) ---")
    ex_style = _query_ex_style(hwnd)
    if ex_style is not None:
        is_layered = bool(ex_style & WS_EX_LAYERED)
        is_noact = bool(ex_style & WS_EX_NOACTIVATE)
        is_tool = bool(ex_style & WS_EX_TOOLWINDOW)
        lines.append(f"WS_EX_LAYERED (0x00080000)     : {is_layered}   ← CRITIQUE")
        lines.append(f"WS_EX_NOACTIVATE (0x08000000)  : {is_noact}")
        lines.append(f"WS_EX_TOOLWINDOW (0x00000080)  : {is_tool}")
        lines.append(f"ExStyle brut (hex)             : 0x{ex_style:08X}")
    else:
        is_layered = False
        lines.append("WS_EX_LAYERED (0x00080000)     : N/A (hors Windows)")

    lines.append("")
    lines.append("--- Verdict ---")
    if sys.platform != "win32":
        lines.append("Plateforme non-Windows : exécuter `python tools/diag_dwm.py` sur Windows 11 pour le diagnostic DWM réel.")
    else:
        lines.append(f"Layered actif ?         : {'OUI' if is_layered else 'NON'}")
        if is_layered:
            lines.append("Si OUI → WS_EX_LAYERED actif : le flou SWCA fonctionne avec le canal alpha Qt.")
            if trace.swca_called and trace.swca_result:
                lines.append("→ OK : SetWindowCompositionAttribute(ACCENT_ENABLE_ACRYLICBLURBEHIND) exécuté et accepté (flou temps réel).")
            elif trace.swca_called and not trace.swca_result:
                lines.append("→ ANOMALIE : SetWindowCompositionAttribute a été exécuté mais a retourné False.")
            else:
                lines.append("→ ANOMALIE : SetWindowCompositionAttribute n'a PAS été exécuté.")
        else:
            lines.append("Si NON → WS_EX_LAYERED inactif : le canal alpha Qt n'existe pas, le flou SWCA ne peut pas fonctionner.")
            hr_bd = trace.dwm_set_attrs.get(DWMWA_SYSTEMBACKDROP_TYPE)
            if hr_bd == 0x80070057:
                lines.append("→ ATTENTION : DWMWA_SYSTEMBACKDROP_TYPE a retourné E_INVALIDARG (0x80070057) — Windows trop ancien ou type invalide.")
            elif hr_bd == 0:
                lines.append("→ OK : DWMWA_SYSTEMBACKDROP_TYPE=1 (NONE) accepté : pas de matériau « Background Acrylic » superposé.")
            if trace.swca_called and trace.swca_result:
                lines.append("→ OK : SetWindowCompositionAttribute(ACCENT_ENABLE_ACRYLICBLURBEHIND) exécuté et accepté.")
            elif trace.swca_called and not trace.swca_result:
                lines.append("→ ANOMALIE : SetWindowCompositionAttribute a été exécuté mais a retourné False.")
            else:
                lines.append("→ ANOMALIE : SetWindowCompositionAttribute n'a PAS été exécuté.")

    lines.append("")
    return lines


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    if sys.platform != "win32":
        msg = (
            "=== Diagnostic DWM STTEvo+ ===\n"
            f"Plateforme détectée : {sys.platform}\n"
            "Ce script inspecte les API Win32/DWM natives (dwmapi.dll / user32.dll) "
            "et doit être exécuté sur Windows 11 : python tools/diag_dwm.py\n"
        )
        print(msg)
        try:
            REPORT_PATH.write_text(msg, encoding="utf-8")
        except Exception:
            pass
        return 0

    from PyQt6.QtWidgets import QApplication

    from config import get_config, load_config
    from ui.activity_state import ActivityState
    from ui.hud import HudDrawerWindow, HudTabWindow

    load_config()
    acrylic_opacity = float(get_config("ACRYLIC_OPACITY", 0.72))

    app = QApplication([sys.argv[0]])
    state = ActivityState()
    state.set_etat("repos")

    drawer = HudDrawerWindow(state)
    tab = HudTabWindow(state)

    report_lines: list[str] = [
        "================================================================",
        "Diagnostic DWM autonome — STTEvo+ (lecture seule sur ui/acrylic.py)",
        f"ACRYLIC_OPACITY configuré : {acrylic_opacity:.2f}",
        "================================================================",
        "",
    ]

    try:
        modes = [
            ("Ancré (rounded_corners=False)", False),
            ("Flottant (rounded_corners=True)", True),
        ]

        for mode_label, rounded in modes:
            # 1) HudDrawerWindow
            drawer.setFixedSize(236, 48)
            drawer.move(120, 120)
            drawer.show()
            app.processEvents()
            drawer_hwnd = int(drawer.winId())
            drawer_trace = _run_configure_and_trace(
                hwnd=drawer_hwnd,
                rounded_corners=rounded,
                acrylic_opacity=acrylic_opacity,
            )
            app.processEvents()
            report_lines.extend(
                _format_window_report(
                    window_name="HudDrawerWindow",
                    mode_label=mode_label,
                    rounded_corners=rounded,
                    hwnd=drawer_hwnd,
                    trace=drawer_trace,
                )
            )

            # 2) HudTabWindow
            tab.setFixedSize(62, 16)
            tab.move(207, 168)
            tab.show()
            app.processEvents()
            tab_hwnd = int(tab.winId())
            tab_trace = _run_configure_and_trace(
                hwnd=tab_hwnd,
                rounded_corners=rounded,
                acrylic_opacity=acrylic_opacity,
            )
            app.processEvents()
            report_lines.extend(
                _format_window_report(
                    window_name="HudTabWindow",
                    mode_label=mode_label,
                    rounded_corners=rounded,
                    hwnd=tab_hwnd,
                    trace=tab_trace,
                )
            )
    finally:
        try:
            drawer._wave.stop()
        except Exception:
            pass
        try:
            drawer.close()
        except Exception:
            pass
        try:
            tab.close()
        except Exception:
            pass
        try:
            app.processEvents()
            app.quit()
        except Exception:
            pass

    output = "\n".join(report_lines)
    print(output)
    try:
        REPORT_PATH.write_text(output, encoding="utf-8")
        print(f"[Rapport enregistré dans : {REPORT_PATH}]")
    except Exception as exc:
        print(f"[Avertissement] Impossible d'écrire {REPORT_PATH} : {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
