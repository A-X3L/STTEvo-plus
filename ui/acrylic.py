from __future__ import annotations

import ctypes
import logging
import sys
from ctypes import wintypes

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPen, QPixmap

_logger = logging.getLogger(__name__)

DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_SYSTEMBACKDROP_TYPE = 38

DWMWCP_DEFAULT = 0
DWMWCP_DONOTROUND = 1
DWMWCP_ROUND = 2

DWMSBT_NONE = 1
DWMSBT_TRANSIENTWINDOW = 3  # Windows 11 « Background Acrylic » (dépend du fond d'écran, sans flou des fenêtres arrière)

WINDOWS_11_MIN_BUILD = 22621


class _MARGINS(ctypes.Structure):
    _fields_ = [
        ("cxLeftWidth", ctypes.c_int),
        ("cxRightWidth", ctypes.c_int),
        ("cyTopHeight", ctypes.c_int),
        ("cyBottomHeight", ctypes.c_int),
    ]


class _ACCENT_POLICY(ctypes.Structure):
    _fields_ = [
        ("AccentState", ctypes.c_int),
        ("AccentFlags", ctypes.c_int),
        ("GradientColor", ctypes.c_uint32),
        ("AnimationId", ctypes.c_int),
    ]


class _WINDOWCOMPOSITIONATTRIBDATA(ctypes.Structure):
    _fields_ = [
        ("Attribute", ctypes.c_int),
        ("Data", ctypes.POINTER(_ACCENT_POLICY)),
        ("SizeOfData", ctypes.c_size_t),
    ]


def compute_dwm_gradient_alpha(acrylic_opacity: float) -> int:
    """Alpha minimal très faible [1..10] envoyé à SetWindowCompositionAttribute pour laisser le flou DWM respirer."""
    norm = max(0.0, min(1.0, (float(acrylic_opacity) - 0.10) / 0.85))
    return int(round(1 + 9 * (norm ** 1.35))) or 1


def compute_acrylic_tint_alpha(acrylic_opacity: float) -> int:
    """Progression fidèle au pourcentage sur 0..255 : 0.10 -> ~12, 0.50 -> ~128, 0.95 -> ~242."""
    op = max(0.10, min(0.95, float(acrylic_opacity)))
    norm = (op - 0.10) / 0.85
    return int(round(12 + 230 * norm))


def compute_bg_image_opacity(bg_opacity: float) -> float:
    """Courbe non linéaire progressive pour l'opacité de l'image de fond [0.03..0.75]."""
    norm = max(0.0, min(1.0, (float(bg_opacity) - 0.05) / 0.80))
    return round(0.03 + 0.72 * (norm ** 1.45), 4)


def _build_dwm_gradient_abgr(acrylic_opacity: float) -> int:
    dwm_alpha = compute_dwm_gradient_alpha(acrylic_opacity)
    # Format ABGR (0xAABBGGRR) très léger sur base sombre #181a20 (alpha découplé du voile Qt)
    return (dwm_alpha << 24) | (0x20 << 16) | (0x1A << 8) | 0x18


# État SWCA Acrylic (ACCENT_ENABLE_ACRYLICBLURBEHIND).
ACCENT_STATE_ACRYLICBLURBEHIND = 4
# Flags SWCA de l'Acrylic : 0 (composition Acrylic standard). Le flag 2, employé pour les états
# non Acrylic (BLURBEHIND) dans les implémentations de référence, ajoute sur Windows 11 une
# couche sombre quasi opaque qui écrase le voile Qt à faible opacité (mesuré : fond blanc
# 255 -> ~73 même avec un alpha de gradient à 1). Avec flags 0, le flou SWCA est conservé et
# l'opacité perçue reste pilotée par le voile Qt (progression linéaire 0.10-0.95).
ACCENT_FLAGS_ACRYLIC = 0


def _build_accent_policy(acrylic_opacity: float) -> _ACCENT_POLICY:
    """Construit la politique SWCA Acrylic : état 4, flags 0, gradient sombre à alpha bas."""
    return _ACCENT_POLICY(
        ACCENT_STATE_ACRYLICBLURBEHIND,
        ACCENT_FLAGS_ACRYLIC,
        _build_dwm_gradient_abgr(acrylic_opacity),
        0,
    )


