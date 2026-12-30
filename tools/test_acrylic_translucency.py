from __future__ import annotations

import argparse
import ctypes
import sys
import time
from pathlib import Path
from typing import Any

# Racine du dépôt (main.py, config.py, core/, ui/)
PACKAGE_ROOT = Path(__file__).resolve().parent.parent
if str(PACKAGE_ROOT) not in sys.path:
    sys.path.insert(0, str(PACKAGE_ROOT))

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000


def _ex_style(hwnd: int) -> int:
    try:
        user32 = ctypes.windll.user32
        user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.GetWindowLongW.restype = ctypes.c_long
        return int(user32.GetWindowLongW(int(hwnd), GWL_EXSTYLE)) & 0xFFFFFFFF
    except Exception:
        return 0


def _pump(app: Any, seconds: float = 0.45) -> None:
    app.processEvents()
    time.sleep(seconds)
    app.processEvents()


def _sample_point(screen: Any, logical_x: int, logical_y: int) -> tuple[int, int, int]:
    img = screen.grabWindow(0).toImage()
    dpr = float(screen.devicePixelRatio())
    px = int(round(logical_x * dpr))
    py = int(round(logical_y * dpr))
    col = img.pixelColor(px, py)
    return (col.red(), col.green(), col.blue())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Mesure réelle de la translucidité acrylique STTEvo+ : échantillonne des pixels "
            "écran sur un fond témoin coloré et compare ACRYLIC_OPACITY 0.12 vs 0.95."
        )
    )
    parser.parse_args(argv)

    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    if sys.platform != "win32":
        print("Test de translucidité réelle : ignoré hors Windows.")
        return 0

    from PyQt6.QtCore import QPoint, QRectF, Qt
    from PyQt6.QtGui import QColor, QPainter
    from PyQt6.QtWidgets import QApplication, QWidget

    from ui.acrylic import (
        compute_acrylic_tint_alpha,
        compute_dwm_gradient_alpha,
        configure_dwm_acrylic_window,
        paint_acrylic_backdrop,
        uses_native_win11_backdrop,
    )
    from ui.activity_state import COLOR_ACCENT_DEFAULT

    app = QApplication([sys.argv[0]])
    app.setQuitOnLastWindowClosed(False)
    screen = app.primaryScreen()
    area = screen.availableGeometry()

    errors: list[str] = []

    class _TestBackdrop(QWidget):
        """Fond témoin coloré (uni magenta ou bandes verticales magenta/vert)."""

        def __init__(self) -> None:
            super().__init__(None)
            self._stripes = False
            self.setWindowFlags(
                Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
                | Qt.WindowType.WindowDoesNotAcceptFocus
            )
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
            self.setGeometry(0, 0, 1200, 800)

        def set_stripes(self, stripes: bool) -> None:
            self._stripes = stripes
            self.update()

        def paintEvent(self, event) -> None:
            p = QPainter(self)
            if self._stripes:
                p.fillRect(self.rect(), QColor(0, 255, 0))
                x = 0
                while x < self.width():
                    p.fillRect(x, 0, 6, self.height(), QColor(255, 0, 255))
                    x += 12
            else:
                p.fillRect(self.rect(), QColor(255, 0, 255))
            p.end()

    class _ProbeWindow(QWidget):
        """Fenêtre sonde utilisant exactement le pipeline HUD (attributs + configure + paint)."""

        def __init__(self, opacity: float) -> None:
            super().__init__(None)
            self._opacity = opacity
            self.setWindowFlags(
                Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.Tool
                | Qt.WindowType.WindowStaysOnTopHint
                | Qt.WindowType.WindowDoesNotAcceptFocus
            )
            self.setAttribute(
                Qt.WidgetAttribute.WA_TranslucentBackground,
                True,  # Force le canal alpha pour le flou SWCA
            )
            self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
            self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        def set_opacity_value(self, opacity: float) -> None:
            self._opacity = opacity
            self.update()

        def paintEvent(self, event) -> None:
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            paint_acrylic_backdrop(
                painter=p,
                rect=QRectF(self.rect()),
                acrylic_opacity=self._opacity,
                accent=QColor(COLOR_ACCENT_DEFAULT),
                etat="repos",
                is_muted=False,
            )
            p.end()

    def _free_point_in_window(window: QWidget) -> QPoint:
        child_rects: list[tuple[int, int, int, int]] = []
        for child in window.findChildren(QWidget):
            if child is window or not child.isVisible() or child.width() <= 1 or child.height() <= 1:
                continue
            tl = child.mapTo(window, QPoint(0, 0))
            child_rects.append((tl.x(), tl.y(), tl.x() + child.width(), tl.y() + child.height()))
        # Échantillonne autour du centre de la fenêtre (plus proche des bandes vertes/magentas)
        center_x, center_y = window.width() // 2, window.height() // 2
        for dx in range(-10, 11, 2):
            for dy in range(-10, 11, 2):
                x, y = center_x + dx, center_y + dy
                if not any(x0 <= x < x1 and y0 <= y < y1 for (x0, y0, x1, y1) in child_rects):
                    return QPoint(x, y)
        return QPoint(window.width() // 2, window.height() // 2)

    def _measure_window(
        label: str,
        window: QWidget,
        apply_opacity: Any,
        sample_point_local: QPoint,
        backdrop: _TestBackdrop,
    ) -> dict[float, tuple[int, int, int]]:
        results: dict[float, tuple[int, int, int]] = {}
        backdrop.set_stripes(False)
        _pump(app, 0.35)
        hwnd = int(window.winId())
        for op in (0.12, 0.72, 0.95):
            apply_opacity(op)
            _pump(app, 0.5)
            gp = window.mapToGlobal(sample_point_local)
            rgb = _sample_point(screen, gp.x(), gp.y())
            results[op] = rgb
            print(
                f"  {label} op={op:.2f} tint={compute_acrylic_tint_alpha(op):3d} "
                f"grad={compute_dwm_gradient_alpha(op):2d} → RGB{rgb}"
            )
        layered = bool(_ex_style(hwnd) & WS_EX_LAYERED)
        if uses_native_win11_backdrop() and (not layered):
            errors.append(f"{label}: WS_EX_LAYERED inactif sur Windows 11 (attendu WS_EX_LAYERED=True pour le flou SWCA avec canal alpha Qt)")
        if (not uses_native_win11_backdrop()) and (not layered):
            errors.append(f"{label}: WS_EX_LAYERED inactif sur Windows 10 (attendu layered)")

        r_low, g_low, b_low = results[0.12]
        r_mid, g_mid, b_mid = results[0.72]
        r_high, g_high, b_high = results[0.95]

        if not (r_low > r_mid > r_high):
            errors.append(
                f"{label}: opacité non monotone sur le canal R ({r_low} / {r_mid} / {r_high})"
            )
            print(f"  DEBUG: r_low={r_low}, r_mid={r_mid}, r_high={r_high}")
        delta_r = r_low - r_high
        if delta_r < 15:
            errors.append(
                f"{label}: écart 0.12↔0.95 trop faible sur le canal R (Δ={delta_r}, seuil ≥ 15)"
            )
        for op, (r, g, b) in results.items():
            if not (r > g + 20 and b > g + 20):
                errors.append(
                    f"{label}: le fond témoin magenta ne transparaît pas à op={op:.2f} (RGB=({r},{g},{b}))"
                )

        # Vérification du flou : bandes magenta/vert 6 px derrière la fenêtre → la ligne
        # échantillonnée doit être lissée (variation faible) au lieu d'alterner.
        apply_opacity(0.12)
        backdrop.set_stripes(True)
        _pump(app, 0.5)
        samples: list[tuple[int, int, int]] = []
        center = window.mapToGlobal(sample_point_local)
        for dx in range(-70, 71, 7):
            samples.append(_sample_point(screen, center.x() + dx, center.y()))
        spreads = [
            max(s[i] for s in samples) - min(s[i] for s in samples) for i in range(3)
        ]
        max_spread = max(spreads)
        print(f"  {label} flou (bandes 6 px) : variation max par canal = {spreads} (seuil ≤ 25)")
        if max_spread > 25:
            errors.append(
                f"{label}: bandes non floutées derrière la vitre (variation={max_spread}, seuil ≤ 25)"
            )
        backdrop.set_stripes(False)
        _pump(app, 0.25)
        return results

    backdrop = _TestBackdrop()
    backdrop.show()
    _pump(app, 0.45)

    print("=== Test de translucidité réelle STTEvo+ ===")
    print(f"Build Windows : {getattr(sys.getwindowsversion(), 'build', 0)} | DPR écran : {screen.devicePixelRatio()}")

    # --- Phase 1 : sonde reproduisant exactement le pipeline HUD ---
    probe = _ProbeWindow(0.12)
    probe.setFixedSize(260, 80)
    probe.move(area.center().x() - 130, area.center().y() - 40)
    probe.show()
    _pump(app, 0.15)
    probe_hwnd = int(probe.winId())
    apply_probe = lambda op: (  # noqa: E731
        configure_dwm_acrylic_window(
            probe_hwnd, rounded_corners=False, no_activate=True, acrylic_opacity=op
        ),
        probe.set_opacity_value(op),
    )
    if not configure_dwm_acrylic_window(
        probe_hwnd, rounded_corners=False, no_activate=True, acrylic_opacity=0.12
    ):
        errors.append("Sonde: configure_dwm_acrylic_window() a retourné False")
    print("Sonde (pipeline HUD, pixel central) :")
    _measure_window(
        "sonde",
        probe,
        apply_probe,
        QPoint(probe.width() // 2, probe.height() // 2),
        backdrop,
    )

    # --- Phase 2 : vraie fenêtre HUD (HudDrawerWindow) sur fond témoin ---
    from config import update_config
    from ui.activity_state import ActivityState
    from ui.hud import HudDrawerWindow

    # Le fond témoin est caché par la fenêtre HUD (topmost), donc on le crée en premier
    backdrop.set_stripes(True)
    backdrop.show()
    _pump(app, 0.35)
    print("Fond témoin créé et visible")
    _pump(app, 0.15)

    state = ActivityState()
    state.set_etat("repos")
    drawer = HudDrawerWindow(state)
    drawer.setFixedSize(300, 84)
    drawer.move(area.center().x() - 150, area.center().y() - 42)
    drawer.show()
    _pump(app, 0.2)
    # Le fond témoin doit être en dessous de la fenêtre HUD
    backdrop.stackUnder(drawer)
    _pump(app, 0.15)
    drawer_hwnd = int(drawer.winId())

    def _apply_drawer(op: float) -> None:
        update_config({"ACRYLIC_OPACITY": float(op)}, save=False, notify=False)
        configure_dwm_acrylic_window(
            drawer_hwnd, rounded_corners=False, no_activate=True, acrylic_opacity=float(op)
        )
        drawer.update()

    free_local = _free_point_in_window(drawer)
    print(f"HUD réel (HudDrawerWindow, point libre local x={free_local.x()}, y={free_local.y()}) :")
    _measure_window("HUD", drawer, _apply_drawer, free_local, backdrop)

    # Nettoyage
    try:
        drawer.close()
        drawer.deleteLater()
        probe.close()
        probe.deleteLater()
        backdrop.close()
        backdrop.deleteLater()
        _pump(app, 0.2)
    except Exception:
        pass

    print("")
    if errors:
        print("ÉCHEC :")
        for err in errors:
            print(f"  - {err}")
        return 1
    print("Résultat : OK — le fond témoin coloré transparaît à travers le flou et l'écart 0.12↔0.95 est net.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
