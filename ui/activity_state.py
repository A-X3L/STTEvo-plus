from __future__ import annotations

import colorsys
import math
import sys
import time

from PyQt6.QtCore import QObject, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QGuiApplication, QPalette

from config import get_config, hud_bridge
from core.audio import SPECTRUM_BAND_COUNT

VALID_STATES = ("repos", "ecoute", "transcription", "erreur", "commande")

COLOR_ACCENT_DEFAULT = "#22d3ee"
COLOR_HIGHLIGHT = "#67e8f9"
COLOR_COMMAND_AMBER = "#f59e0b"
COLOR_ERROR = "#ef4444"
COLOR_MUTED = "#64748b"

COMMAND_RAINBOW_SAT = 0.76
COMMAND_RAINBOW_VAL = 0.94
COMMAND_PULSE_PERIOD_SEC = 2.0
COMMAND_PULSE_AMPLITUDE = 0.15
COMMAND_TRANSITION_SEC = 0.30
COMMAND_ANIM_INTERVAL_MS = 33


def compute_rainbow_hsv_color(elapsed_sec: float, cycle_sec: float) -> QColor:
    """Calcule la couleur arc-en-ciel HSV lisible (S in [0.65,0.85], V in [0.85,1.0])."""
    safe_cycle = max(2.0, min(8.0, float(cycle_sec)))
    hue_deg = (max(0.0, float(elapsed_sec)) / safe_cycle * 360.0) % 360.0
    r_f, g_f, b_f = colorsys.hsv_to_rgb(
        hue_deg / 360.0,
        COMMAND_RAINBOW_SAT,
        COMMAND_RAINBOW_VAL,
    )
    return QColor(int(round(r_f * 255)), int(round(g_f * 255)), int(round(b_f * 255)))


def compute_command_pulse_factor(elapsed_sec: float) -> float:
    """Respiration douce (~2 s) : alpha = base_alpha + 0.15 * base_alpha * sin(2*pi*t/2.0)."""
    return 1.0 + COMMAND_PULSE_AMPLITUDE * math.sin(
        2.0 * math.pi * max(0.0, float(elapsed_sec)) / COMMAND_PULSE_PERIOD_SEC
    )


def _is_usable_accent(col: QColor) -> bool:
    if not col.isValid():
        return False
    light = col.lightness()
    return 25 <= light <= 235


def _read_qt_windows_accent() -> QColor | None:
    """Lit la couleur d'accentuation native Windows 11 exposée par Qt6 (UISettings / QPalette)."""
    app = QGuiApplication.instance()
    if app is None:
        return None
    role = getattr(QPalette.ColorRole, "Accent", None)
    if role is None:
        return None
    try:
        col = app.palette().color(role)
        if _is_usable_accent(col):
            return col
    except Exception:
        pass
    return None


def read_windows_accent_color() -> QColor:
    """Lit la couleur d'accentuation réelle de Windows (Qt6 UISettings, Explorer Accent, Registre DWM)."""
    if sys.platform != "win32":
        return QColor(COLOR_ACCENT_DEFAULT)

    qt_accent = _read_qt_windows_accent()
    if qt_accent is not None:
        return qt_accent

    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\Accent",
        ) as key:
            try:
                val, _ = winreg.QueryValueEx(key, "AccentColorMenu")
                abgr = int(val) & 0xFFFFFFFF
                col = QColor(abgr & 0xFF, (abgr >> 8) & 0xFF, (abgr >> 16) & 0xFF)
                if _is_usable_accent(col):
                    return col
            except Exception:
                pass
            try:
                palette_bytes, _ = winreg.QueryValueEx(key, "AccentPalette")
                if isinstance(palette_bytes, (bytes, bytearray)) and len(palette_bytes) >= 16:
                    col = QColor(palette_bytes[12], palette_bytes[13], palette_bytes[14])
                    if _is_usable_accent(col):
                        return col
            except Exception:
                pass
    except Exception:
        pass

    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\DWM") as key:
            val, _ = winreg.QueryValueEx(key, "AccentColor")
            abgr = int(val) & 0xFFFFFFFF
            col = QColor(abgr & 0xFF, (abgr >> 8) & 0xFF, (abgr >> 16) & 0xFF)
            if _is_usable_accent(col):
                return col
    except Exception:
        pass

    try:
        from ctypes import byref, c_int, c_uint32, windll

        color_val = c_uint32(0)
        opaque = c_int(0)
        hr = windll.dwmapi.DwmGetColorizationColor(byref(color_val), byref(opaque))
        if hr == 0:
            raw = int(color_val.value)
            color = QColor((raw >> 16) & 0xFF, (raw >> 8) & 0xFF, raw & 0xFF)
            if _is_usable_accent(color):
                return color
    except Exception:
        pass

    return QColor(COLOR_ACCENT_DEFAULT)


def resolve_configured_accent_color() -> QColor:
    mode = str(get_config("ACCENT_COLOR_MODE", "windows")).lower()
    if mode == "custom":
        col = QColor(str(get_config("CUSTOM_ACCENT_COLOR", COLOR_ACCENT_DEFAULT)))
        if col.isValid():
            return col
    return read_windows_accent_color()


