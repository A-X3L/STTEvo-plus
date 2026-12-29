from __future__ import annotations

import sys
import threading

from config import get_config, get_msg, hud_bridge, log_msg
from core.audio import AudioCaptureSession, AudioDucker
from core.byok_speech import run_byok_pipeline, transcribe_stage1_for_byok
from core.command_mode import CommandModeManager, matches_magic_phrase
from core.groq_speech import run_groq_pipeline, transcribe_audio_groq
from core.injector import inject_text
from core.text_processing import build_translation_system_prompt, postprocess_outgoing_text

try:
    from google import genai
    from google.genai import types as genai_types
except Exception:
    genai = None  # type: ignore[assignment]
    genai_types = None  # type: ignore[assignment]


def adjust_system_volume(delta: float) -> None:
    """Ajuste le volume principal Windows (+/-) pour les commandes Tier 1."""
    if sys.platform != "win32":
        return
    try:
        from ctypes import POINTER, cast
        import comtypes
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

        comtypes.CoInitialize()
        try:
            speakers = AudioUtilities.GetSpeakers()
            volume = getattr(speakers, "EndpointVolume", None)
            if volume is None:
                interface = speakers.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
                volume = cast(interface, POINTER(IAudioEndpointVolume))
            current = float(volume.GetMasterVolumeLevelScalar())
            target = max(0.0, min(1.0, current + float(delta)))
            volume.SetMasterVolumeLevelScalar(target, None)
        finally:
            comtypes.CoUninitialize()
    except Exception as exc:
        log_msg(f"Ajustement volume impossible: {exc}", level="WARN")


