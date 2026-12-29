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


_COINIT_APARTMENTTHREADED = 0x2
_COINIT_S_OK = 0x00000000
_COINIT_S_FALSE = 0x00000001
_RPC_E_CHANGED_MODE = 0x80010106


def _co_initialize_thread() -> bool:
    """Initialise COM en STA sur le thread courant.

    Retourne True si l'appel doit être équilibré par CoUninitialize() dans le
    même thread, False si COM était déjà initialisé dans un autre modèle.
    """
    if sys.platform != "win32":
        return False
    import ctypes

    ole32 = ctypes.WinDLL("ole32")
    init = ole32.CoInitializeEx
    init.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    init.restype = ctypes.c_long
    hr = int(init(None, _COINIT_APARTMENTTHREADED)) & 0xFFFFFFFF
    if hr in (_COINIT_S_OK, _COINIT_S_FALSE):
        return True
    if hr == _RPC_E_CHANGED_MODE:
        return False
    raise OSError(f"CoInitializeEx a échoué (HRESULT=0x{hr:08X})")


def _co_uninitialize_thread() -> None:
    if sys.platform != "win32":
        return
    import ctypes

    ole32 = ctypes.WinDLL("ole32")
    uninit = ole32.CoUninitialize
    uninit.argtypes = []
    uninit.restype = None
    uninit()


def _release_com_pointer(ptr: object | None) -> None:
    """Libère explicitement un pointeur COM (Release) avant CoUninitialize()."""
    if ptr is None or not hasattr(ptr, "Release"):
        return
    try:
        if bool(ptr):
            ptr.Release()
    except Exception:
        pass
    try:
        ptr.__init__(None)
    except Exception:
        pass


def _run_with_endpoint_volume(
    data_flow: str,
    action: Callable[[object], object],
) -> object:
    """Exécute action(IAudioEndpointVolume) dans un appartement COM propre.

    Tous les pointeurs COM (énumérateur, IMMDevice, interface temporaire et
    IAudioEndpointVolume) sont libérés explicitement AVANT CoUninitialize().
    """
    if sys.platform != "win32":
        return None

    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

    com_initialized = _co_initialize_thread()
    device = None
    enumerator = None
    interface = None
    volume = None
    try:
        if data_flow == "capture":
            if hasattr(AudioUtilities, "GetMicrophone"):
                try:
                    device = AudioUtilities.GetMicrophone()
                except Exception:
                    device = None
            if device is None:
                enumerator = AudioUtilities.GetDeviceEnumerator()
                if enumerator is not None:
                    # eCapture = 1, eConsole = 0
                    device = enumerator.GetDefaultAudioEndpoint(1, 0)
        else:
            device = AudioUtilities.GetSpeakers()

        if device is None:
            return None

        volume = getattr(device, "EndpointVolume", None)
        if volume is None:
            interface = device.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
            if interface is None:
                return None
            volume = interface.QueryInterface(IAudioEndpointVolume)
        if volume is None:
            return None

        return action(volume)
    finally:
        _release_com_pointer(volume)
        volume = None
        _release_com_pointer(interface)
        interface = None
        _release_com_pointer(enumerator)
        enumerator = None
        _release_com_pointer(device)
        device = None
        if com_initialized:
            try:
                _co_uninitialize_thread()
            except Exception:
                pass


def get_windows_mic_volume() -> int | None:
    """Lit le volume d'entrée matériel (0..100) du microphone par défaut Windows."""
    if sys.platform != "win32":
        return None
    try:
        def _read(volume: object) -> int:
            scalar = float(volume.GetMasterVolumeLevelScalar())  # type: ignore[attr-defined]
            return max(0, min(100, int(round(scalar * 100.0))))

        result = _run_with_endpoint_volume("capture", _read)
        return result if isinstance(result, int) else None
    except Exception as exc:
        log_msg(f"Lecture volume micro Windows impossible: {exc}", level="WARN")
        return None


def set_windows_mic_volume(percent: int) -> bool:
    """Règle le volume d'entrée matériel (0..100) du microphone par défaut Windows via pycaw."""
    if sys.platform != "win32":
        return False
    clamped = max(0, min(100, int(percent)))
    try:
        def _write(volume: object) -> bool:
            volume.SetMasterVolumeLevelScalar(clamped / 100.0, None)  # type: ignore[attr-defined]
            return True

        result = _run_with_endpoint_volume("capture", _write)
        return bool(result)
    except Exception as exc:
        log_msg(f"Réglage volume micro Windows impossible: {exc}", level="WARN")
        return False


def compute_ducked_volume_scalar(original_scalar: float, duck_level: float) -> float:
    """Calcule le volume cible du ducking (DUCKING_LEVEL = part atténuée, 0.8 -> 20 % restant)."""
    original = max(0.0, min(1.0, float(original_scalar)))
    attenuation = max(0.0, min(1.0, float(duck_level)))
    return max(0.0, min(1.0, original * (1.0 - attenuation)))


class AudioDucker:
    """Atténue le volume principal Windows pendant la dictée et le restaure de façon garantie."""

    def __init__(self, duck_level: float | None = None) -> None:
        self._duck_level = float(
            get_config("DUCKING_LEVEL", 0.5) if duck_level is None else duck_level
        )
        self._duck_level = max(0.0, min(1.0, self._duck_level))
        self._original_scalar: float | None = None
        self._original_mute: int | None = None

    def __enter__(self) -> "AudioDucker":
        self.apply()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.restore()

    def apply(self) -> None:
        if sys.platform != "win32" or self._duck_level <= 0.0:
            return
        if self._original_scalar is not None:
            return
        captured: dict[str, float | int] = {}
        try:
            def _duck(volume: object) -> None:
                original_scalar = float(volume.GetMasterVolumeLevelScalar())  # type: ignore[attr-defined]
                original_mute = int(volume.GetMute())  # type: ignore[attr-defined]
                captured["scalar"] = original_scalar
                captured["mute"] = original_mute
                target_scalar = compute_ducked_volume_scalar(original_scalar, self._duck_level)
                if target_scalar < original_scalar:
                    volume.SetMasterVolumeLevelScalar(target_scalar, None)  # type: ignore[attr-defined]

            _run_with_endpoint_volume("render", _duck)
        except Exception as exc:
            log_msg(f"Audio ducking indisponible: {exc}", level="WARN")
        finally:
            if "scalar" in captured:
                self._original_scalar = float(captured["scalar"])
                self._original_mute = int(captured["mute"]) if "mute" in captured else None
            else:
                self._original_scalar = None
                self._original_mute = None

    def restore(self) -> None:
        original_scalar = self._original_scalar
        original_mute = self._original_mute
        self._original_scalar = None
        self._original_mute = None
        if sys.platform != "win32" or original_scalar is None:
            return
        try:
            def _restore(volume: object) -> None:
                volume.SetMasterVolumeLevelScalar(original_scalar, None)  # type: ignore[attr-defined]
                if original_mute is not None:
                    volume.SetMute(int(original_mute), None)  # type: ignore[attr-defined]

            _run_with_endpoint_volume("render", _restore)
        except Exception as exc:
            log_msg(f"Erreur restauration volume Windows: {exc}", level="WARN")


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
