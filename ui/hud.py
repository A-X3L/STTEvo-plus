from __future__ import annotations

import threading

from PyQt6.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QIcon,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)
from PyQt6.QtWidgets import (
    QApplication,
    QBoxLayout,
    QMenu,
    QSlider,
    QSystemTrayIcon,
    QWidget,
)

from config import (
    get_config,
    get_msg,
    get_target_language_info,
    hud_bridge,
    resolve_app_icon_path,
    set_config,
    update_config,
)
from core.api import declencher_action_micro, exit_command_mode, is_command_mode_active
from core.audio import set_windows_mic_volume
from core.flags import ensure_flag_async, get_flag_path
from core.sounds import SoundFeedbackManager
from ui.acrylic import (
    configure_dwm_acrylic_window,
    paint_acrylic_backdrop,
    place_topmost_over_taskbar,
    uses_native_win11_backdrop,
)
from ui.activity_state import COLOR_MUTED, ActivityState
from ui.circular_wave_widget import CircularWaveWidget
from ui.dock_geometry import (
    RectSpec,
    compute_drawer_and_tab_rects,
    compute_snap_result,
    compute_taskbar_thickness,
)


class MicButtonWidget(QWidget):
    """Bouton icône microphone vectoriel avec bascule sourdine sur fond acrylique."""

    clicked = pyqtSignal()

    def __init__(self, activity_state: ActivityState, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._state = activity_state
        self.setFixedSize(28, 28)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._muted = bool(get_config("IS_MUTED", False))
        self._hovered = False

    def set_muted(self, muted: bool) -> None:
        if muted != self._muted:
            self._muted = muted
            self.update()

    def enterEvent(self, event: QEvent) -> None:
        self._hovered = True
        self.update()

    def leaveEvent(self, event: QEvent) -> None:
        self._hovered = False
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        if self._hovered:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 28))
            p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 6, 6)

        color = QColor(COLOR_MUTED if self._muted else "#e2e8f0")
        if self._hovered and not self._muted:
            color = self._state.accent_color

        pen = QPen(color, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)

        cx = self.width() * 0.5
        cy = self.height() * 0.5

        capsule = QRectF(cx - 3.3, cy - 8.2, 6.6, 10.2)
        p.drawRoundedRect(capsule, 3.3, 3.3)

        arc_rect = QRectF(cx - 6.0, cy - 4.0, 12.0, 9.2)
        p.drawArc(arc_rect, 180 * 16, 180 * 16)

        p.drawLine(QPointF(cx, cy + 5.2), QPointF(cx, cy + 8.6))
        p.drawLine(QPointF(cx - 3.4, cy + 8.6), QPointF(cx + 3.4, cy + 8.6))

        if self._muted:
            slash_pen = QPen(QColor("#ef4444"), 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            p.setPen(slash_pen)
            p.drawLine(QPointF(cx - 7.5, cy + 7.5), QPointF(cx + 7.5, cy - 7.5))
        p.end()


class FlagBadgeWidget(QWidget):
    """Badge drapeau de langue cible sur fond acrylique."""

    clicked = pyqtSignal()

    def __init__(self, activity_state: ActivityState, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._state = activity_state
        self.setFixedSize(36, 26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._lang_code: str = str(get_config("TARGET_LANG", "en")).lower()
        self._pixmap: QPixmap | None = None
        self._hovered = False

        hud_bridge.flag_loaded.connect(self._on_flag_loaded)
        self.set_language(self._lang_code)

    def set_language(self, lang_code: str) -> None:
        self._lang_code = (lang_code or "en").lower()
        info = get_target_language_info(self._lang_code)
        ui_lang = str(get_config("UI_LANG", "fr")).lower()
        self.setToolTip(get_msg("hud_flag_tooltip", lang=info.get(ui_lang, self._lang_code.upper())))

        path = get_flag_path(self._lang_code)
        if path.exists() and path.stat().st_size > 100:
            pix = QPixmap(str(path))
            self._pixmap = pix if not pix.isNull() else None
        else:
            self._pixmap = None
            ensure_flag_async(self._lang_code)
        self.update()

    def _on_flag_loaded(self, code: str, path_str: str) -> None:
        if code.lower() == self._lang_code:
            pix = QPixmap(path_str)
            if not pix.isNull():
                self._pixmap = pix
                self.update()

    def enterEvent(self, event: QEvent) -> None:
        self._hovered = True
        self.update()

    def leaveEvent(self, event: QEvent) -> None:
        self._hovered = False
        self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)
        clip = QPainterPath()
        clip.addRoundedRect(rect, 5.0, 5.0)

        p.save()
        p.setClipPath(clip)
        if self._pixmap is not None and not self._pixmap.isNull():
            p.drawPixmap(rect.toRect(), self._pixmap)
        else:
            p.fillRect(rect, QColor("#161b22"))
            p.setPen(QColor("#e2e8f0"))
            font = p.font()
            font.setPointSize(8)
            font.setBold(True)
            p.setFont(font)
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, self._lang_code.upper()[:3])
        p.restore()

        border_color = self._state.accent_color if self._hovered else QColor(255, 255, 255, 55)
        p.setPen(QPen(border_color, 1.3 if self._hovered else 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect, 5.0, 5.0)
        p.end()


class HudTabWindow(QWidget):
    """Micro-fenêtre Languette indépendante à géométrie fixe, partageant l'acrylique exact du Tiroir."""

    clicked = pyqtSignal()

    def __init__(self, activity_state: ActivityState) -> None:
        super().__init__(None)
        self._state = activity_state
        self._edge = "top"
        self._retracted = False
        self._hovered = False
        self._bg_pixmap: QPixmap | None = None

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        # Windows 11 : WA_TranslucentBackground=True force le canal alpha du backing store Qt.
        # Le flou SWCA (SetWindowCompositionAttribute) fonctionne correctement avec WS_EX_LAYERED.
        # DWMSBT_TRANSIENTWINDOW (background acrylic) est neutralisé par configure_dwm_acrylic_window.
        self.setAttribute(
            Qt.WidgetAttribute.WA_TranslucentBackground,
            True,  # Toujours activé pour garantir un canal alpha
        )
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._state.changed.connect(self.update)

    def set_background_pixmap(self, pix: QPixmap | None) -> None:
        self._bg_pixmap = pix
        self.update()

    def configure_geometry_hidden(self, edge: str, retracted: bool, rect: RectSpec) -> None:
        self._edge = edge
        self._retracted = retracted
        self.setToolTip(get_msg("hud_tab_expand" if retracted else "hud_tab_retract"))

        size_changed = self.width() != rect.width or self.height() != rect.height
        if size_changed and self.isVisible():
            self.hide()

        self.setFixedSize(rect.width, rect.height)
        self.move(rect.x, rect.y)

        if not self.isVisible():
            self.show()
        acrylic_opacity = float(get_config("ACRYLIC_OPACITY", 0.72))
        configure_dwm_acrylic_window(
            int(self.winId()),
            rounded_corners=False,
            no_activate=True,
            acrylic_opacity=acrylic_opacity,
        )
        place_topmost_over_taskbar(int(self.winId()), rect.x, rect.y, rect.width, rect.height)
        self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        acrylic_opacity = float(get_config("ACRYLIC_OPACITY", 0.72))
        configure_dwm_acrylic_window(
            int(self.winId()),
            rounded_corners=False,
            no_activate=True,
            acrylic_opacity=acrylic_opacity,
        )
        place_topmost_over_taskbar(int(self.winId()), self.x(), self.y(), self.width(), self.height())

    def enterEvent(self, event: QEvent) -> None:
        self._hovered = True
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def contextMenuEvent(self, event) -> None:
        event.ignore()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.RightButton and is_command_mode_active():
            exit_command_mode("right_click")
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        accent = self._state.active_color()
        etat = self._state.etat
        lvl = self._state.niveau if etat == "ecoute" else 0.0
        acrylic_opacity = float(get_config("ACRYLIC_OPACITY", 0.72))
        bg_op = float(get_config("BG_IMAGE_OPACITY", 0.35))

        paint_acrylic_backdrop(
            painter=p,
            rect=QRectF(self.rect()),
            acrylic_opacity=acrylic_opacity,
            accent=accent,
            etat=etat,
            is_muted=self._state.is_muted,
            bg_pixmap=self._bg_pixmap,
            bg_opacity=bg_op,
            command_halo=self._state.command_halo_intensity,
            command_halo_color=self._state.command_halo_color(),
            command_pulse=self._state.command_pulse_factor,
        )

        # Témoin d'activité lumineux sur la languette (suit le cycle arc-en-ciel en mode commande)
        halo_val = self._state.command_halo_intensity
        if etat != "repos" or self._state.is_muted or self._hovered or halo_val > 0.0:
            if etat != "erreur" and (etat == "commande" or halo_val > 0.0):
                bar_src = self._state.command_halo_color()
                strength = max(halo_val, 1.0 if etat == "commande" else 0.0)
                base_a = 135 + 115 * strength
                bar_alpha = int(round(base_a * self._state.command_pulse_factor))
            else:
                bar_src = accent
                bar_alpha = int(170 + 85 * max(lvl, 0.35)) if etat != "repos" else 135
            bar_col = QColor(bar_src.red(), bar_src.green(), bar_src.blue(), max(0, min(255, bar_alpha)))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bar_col)
            if self._edge in ("left", "right"):
                span = max(16.0, (self.height() - 12.0) * (0.45 + 0.55 * lvl if etat == "ecoute" else 0.9))
                top_y = (self.height() - span) * 0.5
                bar_x = 2.0 if self._edge == "left" else self.width() - 4.5
                p.drawRoundedRect(QRectF(bar_x, top_y, 2.5, span), 1.2, 1.2)
            else:
                span = max(16.0, (self.width() - 14.0) * (0.45 + 0.55 * lvl if etat == "ecoute" else 0.9))
                left_x = (self.width() - span) * 0.5
                p.drawRoundedRect(QRectF(left_x, 2.0, span, 2.5), 1.2, 1.2)

        cx = self.width() * 0.5
        cy = self.height() * 0.5
        chev_col = QColor("#f8fafc" if (self._hovered or etat != "repos") else "#cbd5e1")
        p.setPen(QPen(chev_col, 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)

        if self._edge == "top":
            dy = 2.2 if self._retracted else -2.2
            poly = QPolygonF([QPointF(cx - 5.0, cy - dy), QPointF(cx, cy + dy), QPointF(cx + 5.0, cy - dy)])
        elif self._edge == "left":
            dx = 2.2 if self._retracted else -2.2
            poly = QPolygonF([QPointF(cx - dx, cy - 5.0), QPointF(cx + dx, cy), QPointF(cx - dx, cy + 5.0)])
        else:
            dx = -2.2 if self._retracted else 2.2
            poly = QPolygonF([QPointF(cx - dx, cy - 5.0), QPointF(cx + dx, cy), QPointF(cx - dx, cy + 5.0)])

        p.drawPolyline(poly)
        p.end()


class HudDrawerWindow(QWidget):
    """Micro-fenêtre Tiroir indépendante : coins arrondis en flottant uniquement, carrés en ancré."""

    drag_started = pyqtSignal()
    drag_released = pyqtSignal()

    def __init__(self, activity_state: ActivityState) -> None:
        super().__init__(None)
        self._state = activity_state
        self._dragging = False
        self._drag_moved = False
        self._drag_offset = QPoint()
        self._rounded_corners = False
        self._bg_pixmap: QPixmap | None = None

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        # Windows 11 : WA_TranslucentBackground=True force le canal alpha du backing store Qt.
        # Le flou SWCA (SetWindowCompositionAttribute) fonctionne correctement avec WS_EX_LAYERED.
        # DWMSBT_TRANSIENTWINDOW (background acrylic) est neutralisé par configure_dwm_acrylic_window.
        self.setAttribute(
            Qt.WidgetAttribute.WA_TranslucentBackground,
            True,  # Toujours activé pour garantir un canal alpha
        )
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setCursor(Qt.CursorShape.ArrowCursor)

        self._last_slider_accent = ""
        self._pending_win_vol = int(get_config("MIC_WINDOWS_VOLUME", 100))
        self._vol_apply_timer = QTimer(self)
        self._vol_apply_timer.setSingleShot(True)
        self._vol_apply_timer.setInterval(45)
        self._vol_apply_timer.timeout.connect(self._apply_windows_mic_volume_async)

        self._build_ui()
        self._state.changed.connect(self._on_activity_state_changed)

    def _on_activity_state_changed(self) -> None:
        if self._state.accent_color.name() != self._last_slider_accent:
            self._refresh_slider_stylesheet()
        self._update_wave_tooltip()
        self.update()

    def _update_wave_tooltip(self) -> None:
        if getattr(self._state, "command_mode_active", False) or self._state.etat == "commande":
            self._wave.setToolTip(get_msg("hud_wave_command_tooltip"))
        else:
            self._wave.setToolTip(get_msg("hud_wave_tooltip"))

    def _build_ui(self) -> None:
        self._layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self._layout.setContentsMargins(10, 3, 10, 3)
        self._layout.setSpacing(8)

        self._mic_btn = MicButtonWidget(self._state, self)
        self._mic_btn.setToolTip(get_msg("hud_mute_tooltip"))
        self._mic_btn.clicked.connect(self._on_mute_clicked)

        self._mic_vol_slider = QSlider(Qt.Orientation.Horizontal, self)
        self._mic_vol_slider.setRange(0, 100)
        self._mic_vol_slider.setFixedWidth(82)
        self._mic_vol_slider.setCursor(Qt.CursorShape.PointingHandCursor)
        self._mic_vol_slider.valueChanged.connect(self._on_mic_volume_slider_changed)

        self._wave = CircularWaveWidget(self, size_px=36)
        self._wave.bind_activity_state(self._state)
        self._update_wave_tooltip()
        self._wave.clicked.connect(lambda: declencher_action_micro("toggle"))

        self._flag_badge = FlagBadgeWidget(self._state, self)
        self._flag_badge.clicked.connect(hud_bridge.open_lang_dialog_requested.emit)

        self._layout.addWidget(self._mic_btn, 0, Qt.AlignmentFlag.AlignCenter)
        self._layout.addWidget(self._mic_vol_slider, 0, Qt.AlignmentFlag.AlignCenter)
        self._layout.addStretch(1)
        self._layout.addWidget(self._wave, 0, Qt.AlignmentFlag.AlignCenter)
        self._layout.addStretch(1)
        self._layout.addWidget(self._flag_badge, 0, Qt.AlignmentFlag.AlignCenter)
        self._refresh_slider_stylesheet()

    def _refresh_slider_stylesheet(self) -> None:
        from ui.activity_state import build_accent_tokens

        tokens = build_accent_tokens(self._state.accent_color)
        accent_hex = tokens["accent"]
        handle_hex = tokens["highlight"]
        self._last_slider_accent = accent_hex
        self._mic_vol_slider.setStyleSheet(
            f"""
            QSlider {{
                background: transparent;
            }}
            QSlider::groove:horizontal {{
                height: 4px;
                background: rgba(15, 23, 42, 185);
                border-radius: 2px;
            }}
            QSlider::sub-page:horizontal {{
                background: {accent_hex};
                border-radius: 2px;
            }}
            QSlider::handle:horizontal {{
                background: {handle_hex};
                width: 10px;
                height: 10px;
                margin: -3px 0;
                border-radius: 5px;
            }}
            QSlider::groove:vertical {{
                width: 4px;
                background: rgba(15, 23, 42, 185);
                border-radius: 2px;
            }}
            QSlider::add-page:vertical {{
                background: {accent_hex};
                border-radius: 2px;
            }}
            QSlider::handle:vertical {{
                background: {handle_hex};
                width: 10px;
                height: 10px;
                margin: 0 -3px;
                border-radius: 5px;
            }}
            """
        )

    def set_background_pixmap(self, pix: QPixmap | None) -> None:
        self._bg_pixmap = pix
        self.update()

    def configure_and_show(
        self,
        rect: RectSpec,
        vertical: bool,
        rounded: bool,
        wave_size: int,
        visible: bool,
    ) -> None:
        self._rounded_corners = rounded
        self._refresh_slider_stylesheet()
        self._wave.setFixedSize(wave_size, wave_size)
        self._flag_badge.setVisible(bool(get_config("SHOW_LANG_SELECTOR", True)))
        self._flag_badge.set_language(str(get_config("TARGET_LANG", "en")))
        self._mic_btn.setToolTip(get_msg("hud_mute_tooltip"))
        self._update_wave_tooltip()
        self.sync_muted_ui(bool(get_config("IS_MUTED", False)))
        self.sync_mic_volume_ui(int(get_config("MIC_WINDOWS_VOLUME", 100)))

        if not visible:
            if self.isVisible():
                self.hide()
            return

        size_changed = self.width() != rect.width or self.height() != rect.height
        if size_changed and self.isVisible():
            # Cacher avant redimensionnement pour éviter tout crash UpdateLayeredWindowIndirect
            self.hide()

        if vertical:
            self._layout.setDirection(QBoxLayout.Direction.TopToBottom)
            self._layout.setContentsMargins(4, 10, 4, 10)
            self._mic_vol_slider.setOrientation(Qt.Orientation.Vertical)
            self._mic_vol_slider.setFixedSize(18, 74)
        else:
            self._layout.setDirection(QBoxLayout.Direction.LeftToRight)
            self._layout.setContentsMargins(10, 3, 10, 3)
            self._mic_vol_slider.setOrientation(Qt.Orientation.Horizontal)
            self._mic_vol_slider.setFixedSize(82, 18)

        self.setFixedSize(rect.width, rect.height)
        self._layout.activate()
        self.updateGeometry()
        self.move(rect.x, rect.y)

        if not self.isVisible():
            self.show()
        acrylic_opacity = float(get_config("ACRYLIC_OPACITY", 0.72))
        configure_dwm_acrylic_window(
            int(self.winId()),
            rounded_corners=rounded,
            no_activate=True,
            acrylic_opacity=acrylic_opacity,
        )
        place_topmost_over_taskbar(int(self.winId()), rect.x, rect.y, rect.width, rect.height)
        self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        acrylic_opacity = float(get_config("ACRYLIC_OPACITY", 0.72))
        configure_dwm_acrylic_window(
            int(self.winId()),
            rounded_corners=self._rounded_corners,
            no_activate=True,
            acrylic_opacity=acrylic_opacity,
        )
        place_topmost_over_taskbar(int(self.winId()), self.x(), self.y(), self.width(), self.height())

    def enterEvent(self, event: QEvent) -> None:
        self.setCursor(Qt.CursorShape.ArrowCursor)
        super().enterEvent(event)

    def contextMenuEvent(self, event) -> None:
        event.ignore()

    def _on_mute_clicked(self) -> None:
        new_muted = not bool(get_config("IS_MUTED", False))
        set_config("IS_MUTED", new_muted, save=True, notify=False)
        hud_bridge.muted_changed.emit(new_muted)

    def sync_muted_ui(self, muted: bool) -> None:
        self._mic_btn.set_muted(muted)

    def _on_mic_volume_slider_changed(self, value: int) -> None:
        clamped = max(0, min(100, int(value)))
        set_config("MIC_WINDOWS_VOLUME", clamped, save=True, notify=False)
        self._mic_vol_slider.setToolTip(get_msg("hud_mic_vol_tooltip", vol=clamped))
        self._pending_win_vol = clamped
        self._vol_apply_timer.start()
        hud_bridge.mic_volume_changed.emit(clamped)

    def _apply_windows_mic_volume_async(self) -> None:
        vol = self._pending_win_vol
        threading.Thread(
            target=set_windows_mic_volume,
            args=(vol,),
            name="hud_win_mic_vol",
            daemon=True,
        ).start()

    def sync_mic_volume_ui(self, volume: int) -> None:
        clamped = max(0, min(100, int(volume)))
        if self._mic_vol_slider.value() != clamped:
            self._mic_vol_slider.blockSignals(True)
            self._mic_vol_slider.setValue(clamped)
            self._mic_vol_slider.blockSignals(False)
        self._mic_vol_slider.setToolTip(get_msg("hud_mic_vol_tooltip", vol=clamped))

    def sync_gain_ui(self, _gain: float) -> None:
        # Conservé pour compatibilité signal ; le curseur HUD pilote désormais MIC_WINDOWS_VOLUME.
        pass

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.RightButton and is_command_mode_active():
            exit_command_mode("right_click")
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._drag_moved = False
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._dragging and (event.buttons() & Qt.MouseButton.LeftButton):
            if not self._drag_moved:
                self._drag_moved = True
                self.drag_started.emit()
            target = event.globalPosition().toPoint() - self._drag_offset
            self.move(target)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._dragging and event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            self._drag_moved = False
            self.drag_released.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        paint_acrylic_backdrop(
            painter=p,
            rect=QRectF(self.rect()),
            acrylic_opacity=float(get_config("ACRYLIC_OPACITY", 0.72)),
            accent=self._state.active_color(),
            etat=self._state.etat,
            is_muted=self._state.is_muted,
            bg_pixmap=self._bg_pixmap,
            bg_opacity=float(get_config("BG_IMAGE_OPACITY", 0.35)),
            command_halo=self._state.command_halo_intensity,
            command_halo_color=self._state.command_halo_color(),
            command_pulse=self._state.command_pulse_factor,
            rounded_corners=self._rounded_corners,
        )
        p.end()


class HudWindow(QObject):
    """Entité 1 : Contrôleur coordonnant le Tiroir et la Languette Acrylique avec maintien Topmost."""

    TAB_THICKNESS = 16
    TAB_LENGTH = 62
    MAIN_BAR_LENGTH = 262

    def __init__(self, activity_state: ActivityState, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._state = activity_state
        self._hidden_by_user = False

        self._sounds = SoundFeedbackManager(self)
        self._drawer = HudDrawerWindow(activity_state)
        self._tab = HudTabWindow(activity_state)
        self._wave = self._drawer._wave

        self._tab.clicked.connect(self._toggle_retracted)
        self._drawer.drag_started.connect(self._on_drawer_drag_started)
        self._drawer.drag_released.connect(self._snap_or_float_after_drag)

        hud_bridge.config_updated.connect(self.apply_config_and_reposition)
        hud_bridge.muted_changed.connect(self._drawer.sync_muted_ui)
        hud_bridge.mic_gain_changed.connect(self._drawer.sync_gain_ui)
        hud_bridge.mic_volume_changed.connect(self._drawer.sync_mic_volume_ui)
        hud_bridge.target_lang_changed.connect(self._drawer._flag_badge.set_language)

        # Maintien actif au-dessus de la barre des tâches Windows 11
        self._topmost_timer = QTimer(self)
        self._topmost_timer.setInterval(900)
        self._topmost_timer.timeout.connect(self._enforce_topmost_zorder)
        self._topmost_timer.start()

        self.apply_config_and_reposition()

    def isVisible(self) -> bool:
        return not self._hidden_by_user and (self._drawer.isVisible() or self._tab.isVisible())

    def show(self) -> None:
        self._hidden_by_user = False
        self.apply_config_and_reposition()

    def hide(self) -> None:
        self._hidden_by_user = True
        self._drawer.hide()
        self._tab.hide()

    def stop(self) -> None:
        self._topmost_timer.stop()
        self._wave.stop()
        self._drawer.close()
        self._tab.close()

    def _load_background_pixmap(self) -> QPixmap | None:
        if not bool(get_config("BG_IMAGE_ENABLED", False)):
            return None
        path = str(get_config("BG_IMAGE_PATH", "")).strip()
        if not path:
            return None
        pix = QPixmap(path)
        return pix if not pix.isNull() else None

    def _detect_taskbar_thickness(self) -> int:
        screen = QApplication.primaryScreen()
        if screen is None:
            return 44
        geom = screen.geometry()
        avail = screen.availableGeometry()
        return compute_taskbar_thickness(geom.width(), geom.height(), avail.width(), avail.height())

    def apply_config_and_reposition(self) -> None:
        if self._hidden_by_user:
            return

        bg_pix = self._load_background_pixmap()
        self._drawer.set_background_pixmap(bg_pix)
        self._tab.set_background_pixmap(bg_pix)

        edge = str(get_config("DOCK_EDGE", "top")).lower()
        if edge not in ("top", "left", "right"):
            edge = "top"
        mode = str(get_config("HUD_MODE", "docked_expanded")).lower()
        retracted = mode == "docked_retracted"
        floating = mode == "floating"

        screen = QApplication.primaryScreen()
        if screen is None:
            return
        geom = screen.geometry()
        thickness = self._detect_taskbar_thickness()
        wave_sz = max(30, min(42, thickness - 6))

        drawer_rect, tab_rect = compute_drawer_and_tab_rects(
            edge=edge,
            retracted=retracted,
            floating=floating,
            screen_rect=RectSpec(geom.left(), geom.top(), geom.width(), geom.height()),
            bar_length=self.MAIN_BAR_LENGTH,
            thickness=thickness,
            offset=float(get_config("DOCK_OFFSET", 0.5)),
            float_x=int(get_config("HUD_FLOAT_X", geom.x() + 120)),
            float_y=int(get_config("HUD_FLOAT_Y", geom.y() + 120)),
            tab_length=self.TAB_LENGTH,
            tab_thickness=self.TAB_THICKNESS,
        )

        vertical = (not floating) and edge in ("left", "right")
        self._drawer.configure_and_show(
            rect=drawer_rect,
            vertical=vertical,
            rounded=floating,
            wave_size=wave_sz,
            visible=(not retracted),
        )

        if tab_rect is not None:
            self._tab.configure_geometry_hidden(edge=edge, retracted=retracted, rect=tab_rect)
        else:
            self._tab.setVisible(False)

    def _on_drawer_drag_started(self) -> None:
        if self._tab.isVisible():
            self._tab.setVisible(False)

    def _toggle_retracted(self) -> None:
        mode = str(get_config("HUD_MODE", "docked_expanded")).lower()
        new_mode = "docked_expanded" if mode == "docked_retracted" else "docked_retracted"
        set_config("HUD_MODE", new_mode, save=True, notify=False)
        self.apply_config_and_reposition()

    def _snap_or_float_after_drag(self) -> None:
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        geom = screen.geometry()
        rect = self._drawer.frameGeometry()
        payload = compute_snap_result(
            frame_rect=RectSpec(rect.left(), rect.top(), rect.width(), rect.height()),
            screen_rect=RectSpec(geom.left(), geom.top(), geom.width(), geom.height()),
            snap_dist=36,
        )
        update_config(payload, save=True, notify=True)

    def _enforce_topmost_zorder(self) -> None:
        if self._hidden_by_user or self._drawer._dragging:
            return
        if self._drawer.isVisible():
            place_topmost_over_taskbar(int(self._drawer.winId()))
        if self._tab.isVisible():
            place_topmost_over_taskbar(int(self._tab.winId()))


def create_app_icon() -> QIcon:
    custom_path = resolve_app_icon_path()
    if custom_path is not None:
        icon = QIcon(str(custom_path))
        if not icon.isNull():
            return icon

    from ui.activity_state import build_accent_tokens

    tokens = build_accent_tokens()
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(QPen(QColor(tokens["accent"]), 3.0))
    p.setBrush(QColor("#161b22"))
    p.drawRoundedRect(4, 4, 56, 56, 16, 16)

    p.setPen(QPen(QColor(tokens["highlight"]), 3.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(QRectF(25, 14, 14, 22), 7, 7)
    p.drawArc(QRectF(19, 22, 26, 20), 180 * 16, 180 * 16)
    p.drawLine(32, 42, 32, 50)
    p.drawLine(24, 50, 40, 50)
    p.end()
    return QIcon(pix)


class TrayController(QObject):
    """Contrôleur System Tray exclusif donnant accès à l'Atelier de Configuration et au HUD."""

    def __init__(self, hud: HudWindow, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._hud = hud
        self._tray = QSystemTrayIcon(create_app_icon(), self)
        self._tray.setToolTip(get_msg("app_name"))
        self._menu = QMenu()
        self._edge_actions: dict[str, QAction] = {}
        self._build_menu()
        self._tray.setContextMenu(self._menu)
        self._tray.activated.connect(self._on_tray_activated)
        hud_bridge.muted_changed.connect(self._sync_mute_action)
        hud_bridge.config_updated.connect(self.rebuild_texts)
        self._tray.show()

    def _build_menu(self) -> None:
        self._menu.clear()
        self._edge_actions.clear()

        self._act_settings = QAction(get_msg("tray_settings"), self._menu)
        font = self._act_settings.font()
        font.setBold(True)
        self._act_settings.setFont(font)
        self._act_settings.triggered.connect(hud_bridge.open_settings_requested.emit)
        self._menu.addAction(self._act_settings)

        self._act_help = QAction(get_msg("tray_help"), self._menu)
        self._act_help.triggered.connect(hud_bridge.open_help_requested.emit)
        self._menu.addAction(self._act_help)

        self._menu.addSeparator()

        self._act_mute = QAction(get_msg("tray_mute"), self._menu)
        self._act_mute.setCheckable(True)
        self._act_mute.setChecked(bool(get_config("IS_MUTED", False)))
        self._act_mute.toggled.connect(self._on_mute_toggled)
        self._menu.addAction(self._act_mute)

        dock_menu = self._menu.addMenu(get_msg("tray_dock_edge"))
        edge_group = QActionGroup(dock_menu)
        edge_group.setExclusive(True)
        current_mode = str(get_config("HUD_MODE", "docked_expanded")).lower()
        current_edge = "floating" if current_mode == "floating" else str(get_config("DOCK_EDGE", "top")).lower()

        for edge_key, msg_key in (
            ("top", "edge_top"),
            ("left", "edge_left"),
            ("right", "edge_right"),
            ("floating", "edge_floating"),
        ):
            act = QAction(get_msg(msg_key), dock_menu)
            act.setCheckable(True)
            act.setChecked(edge_key == current_edge)
            act.triggered.connect(lambda checked=False, e=edge_key: self._select_dock_edge(e))
            edge_group.addAction(act)
            dock_menu.addAction(act)
            self._edge_actions[edge_key] = act

        self._act_toggle_hud = QAction(get_msg("tray_show_hide"), self._menu)
        self._act_toggle_hud.triggered.connect(hud_bridge.toggle_hud_visibility_requested.emit)
        self._menu.addAction(self._act_toggle_hud)

        self._menu.addSeparator()

        self._act_quit = QAction(get_msg("tray_quit"), self._menu)
        self._act_quit.triggered.connect(hud_bridge.quit_requested.emit)
        self._menu.addAction(self._act_quit)

    def rebuild_texts(self) -> None:
        self._tray.setIcon(create_app_icon())
        self._build_menu()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            hud_bridge.open_settings_requested.emit()

    def _on_mute_toggled(self, checked: bool) -> None:
        set_config("IS_MUTED", bool(checked), save=True, notify=False)
        hud_bridge.muted_changed.emit(bool(checked))

    def _sync_mute_action(self, muted: bool) -> None:
        if self._act_mute.isChecked() != muted:
            self._act_mute.blockSignals(True)
            self._act_mute.setChecked(muted)
            self._act_mute.blockSignals(False)

    def _select_dock_edge(self, edge: str) -> None:
        if edge == "floating":
            set_config("HUD_MODE", "floating", save=True, notify=True)
        else:
            update_config({"DOCK_EDGE": edge, "HUD_MODE": "docked_expanded"}, save=True, notify=True)
        hud_bridge.dock_edge_requested.emit(edge)

    def hide(self) -> None:
        self._tray.hide()
