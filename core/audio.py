from __future__ import annotations

import io
import sys
import threading
import time
import wave
from typing import Callable

from config import get_config, hud_bridge, log_msg

try:
    import numpy as np
except Exception:
    np = None  # type: ignore[assignment]

try:
    import sounddevice as sd
except Exception:
    sd = None  # type: ignore[assignment]

SPECTRUM_BAND_COUNT = 24


def filter_wasapi_input_devices(
    raw_devices: list[dict[str, object]],
    raw_hostapis: list[dict[str, object]],
) -> list[dict[str, object]]:
    """Filtre les périphériques d'entrée sur Windows WASAPI uniquement (sans doublons MME/DirectSound)."""
    wasapi_indices = {
        idx
        for idx, api in enumerate(raw_hostapis)
        if "wasapi" in str(api.get("name", "")).lower()
    }

    devices_list: list[dict[str, object]] = []
    seen_names: set[str] = set()

    for idx, dev in enumerate(raw_devices):
        max_in = int(dev.get("max_input_channels", 0) or 0)
        if max_in <= 0:
            continue
        hostapi_idx = dev.get("hostapi")
        if wasapi_indices and hostapi_idx not in wasapi_indices:
            continue

        name = str(dev.get("name", f"Device {idx}")).strip()
        norm_name = name.lower()
        if norm_name in seen_names:
            continue
        seen_names.add(norm_name)

        devices_list.append(
            {
                "index": idx,
                "name": name,
                "channels": max_in,
                "samplerate": int(dev.get("default_samplerate", 16000) or 16000),
            }
        )
    return devices_list


def list_input_devices() -> list[dict[str, object]]:
    """Retourne uniquement les microphones Windows WASAPI disponibles, dédoublonnés."""
    if sd is None:
        return []
    try:
        raw_devices = list(sd.query_devices())
        raw_hostapis = list(sd.query_hostapis())
        return filter_wasapi_input_devices(raw_devices, raw_hostapis)
    except Exception as exc:
        log_msg(f"Erreur énumération micros WASAPI: {exc}", level="WARN")
        return []


def compute_fft_bands(samples: np.ndarray, sample_rate: int, num_bands: int = SPECTRUM_BAND_COUNT) -> list[float]:
    """Calcule un spectre logarithmique lissé sur 24 bandes vocales (90 Hz -> 5500 Hz)."""
    if np is None or samples is None or getattr(samples, "size", 0) < 32:
        return [0.0] * num_bands

    windowed = samples * np.hanning(samples.size).astype(np.float32)
    fft_mag = np.abs(np.fft.rfft(windowed))
    freqs = np.fft.rfftfreq(samples.size, d=1.0 / max(8000, sample_rate))

    # Normalisation indépendante de la taille du bloc (équivalent 320 échantillons)
    scale = 320.0 / max(64.0, float(samples.size))
    edges = np.geomspace(90.0, min(5500.0, sample_rate * 0.48), num_bands + 1)
    raw_bands: list[float] = []
    for i in range(num_bands):
        mask = (freqs >= edges[i]) & (freqs < edges[i + 1])
        if np.any(mask):
            val = float(np.mean(fft_mag[mask])) * scale
        else:
            nearest = int(np.argmin(np.abs(freqs - (edges[i] + edges[i + 1]) * 0.5)))
            val = float(fft_mag[nearest]) * scale
        raw_norm = min(1.0, float(np.log1p(val * 2.2) / 2.25))
        gated = max(0.0, (raw_norm - 0.10) / 0.90)
        raw_bands.append(min(1.0, gated ** 1.10))

    # Lissage spatial 3 points entre bandes voisines pour éviter les pointes en étoile
    smoothed: list[float] = []
    for i in range(num_bands):
        left = raw_bands[i - 1] if i > 0 else raw_bands[i]
        right = raw_bands[i + 1] if i + 1 < num_bands else raw_bands[i]
        smoothed.append(round(min(1.0, max(0.0, 0.22 * left + 0.56 * raw_bands[i] + 0.22 * right)), 4))
    return smoothed


