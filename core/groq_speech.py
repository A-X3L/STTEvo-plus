from __future__ import annotations

import io

from config import (
    DEFAULT_GROQ_LLM_MODEL,
    DEFAULT_GROQ_STT_MODEL,
    get_config,
    get_msg,
    normalize_groq_llm_model,
    normalize_groq_stt_model,
)
from core.security import redact_secrets_in_text
from core.text_processing import build_translation_system_prompt

try:
    from groq import Groq
except Exception:
    Groq = None  # type: ignore[assignment]


def transcribe_audio_groq(
    wav_bytes: bytes,
    api_key: str | None = None,
    stt_model: str | None = None,
) -> str:
    """Étage 1 Groq : transcription audio batch via Whisper."""
    if Groq is None:
        raise RuntimeError("Le package groq n'est pas installé.")

    key = str(api_key if api_key is not None else get_config("GROQ_API_KEY", "")).strip()
    if not key:
        raise ValueError(get_msg("err_no_groq_key"))

    model = normalize_groq_stt_model(
        stt_model or get_config("GROQ_STT_MODEL", DEFAULT_GROQ_STT_MODEL)
    )

    client = Groq(api_key=key)
    audio_file = io.BytesIO(wav_bytes)
    audio_file.name = "speech.wav"

    resp = client.audio.transcriptions.create(
        file=("speech.wav", audio_file.read()),
        model=model,
        response_format="text",
    )
    if isinstance(resp, str):
        return resp.strip()
    return str(getattr(resp, "text", "") or "").strip()


def translate_text_groq(
    transcript: str,
    target_lang: str,
    api_key: str | None = None,
    llm_model: str | None = None,
) -> str:
    """Étage 2 Groq : traduction, style et consigne de modération/ponctuation via LLM."""
    if Groq is None:
        raise RuntimeError("Le package groq n'est pas installé.")

    raw_text = (transcript or "").strip()
    if not raw_text:
        return ""

    key = str(api_key if api_key is not None else get_config("GROQ_API_KEY", "")).strip()
    if not key:
        raise ValueError(get_msg("err_no_groq_key"))

    model = normalize_groq_llm_model(
        llm_model or get_config("GROQ_LLM_MODEL", DEFAULT_GROQ_LLM_MODEL)
    )

    system_prompt = build_translation_system_prompt(target_lang=target_lang, input_is_audio=False)
    client = Groq(api_key=key)
    completion = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": raw_text},
        ],
        temperature=0.2,
    )
    choices = getattr(completion, "choices", None) or []
    if not choices:
        return ""
    msg = getattr(choices[0], "message", None)
    content = getattr(msg, "content", "") if msg is not None else ""
    return str(content or "").strip()


def run_groq_pipeline(wav_bytes: bytes, target_lang: str) -> tuple[str, str]:
    """Exécute le pipeline Groq 2 appels et retourne (transcription_brute, texte_traduit)."""
    transcript = transcribe_audio_groq(wav_bytes)
    if not transcript:
        return "", ""
    translated = translate_text_groq(transcript, target_lang=target_lang)
    return transcript, translated


def test_groq_connection(
    api_key: str,
    model: str = DEFAULT_GROQ_LLM_MODEL,
) -> tuple[bool, str]:
    """Teste la validité de la clé API Groq sans jamais exposer le secret."""
    key = str(api_key or "").strip()
    mdl = normalize_groq_llm_model(model)
    if not key:
        return False, get_msg("err_no_groq_key")
    if Groq is None:
        return False, "Le package groq n'est pas installé."
    try:
        client = Groq(api_key=key)
        completion = client.chat.completions.create(
            model=mdl,
            messages=[{"role": "user", "content": "ping"}],
            max_completion_tokens=8,
        )
        choices = getattr(completion, "choices", None) or []
        content = ""
        if choices:
            msg = getattr(choices[0], "message", None)
            content = redact_secrets_in_text(str(getattr(msg, "content", "") or "").strip()[:100], [key])
        return True, f"HTTP 200 — {content or 'OK'}"
    except Exception as exc:
        safe_err = redact_secrets_in_text(str(exc), [key])
        return False, f"Erreur Groq : {safe_err[:180]}"