class TranslationPipeline:
    """Orchestrateur thread-safe 100% batch (Gemini / Groq / BYOK), Mode Commande Tier 1 et injection."""

    DEFAULT_GEMINI_MODEL = "gemini-flash-lite-latest"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._is_recording = False
        self._is_processing = False
        self._stop_event = threading.Event()
        self._worker_thread: threading.Thread | None = None
        self.command_mode = CommandModeManager()

    @property
    def is_recording(self) -> bool:
        with self._lock:
            return self._is_recording

    @property
    def is_busy(self) -> bool:
        with self._lock:
            return self._is_recording or self._is_processing

    def trigger(self, action: str = "toggle") -> None:
        """Démarre ou arrête la dictée instantanément, quelle que soit la fenêtre ayant le focus."""
        with self._lock:
            if action == "start":
                if self._is_recording or self._is_processing:
                    return
                if bool(get_config("IS_MUTED", False)):
                    log_msg("", level="WARN", i18n_key="err_muted")
                    return
                self._start_locked()
            elif action == "stop":
                if self._is_recording:
                    self._stop_event.set()
            else:
                if self._is_recording:
                    self._stop_event.set()
                elif not self._is_processing:
                    if bool(get_config("IS_MUTED", False)):
                        log_msg("", level="WARN", i18n_key="err_muted")
                        return
                    self._start_locked()

    def _start_locked(self) -> None:
        self._is_recording = True
        self._stop_event.clear()
        self._worker_thread = threading.Thread(
            target=self._run_session,
            name="speech_translation_worker",
            daemon=True,
        )
        self._worker_thread.start()

    def _validate_engine_config(self, engine: str) -> None:
        if engine == "groq":
            if not str(get_config("GROQ_API_KEY", "")).strip():
                raise ValueError(get_msg("err_no_groq_key"))
        elif engine == "byok":
            ep = str(get_config("BYOK_ENDPOINT", "")).strip()
            key = str(get_config("BYOK_KEY", "")).strip()
            mdl = str(get_config("BYOK_MODEL", "")).strip()
            if not ep or not key or not mdl:
                raise ValueError(get_msg("err_no_byok_config"))
            input_mode = str(get_config("BYOK_INPUT_MODE", "text")).lower()
            if input_mode == "text":
                provider = str(get_config("BYOK_AUDIO_PROVIDER", "gemini")).lower()
                if provider == "groq" and not str(get_config("GROQ_API_KEY", "")).strip():
                    raise ValueError(get_msg("err_no_groq_key"))
                if provider == "gemini" and not str(get_config("GEMINI_API_KEY", "")).strip():
                    raise ValueError(get_msg("err_no_gemini_key"))
        else:
            if not str(get_config("GEMINI_API_KEY", "")).strip():
                raise ValueError(get_msg("err_no_gemini_key"))

    def _capture_batch_wav(self) -> bytes:
        sample_rate = int(get_config("SAMPLE_RATE", 16000))
        capture = AudioCaptureSession(sample_rate=sample_rate)
        capture.start()
        try:
            self._stop_event.wait()
        finally:
            raw_pcm = capture.stop()

        if len(raw_pcm) < int(sample_rate * 2 * 0.15):
            return b""

        with self._lock:
            self._is_recording = False
            self._is_processing = True
        hud_bridge.state_changed.emit("transcription")
        return capture.get_wav_bytes(raw_pcm)

    def _run_session(self) -> None:
        engine = str(get_config("SPEECH_ENGINE", "gemini")).lower()
        target_lang = str(get_config("TARGET_LANG", "en")).lower()
        ducker = AudioDucker()

        try:
            self._validate_engine_config(engine)
            hud_bridge.state_changed.emit("ecoute")
            ducker.apply()

            wav_bytes = self._capture_batch_wav()
            if not wav_bytes:
                log_msg("", level="WARN", i18n_key="err_empty_audio")
                hud_bridge.state_changed.emit("repos")
                return

            if self.command_mode.is_active:
                transcript = self._transcribe_for_command_mode(engine, wav_bytes)
                self._handle_command_mode_transcript(transcript)
                hud_bridge.state_changed.emit("repos")
                return

            raw_transcript, translated = self._execute_engine(engine, wav_bytes, target_lang)

            if bool(get_config("MAGIC_PHRASE_ENABLED", True)) and (
                matches_magic_phrase(raw_transcript) or matches_magic_phrase(translated)
            ):
                self.command_mode.enter("magic_phrase")
                hud_bridge.state_changed.emit("repos")
                return

            final_text, blocked = postprocess_outgoing_text(translated)
            if blocked:
                log_msg("", level="WARN", i18n_key="err_moderation_blocked")
            elif final_text:
                log_msg(f"Traduction ({target_lang}): {final_text}", level="INFO")
                hud_bridge.final_text.emit(final_text)
                inject_text(final_text)
            else:
                log_msg("", level="WARN", i18n_key="err_empty_audio")

            hud_bridge.state_changed.emit("repos")

        except Exception as exc:
            log_msg(get_msg("err_api_failure", detail=str(exc)), level="ERROR")
            hud_bridge.state_changed.emit("erreur")
        finally:
            ducker.restore()
            hud_bridge.volume_changed.emit(0.0)
            with self._lock:
                self._is_recording = False
                self._is_processing = False

    def _execute_engine(self, engine: str, wav_bytes: bytes, target_lang: str) -> tuple[str, str]:
        if engine == "groq":
            return run_groq_pipeline(wav_bytes, target_lang)
        if engine == "byok":
            return run_byok_pipeline(wav_bytes, target_lang)
        translated = self._run_gemini_session(wav_bytes, target_lang)
        return translated, translated

    def _transcribe_for_command_mode(self, engine: str, wav_bytes: bytes) -> str:
        if engine == "groq":
            return transcribe_audio_groq(wav_bytes)
        if engine == "byok":
            input_mode = str(get_config("BYOK_INPUT_MODE", "text")).lower()
            if input_mode == "text":
                return transcribe_stage1_for_byok(wav_bytes)
            # En mode BYOK audio sans STT séparé, fallback sur Gemini ou BYOK
            if str(get_config("GEMINI_API_KEY", "")).strip():
                return self._run_gemini_transcribe_verbatim(wav_bytes)
            if str(get_config("GROQ_API_KEY", "")).strip():
                return transcribe_audio_groq(wav_bytes)
            _, txt = run_byok_pipeline(wav_bytes, str(get_config("TARGET_LANG", "en")).lower())
            return txt
        return self._run_gemini_transcribe_verbatim(wav_bytes)

    def _handle_command_mode_transcript(self, transcript: str) -> None:
        result = self.command_mode.process_utterance(transcript)
        action = result.get("action")
        if action == "send":
            payload = str(result.get("text", "")).strip()
            final_text, blocked = postprocess_outgoing_text(payload)
            if blocked:
                log_msg("", level="WARN", i18n_key="err_moderation_blocked")
            elif final_text:
                hud_bridge.final_text.emit(final_text)
                inject_text(final_text)
        elif action == "volume_up":
            adjust_system_volume(+0.10)
        elif action == "volume_down":
            adjust_system_volume(-0.10)

    def _run_gemini_transcribe_verbatim(self, wav_bytes: bytes) -> str:
        if genai is None or genai_types is None:
            raise RuntimeError("Le package google-genai n'est pas installé.")
        api_key = str(get_config("GEMINI_API_KEY", "")).strip()
        model_name = str(get_config("GEMINI_MODEL", self.DEFAULT_GEMINI_MODEL)).strip() or self.DEFAULT_GEMINI_MODEL
        client = genai.Client(
    api_key=api_key,
    http_options=genai_types.HttpOptions(api_version="v1beta"),
)
        prompt = (
            "Transcribe the spoken audio verbatim in its original language. "
            "Output ONLY the raw spoken text, no quotes, no markdown, no commentary."
        )
        response = client.models.generate_content(
            model=model_name,
            contents=[
                prompt,
                genai_types.Part.from_bytes(data=wav_bytes, mime_type="audio/wav"),
            ],
        )
        return (getattr(response, "text", "") or "").strip().strip('"').strip("'")

    def _run_gemini_session(self, wav_bytes: bytes, target_lang: str) -> str:
        if genai is None or genai_types is None:
            raise RuntimeError("Le package google-genai n'est pas installé.")

        api_key = str(get_config("GEMINI_API_KEY", "")).strip()
        model_name = str(get_config("GEMINI_MODEL", self.DEFAULT_GEMINI_MODEL)).strip() or self.DEFAULT_GEMINI_MODEL
        client = genai.Client(
    api_key=api_key,
    http_options=genai_types.HttpOptions(api_version="v1beta"),
)
        prompt = build_translation_system_prompt(target_lang=target_lang, input_is_audio=True)

        response = client.models.generate_content(
            model=model_name,
            contents=[
                prompt,
                genai_types.Part.from_bytes(data=wav_bytes, mime_type="audio/wav"),
            ],
        )
        text = getattr(response, "text", "") or ""
        return text.strip().strip('"').strip("'")


_pipeline = TranslationPipeline()


def declencher_action_micro(action: str = "toggle") -> None:
    """Point d'entrée unifié et thread-safe pour déclencher ou arrêter la dictée."""
    _pipeline.trigger(action)


def is_dictation_active() -> bool:
    return _pipeline.is_busy


def is_command_mode_active() -> bool:
    return _pipeline.command_mode.is_active


def exit_command_mode(reason: str = "manual") -> bool:
    return _pipeline.command_mode.exit(reason)


def get_command_mode_manager() -> CommandModeManager:
    return _pipeline.command_mode