def _open_windows_mic_endpoint():
    """Retourne (volume_iface, com_initialized) pour le microphone d'entrée Windows par défaut."""
    from ctypes import POINTER, cast
    import comtypes
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

    comtypes.CoInitialize()
    try:
        mic_dev = None
        if hasattr(AudioUtilities, "GetMicrophone"):
            try:
                mic_dev = AudioUtilities.GetMicrophone()
            except Exception:
                mic_dev = None
        if mic_dev is None:
            enumerator = AudioUtilities.GetDeviceEnumerator()
            # eCapture = 1, eConsole = 0
            mic_dev = enumerator.GetDefaultAudioEndpoint(1, 0)
        if mic_dev is None:
            comtypes.CoUninitialize()
            return None, False
        volume = getattr(mic_dev, "EndpointVolume", None)
        if volume is None:
            interface = mic_dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
            volume = cast(interface, POINTER(IAudioEndpointVolume))
        return volume, True
    except Exception:
        try:
            comtypes.CoUninitialize()
        except Exception:
            pass
        raise


def get_windows_mic_volume() -> int | None:
    """Lit le volume d'entrée matériel (0..100) du microphone par défaut Windows."""
    if sys.platform != "win32":
        return None
    com_init = False
    try:
        volume, com_init = _open_windows_mic_endpoint()
        if volume is None:
            return None
        scalar = float(volume.GetMasterVolumeLevelScalar())
        return max(0, min(100, int(round(scalar * 100.0))))
    except Exception as exc:
        log_msg(f"Lecture volume micro Windows impossible: {exc}", level="WARN")
        return None
    finally:
        if com_init:
            try:
                import comtypes

                comtypes.CoUninitialize()
            except Exception:
                pass


def set_windows_mic_volume(percent: int) -> bool:
    """Règle le volume d'entrée matériel (0..100) du microphone par défaut Windows via pycaw."""
    if sys.platform != "win32":
        return False
    clamped = max(0, min(100, int(percent)))
    com_init = False
    try:
        volume, com_init = _open_windows_mic_endpoint()
        if volume is None:
            return False
        volume.SetMasterVolumeLevelScalar(clamped / 100.0, None)
        return True
    except Exception as exc:
        log_msg(f"Réglage volume micro Windows impossible: {exc}", level="WARN")
        return False
    finally:
        if com_init:
            try:
                import comtypes

                comtypes.CoUninitialize()
            except Exception:
                pass


class AudioDucker:
    """Atténue le volume principal Windows pendant la dictée et le restaure de façon garantie."""

    def __init__(self, duck_level: float | None = None) -> None:
        self._duck_level = float(
            get_config("DUCKING_LEVEL", 0.5) if duck_level is None else duck_level
        )
        self._duck_level = max(0.0, min(1.0, self._duck_level))
        self._volume_iface = None
        self._original_scalar: float | None = None
        self._original_mute: int | None = None
        self._com_initialized = False

    def __enter__(self) -> "AudioDucker":
        self.apply()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.restore()

    def apply(self) -> None:
        if sys.platform != "win32" or self._duck_level >= 0.99:
            return
        try:
            from ctypes import POINTER, cast
            import comtypes
            from comtypes import CLSCTX_ALL
            from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

            comtypes.CoInitialize()
            self._com_initialized = True

            speakers = AudioUtilities.GetSpeakers()
            volume = getattr(speakers, "EndpointVolume", None)
            if volume is None:
                interface = speakers.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
                volume = cast(interface, POINTER(IAudioEndpointVolume))

            self._volume_iface = volume
            self._original_scalar = float(volume.GetMasterVolumeLevelScalar())
            self._original_mute = int(volume.GetMute())

            target_scalar = max(0.0, min(1.0, self._original_scalar * self._duck_level))
            if target_scalar < self._original_scalar:
                volume.SetMasterVolumeLevelScalar(target_scalar, None)
        except Exception as exc:
            log_msg(f"Audio ducking indisponible: {exc}", level="WARN")
            self._volume_iface = None

    def restore(self) -> None:
        try:
            if self._volume_iface is not None and self._original_scalar is not None:
                try:
                    self._volume_iface.SetMasterVolumeLevelScalar(self._original_scalar, None)
                    if self._original_mute is not None:
                        self._volume_iface.SetMute(self._original_mute, None)
                except Exception as exc:
                    log_msg(f"Erreur restauration volume Windows: {exc}", level="WARN")
        finally:
            self._volume_iface = None
            self._original_scalar = None
            self._original_mute = None
            if self._com_initialized:
                try:
                    import comtypes

                    comtypes.CoUninitialize()
                except Exception:
                    pass
                self._com_initialized = False