def _mix_colors(a: QColor, b: QColor, ratio_a: float) -> QColor:
    t = max(0.0, min(1.0, ratio_a))
    return QColor(
        int(round(a.red() * t + b.red() * (1.0 - t))),
        int(round(a.green() * t + b.green() * (1.0 - t))),
        int(round(a.blue() * t + b.blue() * (1.0 - t))),
    )


def build_accent_tokens(accent: QColor | str | None = None) -> dict[str, str]:
    """Dérive une palette cohérente (accent, survol clair, fond doux, contraste texte) depuis l'accent actif."""
    if isinstance(accent, QColor):
        base = QColor(accent) if accent.isValid() else resolve_configured_accent_color()
    elif accent is not None:
        candidate = QColor(accent)
        base = candidate if candidate.isValid() else resolve_configured_accent_color()
    else:
        base = resolve_configured_accent_color()
    if not base.isValid():
        base = QColor(COLOR_ACCENT_DEFAULT)

    highlight = _mix_colors(QColor("#ffffff"), base, 0.34)
    pressed = _mix_colors(base, QColor("#0f172a"), 0.72)
    soft_bg = _mix_colors(base, QColor("#161b22"), 0.18)
    border_soft = _mix_colors(base, QColor("#334155"), 0.55)

    lum = 0.2126 * base.redF() + 0.7152 * base.greenF() + 0.0722 * base.blueF()
    contrast_fg = "#0f172a" if lum > 0.42 else "#f8fafc"

    return {
        "accent": base.name(),
        "highlight": highlight.name(),
        "pressed": pressed.name(),
        "soft_bg": soft_bg.name(),
        "border_soft": border_soft.name(),
        "contrast_fg": contrast_fg,
    }