def uses_native_win11_backdrop() -> bool:
    """True sur Windows 11 (build >= 22621), où DWMSBT_TRANSIENTWINDOW est neutralisé au profit de SWCA.

    Le chemin principal reste SWCA sur fenêtre layered (canal alpha Qt) sur Windows 11 comme
    sur Windows 10 ; DWMSBT_TRANSIENTWINDOW n'est utilisé qu'en repli si SWCA échoue.
    """
    try:
        if sys.platform != "win32":
            return False
        return int(sys.getwindowsversion().build) >= WINDOWS_11_MIN_BUILD
    except Exception:
        return False


def configure_dwm_acrylic_window(
    hwnd: int,
    rounded_corners: bool,
    no_activate: bool = True,
    acrylic_opacity: float = 0.72,
) -> bool:
    """Applique le flou acrylique temps réel par SetWindowCompositionAttribute (SWCA).

    Windows 11 (build >= 22621) : la fenêtre HUD est layered (WS_EX_LAYERED, canal alpha Qt
    via WA_TranslucentBackground) ; DWMWA_SYSTEMBACKDROP_TYPE est fixé à DWMSBT_NONE puis le
    flou est porté par SWCA (ACCENT_ENABLE_ACRYLICBLURBEHIND). Windows 10 : fenêtre layered
    + même accent SWCA. DWMSBT_TRANSIENTWINDOW n'est utilisé qu'en repli si SWCA échoue.
    """
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        user32 = ctypes.windll.user32
        dwmapi = ctypes.windll.dwmapi

        if no_activate:
            GWL_EXSTYLE = -20
            WS_EX_NOACTIVATE = 0x08000000
            ex_style = int(user32.GetWindowLongW(hwnd, GWL_EXSTYLE))
            if not (ex_style & WS_EX_NOACTIVATE):
                user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex_style | WS_EX_NOACTIVATE)

        # HRESULT vérifiés systématiquement (attributs cosmétiques non bloquants).
        hr_dark = int(
            dwmapi.DwmSetWindowAttribute(
                hwnd,
                DWMWA_USE_IMMERSIVE_DARK_MODE,
                ctypes.byref(wintypes.BOOL(True)),
                ctypes.sizeof(wintypes.BOOL),
            )
        ) & 0xFFFFFFFF
        if hr_dark != 0:
            _logger.debug("DwmSetWindowAttribute(20) HRESULT=0x%08X (non bloquant)", hr_dark)

        corner_pref = DWMWCP_ROUND if rounded_corners else DWMWCP_DONOTROUND
        hr_corner = int(
            dwmapi.DwmSetWindowAttribute(
                hwnd,
                DWMWA_WINDOW_CORNER_PREFERENCE,
                ctypes.byref(wintypes.DWORD(corner_pref)),
                ctypes.sizeof(wintypes.DWORD),
            )
        ) & 0xFFFFFFFF
        if hr_corner != 0:
            _logger.debug("DwmSetWindowAttribute(33) HRESULT=0x%08X (coins non appliqués)", hr_corner)

        margins = _MARGINS(-1, -1, -1, -1)
        hr_extend = int(dwmapi.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(margins))) & 0xFFFFFFFF
        if hr_extend != 0:
            _logger.debug("DwmExtendFrameIntoClientArea HRESULT=0x%08X", hr_extend)

        native_win11 = uses_native_win11_backdrop()
        if native_win11:
            # DWMSBT_TRANSIENTWINDOW (38=3) s'est révélé être un matériau « Background Acrylic »
            # dépendant du fond d'écran : il ne prélève pas les fenêtres situées derrière la HUD
            # (pixels mesurés constants quelles que soient les fenêtres). On le neutralise
            # explicitement pour que seul SWCA produise le flou temps réel.
            backdrop_hr = int(
                dwmapi.DwmSetWindowAttribute(
                    hwnd,
                    DWMWA_SYSTEMBACKDROP_TYPE,
                    ctypes.byref(wintypes.DWORD(DWMSBT_NONE)),
                    ctypes.sizeof(wintypes.DWORD),
                )
            ) & 0xFFFFFFFF
            if backdrop_hr != 0:
                _logger.debug(
                    "DwmSetWindowAttribute(38, NONE) HRESULT=0x%08X (non bloquant)",
                    backdrop_hr,
                )

        # Flou temps réel : SetWindowCompositionAttribute(ACCENT_ENABLE_ACRYLICBLURBEHIND)
        # sur fenêtre layered (Windows 11 comme Windows 10). Le canal alpha du backing store
        # Qt est composé par DWM par-dessus ce matériau. Gradient sombre à alpha bas découplé
        # du voile Qt pour éviter tout double voile opaque.
        accent = _build_accent_policy(acrylic_opacity)
        data = _WINDOWCOMPOSITIONATTRIBDATA(
            19,
            ctypes.pointer(accent),
            ctypes.sizeof(accent),
        )
        if user32.SetWindowCompositionAttribute(hwnd, ctypes.byref(data)):
            return True

        _logger.debug("SetWindowCompositionAttribute a échoué")
        if native_win11:
            # Dernier recours : matériau système « Background Acrylic » (sans flou des fenêtres arrière).
            fallback_hr = int(
                dwmapi.DwmSetWindowAttribute(
                    hwnd,
                    DWMWA_SYSTEMBACKDROP_TYPE,
                    ctypes.byref(wintypes.DWORD(DWMSBT_TRANSIENTWINDOW)),
                    ctypes.sizeof(wintypes.DWORD),
                )
            ) & 0xFFFFFFFF
            return fallback_hr == 0
        return False
    except Exception:
        return False


