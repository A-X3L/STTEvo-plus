from __future__ import annotations

import colorsys
import math
from dataclasses import dataclass

import numpy as np
from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QImage, QMouseEvent, QPainter
from PyQt6.QtWidgets import QWidget

from core.audio import SPECTRUM_BAND_COUNT
from ui.activity_state import COLOR_ACCENT_DEFAULT, COLOR_ERROR, COLOR_MUTED


@dataclass
class _PolarCache:
    width: int
    height: int
    r_grid: np.ndarray
    cos_h: np.ndarray
    band_idx0: np.ndarray
    band_idx1: np.ndarray
    band_frac: np.ndarray
    band_idx0_opp: np.ndarray
    band_idx1_opp: np.ndarray
    band_frac_opp: np.ndarray
    outer_fade: np.ndarray


OPPOSITE_WAVE_HUE_SHIFT_DEG: float = 60.0
OPPOSITE_WAVE_MIN_VALUE: float = 0.85


def derive_opposite_wave_color(color: QColor) -> QColor:
    """Dérive la couleur de la seconde onde par décalage de teinte HSV harmonique (+60°) et luminosité plancher."""
    base = QColor(color) if color.isValid() else QColor(COLOR_ACCENT_DEFAULT)
    hue, sat, val = colorsys.rgb_to_hsv(base.redF(), base.greenF(), base.blueF())
    opp_hue = (hue + OPPOSITE_WAVE_HUE_SHIFT_DEG / 360.0) % 1.0
    opp_sat = max(0.0, min(1.0, sat))
    opp_val = max(OPPOSITE_WAVE_MIN_VALUE, min(1.0, val))
    r_f, g_f, b_f = colorsys.hsv_to_rgb(opp_hue, opp_sat, opp_val)
    return QColor(
        int(round(r_f * 255.0)),
        int(round(g_f * 255.0)),
        int(round(b_f * 255.0)),
    )