class ActivityState(QObject):
    """Source unique centralisée pour l'état visuel, le mode commande, le spectre audio et l'accent."""

    changed = pyqtSignal()

    COMMAND_TRANSITION_SEC = COMMAND_TRANSITION_SEC

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._etat: str = "repos"
        self._niveau: float = 0.0
        self._spectrum: list[float] = [0.0] * SPECTRUM_BAND_COUNT
        self._is_muted: bool = bool(get_config("IS_MUTED", False))
        self._accent: QColor = resolve_configured_accent_color()
        self._command_mode_active: bool = False
        self._command_enter_ts: float = 0.0
        self._command_exit_ts: float = 0.0
        self._command_exit_start_intensity: float = 0.0
        self._command_halo_intensity: float = 0.0
        self._command_pulse_factor: float = 1.0
        self._command_rainbow_color: QColor = compute_rainbow_hsv_color(
            0.0,
            float(get_config("COMMAND_RAINBOW_CYCLE_SEC", 3.5)),
        )

        self._error_reset_timer = QTimer(self)
        self._error_reset_timer.setSingleShot(True)
        self._error_reset_timer.setInterval(2600)
        self._error_reset_timer.timeout.connect(self._reset_error_state)

        self._command_halo_timer = QTimer(self)
        self._command_halo_timer.setInterval(COMMAND_ANIM_INTERVAL_MS)
        self._command_halo_timer.timeout.connect(self._on_command_halo_tick)

        hud_bridge.state_changed.connect(self.set_etat)
        hud_bridge.volume_changed.connect(self.set_niveau)
        hud_bridge.spectrum_changed.connect(self.set_spectrum)
        hud_bridge.muted_changed.connect(self.set_muted)
        hud_bridge.config_updated.connect(self.refresh_accent_from_config)
        hud_bridge.command_mode_changed.connect(self.on_command_mode_changed)

        app = QGuiApplication.instance()
        if app is not None and hasattr(app, "paletteChanged"):
            app.paletteChanged.connect(lambda _pal: self.refresh_accent_from_config())

    @property
    def etat(self) -> str:
        return self._etat

    @property
    def niveau(self) -> float:
        return self._niveau

    @property
    def spectrum(self) -> list[float]:
        return list(self._spectrum)

    @property
    def is_muted(self) -> bool:
        return self._is_muted

    @property
    def command_mode_active(self) -> bool:
        return self._command_mode_active

    @property
    def command_halo_intensity(self) -> float:
        return self._command_halo_intensity

    @property
    def command_pulse_factor(self) -> float:
        return self._command_pulse_factor

    @property
    def accent_color(self) -> QColor:
        return QColor(self._accent)

    def command_halo_color(self) -> QColor:
        if self._command_mode_active or self._command_halo_intensity > 0.0 or self._etat == "commande":
            return QColor(self._command_rainbow_color)
        return QColor(self._accent)

    def active_color(self) -> QColor:
        if self._etat == "erreur":
            return QColor(COLOR_ERROR)
        if self._is_muted:
            return QColor(COLOR_MUTED)
        if self._etat == "transcription":
            return _mix_colors(QColor("#ffffff"), self._accent, 0.25)
        if self._command_mode_active or self._etat == "commande":
            return self.command_halo_color()
        if self._command_halo_intensity > 0.0:
            return _mix_colors(self.command_halo_color(), self._accent, self._command_halo_intensity)
        return QColor(self._accent)

    def set_etat(self, etat: str) -> None:
        norm = etat if etat in VALID_STATES else "repos"
        if norm == "repos" and self._command_mode_active:
            norm = "commande"
        if norm == "erreur":
            self._error_reset_timer.start()
        else:
            self._error_reset_timer.stop()
        if norm != self._etat:
            self._etat = norm
            if norm in ("repos", "commande"):
                self._niveau = 0.0
                self._spectrum = [0.0] * SPECTRUM_BAND_COUNT
            self.changed.emit()

    def set_niveau(self, niveau: float) -> None:
        clamped = max(0.0, min(1.0, float(niveau)))
        if abs(clamped - self._niveau) > 0.002 or (clamped == 0.0 and self._niveau != 0.0):
            self._niveau = clamped
            self.changed.emit()

    def set_spectrum(self, bands: object) -> None:
        if not isinstance(bands, (list, tuple)) or len(bands) != SPECTRUM_BAND_COUNT:
            return
        self._spectrum = [max(0.0, min(1.0, float(v))) for v in bands]
        self.changed.emit()

    def set_muted(self, muted: bool) -> None:
        val = bool(muted)
        if val != self._is_muted:
            self._is_muted = val
            if val:
                self._niveau = 0.0
                self._spectrum = [0.0] * SPECTRUM_BAND_COUNT
            self.changed.emit()

    def on_command_mode_changed(self, active: bool, _reason: str = "") -> None:
        now = time.monotonic()
        self._command_mode_active = bool(active)
        if self._command_mode_active:
            self._command_exit_ts = 0.0
            self._command_exit_start_intensity = 0.0
            if self._command_enter_ts <= 0.0:
                self._command_enter_ts = now - (self._command_halo_intensity * self.COMMAND_TRANSITION_SEC)
            elapsed = max(0.0, now - self._command_enter_ts)
            cycle_sec = float(get_config("COMMAND_RAINBOW_CYCLE_SEC", 3.5))
            self._command_rainbow_color = compute_rainbow_hsv_color(elapsed, cycle_sec)
            self._command_pulse_factor = compute_command_pulse_factor(elapsed)
            self._command_halo_intensity = max(0.05, min(1.0, elapsed / self.COMMAND_TRANSITION_SEC))
            if self._etat == "repos":
                self._etat = "commande"
            self._command_halo_timer.start()
        else:
            if self._etat == "commande":
                self._etat = "repos"
            if self._command_halo_intensity > 0.0 or self._command_enter_ts > 0.0:
                self._command_exit_start_intensity = max(0.0, min(1.0, self._command_halo_intensity or 1.0))
                self._command_exit_ts = now
                self._command_halo_timer.start()
            else:
                self._command_halo_timer.stop()
                self._command_halo_intensity = 0.0
                self._command_pulse_factor = 1.0
        self.changed.emit()

    def _on_command_halo_tick(self, now: float | None = None) -> None:
        ts = time.monotonic() if now is None else float(now)
        cycle_sec = float(get_config("COMMAND_RAINBOW_CYCLE_SEC", 3.5))
        elapsed = max(0.0, ts - self._command_enter_ts) if self._command_enter_ts > 0.0 else 0.0

        if self._command_mode_active:
            self._command_rainbow_color = compute_rainbow_hsv_color(elapsed, cycle_sec)
            self._command_pulse_factor = compute_command_pulse_factor(elapsed)
            self._command_halo_intensity = max(0.0, min(1.0, elapsed / self.COMMAND_TRANSITION_SEC))
            self.changed.emit()
            return

        if self._command_exit_ts <= 0.0:
            self._command_halo_timer.stop()
            self._command_halo_intensity = 0.0
            self._command_pulse_factor = 1.0
            self._command_enter_ts = 0.0
            self.changed.emit()
            return

        exit_elapsed = max(0.0, ts - self._command_exit_ts)
        raw_rem = 1.0 - (exit_elapsed / self.COMMAND_TRANSITION_SEC)
        rem_ratio = 0.0 if raw_rem <= 1e-4 else min(1.0, raw_rem)
        self._command_halo_intensity = self._command_exit_start_intensity * rem_ratio
        self._command_rainbow_color = compute_rainbow_hsv_color(elapsed, cycle_sec)
        self._command_pulse_factor = 1.0 + (compute_command_pulse_factor(elapsed) - 1.0) * rem_ratio
        if rem_ratio <= 0.0:
            self._command_halo_timer.stop()
            self._command_halo_intensity = 0.0
            self._command_pulse_factor = 1.0
            self._command_enter_ts = 0.0
            self._command_exit_ts = 0.0
            self._command_exit_start_intensity = 0.0
        self.changed.emit()

    def refresh_accent_from_config(self) -> None:
        self._accent = resolve_configured_accent_color()
        self.changed.emit()

    def _reset_error_state(self) -> None:
        if self._etat == "erreur":
            self.set_etat("repos")