def place_topmost_over_taskbar(
    hwnd: int,
    x: int | None = None,
    y: int | None = None,
    w: int | None = None,
    h: int | None = None,
) -> None:
    """Maintient la fenêtre en HWND_TOPMOST (coins bas-gauche/droite et taskbar auto-hide) sans voler le focus."""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        HWND_TOPMOST = -1
        SWP_NOACTIVATE = 0x0010
        SWP_SHOWWINDOW = 0x0040
        SWP_NOMOVE = 0x0002
        SWP_NOSIZE = 0x0001
        flags = SWP_NOACTIVATE | SWP_SHOWWINDOW
        if x is None or y is None:
            flags |= SWP_NOMOVE
            x = 0
            y = 0
        if w is None or h is None:
            flags |= SWP_NOSIZE
            w = 0
            h = 0
        ctypes.windll.user32.SetWindowPos(hwnd, HWND_TOPMOST, int(x), int(y), int(w), int(h), flags)
    except Exception:
        pass


def paint_acrylic_backdrop(
    painter: QPainter,
    rect: QRectF,
    acrylic_opacity: float,
    accent: QColor,
    etat: str,
    is_muted: bool,
    bg_pixmap: QPixmap | None = None,
    bg_opacity: float = 0.35,
    command_halo: float = 0.0,
    command_halo_color: QColor | None = None,
    command_pulse: float = 1.0,
    rounded_corners: bool = False,
    corner_radius: float = 8.0,
) -> None:
    """Peint un voile Qt (alpha via compute_acrylic_tint_alpha) par-dessus le flou acrylique SWCA.

    Le chemin par défaut (rounded_corners=False) n'utilise que fillRect/drawRect.
    Avec rounded_corners=True, le voile est clippé via QPainterPath.addRoundedRect et
    la bordure est tracée par drawRoundedRect (import local pour les stubs de test).
    """
    painter.save()
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
    painter.fillRect(rect, QColor(0, 0, 0, 0))

    clip_radius = 0.0
    if rounded_corners:
        from PyQt6.QtGui import QPainterPath

        clip_radius = max(0.0, float(corner_radius))
        clip_path = QPainterPath()
        clip_path.addRoundedRect(rect, clip_radius, clip_radius)
        painter.setClipPath(clip_path)

    tint_alpha = compute_acrylic_tint_alpha(acrylic_opacity)
    base_tint = QColor(24, 26, 32, tint_alpha)

    halo_strength = max(0.0, min(1.0, float(command_halo)))
    if etat == "commande" and halo_strength <= 0.0:
        halo_strength = 1.0
    use_rainbow = (etat != "erreur") and (
        etat == "commande" or (halo_strength > 0.0 and command_halo_color is not None)
    )
    pulse_mod = max(0.75, min(1.25, 1.0 + (float(command_pulse) - 1.0) * halo_strength))

    if etat == "erreur":
        base_tint = QColor(56, 22, 26, min(250, tint_alpha + 14))
    elif use_rainbow:
        halo_col = command_halo_color or accent
        base_tint = QColor(
            min(255, int(round(24 + halo_col.red() * 0.22 * halo_strength))),
            min(255, int(round(26 + halo_col.green() * 0.22 * halo_strength))),
            min(255, int(round(32 + halo_col.blue() * 0.22 * halo_strength))),
            min(250, max(10, int(round((tint_alpha + 14 * halo_strength) * pulse_mod)))),
        )
    elif etat == "ecoute":
        base_tint = QColor(
            min(255, int(24 + accent.red() * 0.14)),
            min(255, int(26 + accent.green() * 0.14)),
            min(255, int(32 + accent.blue() * 0.14)),
            min(250, tint_alpha + 10),
        )
    elif etat == "transcription":
        base_tint = QColor(
            min(255, int(26 + accent.red() * 0.18)),
            min(255, int(28 + accent.green() * 0.18)),
            min(255, int(34 + accent.blue() * 0.18)),
            min(250, tint_alpha + 10),
        )
    elif is_muted:
        base_tint = QColor(26, 28, 34, tint_alpha)

    # Peint le voile opaque en CompositionMode_Source pour ne pas remplacer le canal alpha du backing store Qt.
    # Le flou SWCA (SetWindowCompositionAttribute) compose le canal alpha du backing store Qt
    # par-dessus le fond d'écran, ce qui permet la translucidité réelle.
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
    painter.fillRect(rect, base_tint)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

    if bg_pixmap is not None and not bg_pixmap.isNull():
        painter.save()
        painter.setOpacity(compute_bg_image_opacity(bg_opacity))
        scaled = bg_pixmap.scaled(
            rect.size().toSize(),
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        sx = max(0, (scaled.width() - int(rect.width())) // 2)
        sy = max(0, (scaled.height() - int(rect.height())) // 2)
        painter.drawPixmap(rect.toRect(), scaled, scaled.rect().adjusted(sx, sy, -sx, -sy))
        painter.restore()

    if etat == "erreur":
        border_col = QColor(accent.red(), accent.green(), accent.blue(), 215)
        border_w = 1.6
    elif use_rainbow:
        halo_col = command_halo_color or accent
        base_r, base_g, base_b = (
            (accent.red(), accent.green(), accent.blue())
            if etat in ("ecoute", "transcription")
            else (255, 255, 255)
        )
        br = int(round(base_r * (1.0 - halo_strength) + halo_col.red() * halo_strength))
        bg = int(round(base_g * (1.0 - halo_strength) + halo_col.green() * halo_strength))
        bb = int(round(base_b * (1.0 - halo_strength) + halo_col.blue() * halo_strength))
        alpha_b = min(255, max(0, int(round((42 + 185 * halo_strength) * pulse_mod))))
        border_col = QColor(br, bg, bb, alpha_b)
        border_w = 1.0 + 1.4 * halo_strength
    elif etat in ("ecoute", "transcription"):
        border_col = QColor(accent.red(), accent.green(), accent.blue(), 195)
        border_w = 1.3
    else:
        border_col = QColor(255, 255, 255, 42)
        border_w = 1.0

    painter.setPen(QPen(border_col, border_w))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    border_rect = rect.adjusted(0.5, 0.5, -0.5, -0.5)
    if rounded_corners:
        painter.drawRoundedRect(border_rect, clip_radius, clip_radius)
    else:
        painter.drawRect(border_rect)
    painter.restore()