class CircularWaveWidget(QWidget):
    """Onde vocale radiale fixe (sans rotation) modulée par spectre FFT 24 bandes + halo commande."""

    clicked = pyqtSignal()

    HARMONICS: tuple[int, ...] = (3, 5, 8)
    SPEC_ATTACK: float = 0.26
    SPEC_DECAY: float = 0.11
    VOL_ATTACK: float = 0.28
    VOL_DECAY: float = 0.12
    DB_FLOOR: float = -48.0
    OPPOSITE_WAVE_ALPHA: float = 0.85

    def __init__(self, parent: QWidget | None = None, size_px: int = 38) -> None:
        super().__init__(parent)
        self.setFixedSize(size_px, size_px)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._etat: str = "repos"
        self._is_muted: bool = False
        self._command_active: bool = False
        self._command_halo: float = 0.0
        self._command_pulse: float = 1.0
        self._command_color: QColor = QColor(COLOR_ACCENT_DEFAULT)
        self._raw_niveau: float = 0.0
        self._smoothed_niveau: float = 0.0
        self._raw_spectrum = np.zeros(SPECTRUM_BAND_COUNT, dtype=np.float32)
        self._smoothed_spectrum = np.zeros(SPECTRUM_BAND_COUNT, dtype=np.float32)
        self._pulse_phase: float = 0.0
        self._accent: QColor = QColor(COLOR_ACCENT_DEFAULT)

        self._cache: _PolarCache | None = None

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(16)
        self._anim_timer.timeout.connect(self._on_tick)
        self._anim_timer.start()

    def bind_activity_state(self, state_obj) -> None:
        """Connecte le widget à la source unique ActivityState."""

        def _sync() -> None:
            self._is_muted = state_obj.is_muted
            self._command_active = bool(getattr(state_obj, "command_mode_active", False))
            self._command_halo = float(getattr(state_obj, "command_halo_intensity", 0.0))
            self._command_pulse = float(getattr(state_obj, "command_pulse_factor", 1.0))
            if hasattr(state_obj, "command_halo_color"):
                self._command_color = state_obj.command_halo_color()
            self.set_accent(state_obj.accent_color)
            self.set_etat(state_obj.etat)
            self.set_niveau(state_obj.niveau)
            self.set_spectrum(state_obj.spectrum)

        state_obj.changed.connect(_sync)
        _sync()

    def set_etat(self, etat: str) -> None:
        if etat != self._etat:
            self._etat = etat
            self.update()

    def set_niveau(self, niveau: float) -> None:
        clamped = max(0.0, min(1.0, float(niveau)))
        if clamped <= 1e-4:
            self._raw_niveau = 0.0
        else:
            db = 20.0 * math.log10(clamped)
            if db <= self.DB_FLOOR:
                self._raw_niveau = 0.0
            else:
                self._raw_niveau = max(0.0, min(1.0, (db - self.DB_FLOOR) / (-self.DB_FLOOR)))

    def set_spectrum(self, bands: list[float]) -> None:
        if len(bands) == SPECTRUM_BAND_COUNT:
            clamped = [max(0.0, min(1.0, float(v))) for v in bands]
            smoothed = [
                0.20 * clamped[i - 1 if i > 0 else i]
                + 0.60 * clamped[i]
                + 0.20 * clamped[i + 1 if i + 1 < SPECTRUM_BAND_COUNT else i]
                for i in range(SPECTRUM_BAND_COUNT)
            ]
            self._raw_spectrum = np.clip(np.asarray(smoothed, dtype=np.float32), 0.0, 1.0)

    def set_accent(self, color: QColor) -> None:
        if color.isValid() and color != self._accent:
            self._accent = QColor(color)
            self.update()

    def stop(self) -> None:
        self._anim_timer.stop()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)

    def _ensure_polar_cache(self, pw: int, ph: int) -> _PolarCache:
        if self._cache is not None and self._cache.width == pw and self._cache.height == ph:
            return self._cache

        y, x = np.mgrid[0:ph, 0:pw].astype(np.float32)
        cx = (pw - 1) * 0.5
        cy = (ph - 1) * 0.5
        scale = max(1.0, min(pw, ph) * 0.5)

        nx = (x - cx) / scale
        ny = (y - cy) / scale
        r_grid = np.sqrt(nx * nx + ny * ny)
        theta = np.arctan2(ny, nx)

        sym_norm = np.abs(theta) / math.pi
        band_pos = sym_norm * (SPECTRUM_BAND_COUNT - 1)
        band_idx0 = np.floor(band_pos).astype(np.int32)
        band_idx1 = np.clip(band_idx0 + 1, 0, SPECTRUM_BAND_COUNT - 1)
        band_frac = (band_pos - band_idx0).astype(np.float32)

        # Seconde onde en opposition de phase : même lecture spectrale décalée de 180° (π).
        theta_opp = np.arctan2(-ny, -nx)
        sym_norm_opp = np.abs(theta_opp) / math.pi
        band_pos_opp = sym_norm_opp * (SPECTRUM_BAND_COUNT - 1)
        band_idx0_opp = np.floor(band_pos_opp).astype(np.int32)
        band_idx1_opp = np.clip(band_idx0_opp + 1, 0, SPECTRUM_BAND_COUNT - 1)
        band_frac_opp = (band_pos_opp - band_idx0_opp).astype(np.float32)

        cos_h = np.stack([np.cos(k * theta) for k in self.HARMONICS], axis=0).astype(np.float32)
        outer_fade = np.clip((1.0 - r_grid) / 0.08, 0.0, 1.0).astype(np.float32)

        self._cache = _PolarCache(
            width=pw,
            height=ph,
            r_grid=r_grid,
            cos_h=cos_h,
            band_idx0=band_idx0,
            band_idx1=band_idx1,
            band_frac=band_frac,
            band_idx0_opp=band_idx0_opp,
            band_idx1_opp=band_idx1_opp,
            band_frac_opp=band_frac_opp,
            outer_fade=outer_fade,
        )
        return self._cache

    def _on_tick(self) -> None:
        target_lvl = self._raw_niveau if self._etat == "ecoute" else 0.0
        coeff = self.VOL_ATTACK if target_lvl > self._smoothed_niveau else self.VOL_DECAY
        self._smoothed_niveau += (target_lvl - self._smoothed_niveau) * coeff

        if self._etat == "ecoute":
            lvl_scale = 0.25 + 0.75 * self._smoothed_niveau
            target_spec = self._raw_spectrum * lvl_scale
        else:
            target_spec = np.zeros(SPECTRUM_BAND_COUNT, dtype=np.float32)
        rising = target_spec > self._smoothed_spectrum
        rates = np.where(rising, self.SPEC_ATTACK, self.SPEC_DECAY).astype(np.float32)
        self._smoothed_spectrum += (target_spec - self._smoothed_spectrum) * rates

        if self._etat == "transcription":
            pulse_step = 0.12
        elif self._etat == "erreur":
            pulse_step = 0.14
        elif self._etat == "ecoute":
            pulse_step = 0.045
        elif self._etat == "commande" or self._command_active or self._command_halo > 0.0:
            pulse_step = 0.075
        else:
            pulse_step = 0.028

        self._pulse_phase = (self._pulse_phase + pulse_step) % (2.0 * math.pi)
        self.update()

    def _resolve_color(self) -> QColor:
        if self._etat == "erreur":
            return QColor(COLOR_ERROR)
        if self._is_muted:
            return QColor(COLOR_MUTED)
        if self._etat == "transcription":
            return QColor(self._accent).lighter(120)
        if self._etat == "commande" or self._command_halo > 0.0 or self._command_active:
            strength = max(
                0.0,
                min(
                    1.0,
                    self._command_halo
                    if self._command_halo > 0.0
                    else (1.0 if (self._command_active or self._etat == "commande") else 0.0),
                ),
            )
            r = int(round(self._accent.red() * (1.0 - strength) + self._command_color.red() * strength))
            g = int(round(self._accent.green() * (1.0 - strength) + self._command_color.green() * strength))
            b = int(round(self._accent.blue() * (1.0 - strength) + self._command_color.blue() * strength))
            return QColor(r, g, b)
        return QColor(self._accent)

    def paintEvent(self, event) -> None:
        dpr = max(1.0, float(self.devicePixelRatioF()))
        pw = max(16, int(round(self.width() * dpr)))
        ph = max(16, int(round(self.height() * dpr)))
        cache = self._ensure_polar_cache(pw, ph)

        lvl = self._smoothed_niveau
        color = self._resolve_color()

        if self._etat == "ecoute":
            s0 = self._smoothed_spectrum[cache.band_idx0]
            s1 = self._smoothed_spectrum[cache.band_idx1]
            spec_field = (s0 + (s1 - s0) * cache.band_frac) * 0.78

            idle_breath = 0.018 * math.sin(self._pulse_phase)
            base_r = 0.36 + 0.06 * lvl + idle_breath
            target_r = base_r + 0.48 * spec_field
            core_sigma = 0.068 + 0.040 * spec_field
            halo_sigma = 0.22 + 0.10 * spec_field
            halo_gain = 0.56 + 0.40 * lvl

            s0_opp = self._smoothed_spectrum[cache.band_idx0_opp]
            s1_opp = self._smoothed_spectrum[cache.band_idx1_opp]
            spec_field_opp = (s0_opp + (s1_opp - s0_opp) * cache.band_frac_opp) * 0.78
            target_r_opp = base_r + 0.48 * spec_field_opp
            core_sigma_opp = 0.068 + 0.040 * spec_field_opp
            halo_sigma_opp = 0.22 + 0.10 * spec_field_opp
        elif self._etat == "transcription":
            breath = 0.5 + 0.5 * math.sin(self._pulse_phase * 2.0)
            standing_ripple = math.sin(self._pulse_phase * 2.4) * cache.cos_h[1]
            base_r = 0.48 + 0.07 * breath
            target_r = base_r + 0.08 * standing_ripple
            core_sigma = 0.072
            halo_sigma = 0.24
            halo_gain = 0.58 + 0.20 * breath
        elif self._etat == "erreur":
            blink = 0.5 + 0.5 * math.sin(self._pulse_phase * 2.5)
            target_r = np.full_like(cache.r_grid, 0.50 + 0.08 * blink)
            core_sigma = 0.078
            halo_sigma = 0.26
            halo_gain = 0.45 + 0.45 * blink
        elif self._etat == "commande" or self._command_halo > 0.0 or self._command_active:
            breath = 0.5 + 0.5 * math.sin(self._pulse_phase * 2.0)
            boost = max(
                0.0,
                min(
                    1.0,
                    self._command_halo
                    if self._command_halo > 0.0
                    else (1.0 if (self._command_active or self._etat == "commande") else 0.0),
                ),
            )
            target_r = np.full_like(cache.r_grid, 0.46 + 0.08 * breath * boost)
            core_sigma = 0.058 + 0.014 * boost
            halo_sigma = 0.17 + 0.11 * boost
            base_idle_gain = 0.30 if not self._is_muted else 0.14
            pulse_mod = 1.0 + (self._command_pulse - 1.0) * boost
            halo_gain = max(0.14, min(1.0, (base_idle_gain + 0.56 * boost) * pulse_mod))
        else:
            breath = 0.5 + 0.5 * math.sin(self._pulse_phase)
            base_r = 0.46 + 0.025 * breath
            target_r = np.full_like(cache.r_grid, base_r)
            core_sigma = 0.058
            halo_sigma = 0.17
            halo_gain = 0.30 if not self._is_muted else 0.14

        dist = np.abs(cache.r_grid - target_r)
        ring = np.exp(-((dist / core_sigma) ** 2))
        halo = halo_gain * np.exp(-((dist / halo_sigma) ** 2))
        alpha_f = np.clip(ring + halo, 0.0, 1.0) * cache.outer_fade

        core_mix = np.clip(ring * 0.36, 0.0, 1.0)
        r_f = color.redF() * (1.0 - core_mix) + 1.0 * core_mix
        g_f = color.greenF() * (1.0 - core_mix) + 1.0 * core_mix
        b_f = color.blueF() * (1.0 - core_mix) + 1.0 * core_mix

        buf = np.empty((ph, pw, 4), dtype=np.uint8)
        buf[..., 0] = np.clip(b_f * alpha_f * 255.0, 0, 255).astype(np.uint8)
        buf[..., 1] = np.clip(g_f * alpha_f * 255.0, 0, 255).astype(np.uint8)
        buf[..., 2] = np.clip(r_f * alpha_f * 255.0, 0, 255).astype(np.uint8)
        buf[..., 3] = np.clip(alpha_f * 255.0, 0, 255).astype(np.uint8)

        img = QImage(buf.data, pw, ph, pw * 4, QImage.Format.Format_ARGB32_Premultiplied)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.drawImage(self.rect(), img)

        if self._etat == "ecoute":
            dist_opp = np.abs(cache.r_grid - target_r_opp)
            ring_opp = np.exp(-((dist_opp / core_sigma_opp) ** 2))
            halo_opp = halo_gain * np.exp(-((dist_opp / halo_sigma_opp) ** 2))
            alpha_f_opp = (
                np.clip(ring_opp + halo_opp, 0.0, 1.0)
                * cache.outer_fade
                * self.OPPOSITE_WAVE_ALPHA
            )

            color_opp = derive_opposite_wave_color(color)
            core_mix_opp = np.clip(ring_opp * 0.36, 0.0, 1.0)
            r_fo = color_opp.redF() * (1.0 - core_mix_opp) + 1.0 * core_mix_opp
            g_fo = color_opp.greenF() * (1.0 - core_mix_opp) + 1.0 * core_mix_opp
            b_fo = color_opp.blueF() * (1.0 - core_mix_opp) + 1.0 * core_mix_opp

            buf_opp = np.empty((ph, pw, 4), dtype=np.uint8)
            buf_opp[..., 0] = np.clip(b_fo * alpha_f_opp * 255.0, 0, 255).astype(np.uint8)
            buf_opp[..., 1] = np.clip(g_fo * alpha_f_opp * 255.0, 0, 255).astype(np.uint8)
            buf_opp[..., 2] = np.clip(r_fo * alpha_f_opp * 255.0, 0, 255).astype(np.uint8)
            buf_opp[..., 3] = np.clip(alpha_f_opp * 255.0, 0, 255).astype(np.uint8)

            img_opp = QImage(buf_opp.data, pw, ph, pw * 4, QImage.Format.Format_ARGB32_Premultiplied)
            painter.drawImage(self.rect(), img_opp)

        painter.end()