class AudioCaptureSession:
    """Capture microphone mono 16-bit avec gain dynamique, RMS et spectre FFT 24 bandes."""

    def __init__(
        self,
        sample_rate: int | None = None,
        device: int | None = None,
        on_pcm_chunk: Callable[[bytes], None] | None = None,
    ) -> None:
        self.sample_rate = int(sample_rate or get_config("SAMPLE_RATE", 16000))
        cfg_dev = get_config("INPUT_DEVICE", None)
        self.device = device if device is not None else cfg_dev
        self._on_pcm_chunk = on_pcm_chunk

        self._frames: list[bytes] = []
        self._lock = threading.Lock()
        self._stream = None
        self._running = False
        self._last_emit = 0.0
        self._ema_level = 0.0
        self._ema_bands: list[float] = [0.0] * SPECTRUM_BAND_COUNT

    def start(self) -> None:
        if sd is None:
            raise RuntimeError("Module sounddevice introuvable.")
        if np is None:
            raise RuntimeError("Module numpy introuvable.")
        with self._lock:
            self._frames.clear()
            self._running = True
            self._ema_level = 0.0
            self._ema_bands = [0.0] * SPECTRUM_BAND_COUNT

        blocksize = max(256, int(self.sample_rate * 0.02))
        self._stream = sd.InputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="float32",
            device=self.device,
            blocksize=blocksize,
            callback=self._audio_callback,
        )
        self._stream.start()

    def _audio_callback(self, indata, frames: int, time_info, status) -> None:
        if not self._running or np is None:
            return
        gain = float(get_config("MIC_GAIN", 1.0))
        scaled = np.clip(indata[:, 0] * gain, -1.0, 1.0)

        now = time.monotonic()
        if now - self._last_emit >= 0.028:
            self._last_emit = now
            rms = float(np.sqrt(np.mean(scaled * scaled))) if scaled.size else 0.0
            raw_level = max(0.0, min(1.0, rms * 4.0))
            lvl_alpha = 0.36 if raw_level > self._ema_level else 0.18
            self._ema_level += (raw_level - self._ema_level) * lvl_alpha

            raw_bands = compute_fft_bands(scaled, self.sample_rate, SPECTRUM_BAND_COUNT)
            for idx in range(SPECTRUM_BAND_COUNT):
                b_alpha = 0.34 if raw_bands[idx] > self._ema_bands[idx] else 0.16
                self._ema_bands[idx] = round(
                    self._ema_bands[idx] + (raw_bands[idx] - self._ema_bands[idx]) * b_alpha,
                    4,
                )
            hud_bridge.volume_changed.emit(round(self._ema_level, 4))
            hud_bridge.spectrum_changed.emit(list(self._ema_bands))

        pcm16 = (scaled * 32767.0).astype(np.int16).tobytes()
        if self._on_pcm_chunk is not None:
            try:
                self._on_pcm_chunk(pcm16)
            except Exception:
                pass
        else:
            with self._lock:
                self._frames.append(pcm16)

    def stop(self) -> bytes:
        with self._lock:
            self._running = False
            self._ema_level = 0.0
            self._ema_bands = [0.0] * SPECTRUM_BAND_COUNT
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        hud_bridge.volume_changed.emit(0.0)
        hud_bridge.spectrum_changed.emit([0.0] * SPECTRUM_BAND_COUNT)
        with self._lock:
            raw_pcm = b"".join(self._frames)
            self._frames.clear()
            return raw_pcm

    def get_wav_bytes(self, raw_pcm: bytes) -> bytes:
        if not raw_pcm:
            return b""
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(self.sample_rate)
            wf.writeframes(raw_pcm)
        return buf.getvalue()
