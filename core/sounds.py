from __future__ import annotations

from pathlib import Path
from typing import Any

from PyQt6.QtCore import QObject, QUrl

try:
    from PyQt6.QtMultimedia import QSoundEffect
except Exception:
    QSoundEffect = None  # type: ignore[assignment]

from config import SOUND_EVENT_KEYS, get_config, hud_bridge, resolve_sound_file_path


class SoundFeedbackManager(QObject):
    """Lecteur d'effets sonores courts non bloquant et non superposable via PyQt6 QSoundEffect."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._effects: dict[str, Any] = {}
        self._loaded_paths: dict[str, Path] = {}
        self._prev_etat: str = "repos"

        self._load_all_effects()
        hud_bridge.state_changed.connect(self._on_state_changed)
        hud_bridge.command_mode_changed.connect(self._on_command_mode_changed)
        hud_bridge.config_updated.connect(self.reload_settings)

    def _create_effect(self, path: Path, volume_scalar: float) -> Any | None:
        if QSoundEffect is None:
            return None
        try:
            eff = QSoundEffect(self)
            eff.setSource(QUrl.fromLocalFile(str(path)))
            eff.setVolume(volume_scalar)
            return eff
        except Exception:
            return None

    def _load_all_effects(self) -> None:
        vol = max(0.0, min(1.0, float(get_config("SOUNDS_VOLUME", 70)) / 100.0))
        for event_name in SOUND_EVENT_KEYS:
            path = resolve_sound_file_path(event_name)
            existing = self._effects.get(event_name)
            if existing is None or self._loaded_paths.get(event_name) != path:
                eff = self._create_effect(path, vol)
                if eff is not None:
                    self._effects[event_name] = eff
                    self._loaded_paths[event_name] = path
            elif hasattr(existing, "setVolume"):
                existing.setVolume(vol)

    def reload_settings(self) -> None:
        self._load_all_effects()

    def is_any_playing(self) -> bool:
        for eff in self._effects.values():
            try:
                if eff is not None and bool(eff.isPlaying()):
                    return True
            except Exception:
                continue
        return False

    def play_event(self, event_name: str) -> bool:
        """Joue l'effet sonore de l'événement si activé, valide et sans superposition."""
        if not bool(get_config("SOUNDS_ENABLED", True)):
            return False
        if event_name not in SOUND_EVENT_KEYS:
            return False
        if self.is_any_playing():
            return False

        resolved = resolve_sound_file_path(event_name)
        vol = max(0.0, min(1.0, float(get_config("SOUNDS_VOLUME", 70)) / 100.0))
        eff = self._effects.get(event_name)
        if eff is None or self._loaded_paths.get(event_name) != resolved:
            eff = self._create_effect(resolved, vol)
            if eff is not None:
                self._effects[event_name] = eff
                self._loaded_paths[event_name] = resolved

        if eff is None:
            return False

        try:
            eff.setVolume(vol)
            eff.play()
            return True
        except Exception:
            return False

    def _on_state_changed(self, new_etat: str) -> None:
        norm = str(new_etat or "repos").lower()
        prev = self._prev_etat
        self._prev_etat = norm

        if norm == "ecoute" and prev != "ecoute":
            self.play_event("dictation_start")
        elif prev == "ecoute" and norm != "ecoute":
            self.play_event("dictation_stop")

    def _on_command_mode_changed(self, active: bool, _reason: str = "") -> None:
        if active:
            self.play_event("command_enter")
        else:
            self.play_event("command_exit")
