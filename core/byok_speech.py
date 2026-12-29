from __future__ import annotations

import base64
from typing import Any

try:
    import requests
except Exception:
    requests = None  # type: ignore[assignment]

from config import get_config, get_msg
from core.groq_speech import transcribe_audio_groq
from core.security import redact_secrets_in_text
from core.text_processing import build_translation_system_prompt

try:
    from google import genai
    from google.genai import types as genai_types
except Exception:
    genai = None  # type: ignore[assignment]
    genai_types = None  # type: ignore[assignment]

BYOK_REQUEST_TIMEOUT_SEC = 30
GEMINI_STAGE1_MODEL = "gemini-flash-lite-latest"


def _validate_byok_settings(endpoint: str, api_key: str, model: str) -> tuple[str, str, str]:
    ep = str(endpoint or "").strip()
    key = str(api_key or "").strip()
    mdl = str(model or "").strip()
    if not ep or not key or not mdl:
        raise ValueError(get_msg("err_no_byok_config"))
    if not (ep.startswith("http://") or ep.startswith("https://")):
        raise ValueError("BYOK_ENDPOINT doit être une URL HTTP(S) complète.")
    return ep, key, mdl


def transcribe_stage1_for_byok(wav_bytes: bytes, provider: str | None = None) -> str:
    """Étage 1 BYOK (audio → texte) via Gemini Flash Lite ou Groq Whisper."""
    eff_provider = str(provider or get_config("BYOK_AUDIO_PROVIDER", "gemini")).lower()
    if eff_provider == "groq":
        return transcribe_audio_groq(wav_bytes)

    if genai is None or genai_types is None:
        raise RuntimeError("Le package google-genai n'est pas installé.")
    gemini_key = str(get_config("GEMINI_API_KEY", "")).strip()
    if not gemini_key:
        raise ValueError(get_msg("err_no_gemini_key"))

    client = genai.Client(
        api_key=gemini_key,
        http_options=genai_types.HttpOptions(api_version="v1beta"),
    )
    stt_prompt = (
        "Transcribe the spoken audio verbatim in its original language. "
        "Output ONLY the raw spoken text with punctuation, no commentary."
    )
    resp = client.models.generate_content(
        model=GEMINI_STAGE1_MODEL,
        contents=[
            stt_prompt,
            genai_types.Part.from_bytes(data=wav_bytes, mime_type="audio/wav"),
        ],
    )
    return (getattr(resp, "text", "") or "").strip()


def _extract_chat_content(data: dict[str, Any]) -> str:
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    msg = choices[0].get("message", {}) if isinstance(choices[0], dict) else {}
    content = msg.get("content", "")
    if isinstance(content, list):
        parts = [str(p.get("text", "")) for p in content if isinstance(p, dict)]
        return "".join(parts).strip()
    return str(content or "").strip()


def call_byok_chat_completion(
    endpoint: str,
    api_key: str,
    model: str,
    system_prompt: str,
    user_text: str,
    timeout: int = BYOK_REQUEST_TIMEOUT_SEC,
) -> str:
    """Étage 2 BYOK (texte → texte) via POST HTTP direct (requests) compatible OpenAI."""
    ep, key, mdl = _validate_byok_settings(endpoint, api_key, model)
    payload = {
        "model": mdl,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_text},
        ],
        "temperature": 0.2,
    }
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    if requests is None:
        raise RuntimeError("Le package requests n'est pas installé.")
    resp = requests.post(ep, json=payload, headers=headers, timeout=timeout)
    if resp.status_code >= 400:
        snippet = redact_secrets_in_text(resp.text[:200], [key])
        raise RuntimeError(f"HTTP {resp.status_code}: {snippet}")
    data = resp.json()
    return _extract_chat_content(data)


def call_byok_audio_completion(
    endpoint: str,
    api_key: str,
    model: str,
    system_prompt: str,
    wav_bytes: bytes,
    timeout: int = BYOK_REQUEST_TIMEOUT_SEC,
) -> str:
    """Optionnel (uniquement si BYOK_INPUT_MODE == 'audio') : appel multimodal direct."""
    ep, key, mdl = _validate_byok_settings(endpoint, api_key, model)
    audio_b64 = base64.b64encode(wav_bytes).decode("ascii")
    payload = {
        "model": mdl,
        "messages": [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "Listen to this audio and follow the system instructions."},
                    {
                        "type": "input_audio",
                        "input_audio": {"data": audio_b64, "format": "wav"},
                    },
                ],
            },
        ],
        "temperature": 0.2,
    }
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    if requests is None:
        raise RuntimeError("Le package requests n'est pas installé.")
    resp = requests.post(ep, json=payload, headers=headers, timeout=timeout)
    if resp.status_code >= 400:
        snippet = redact_secrets_in_text(resp.text[:200], [key])
        raise RuntimeError(f"HTTP {resp.status_code}: {snippet}")
    data = resp.json()
    return _extract_chat_content(data)


def run_byok_pipeline(wav_bytes: bytes, target_lang: str) -> tuple[str, str]:
    """Exécute BYOK (2 étages texte par défaut, ou 1 appel audio si BYOK_INPUT_MODE == 'audio')."""
    ep = str(get_config("BYOK_ENDPOINT", "")).strip()
    key = str(get_config("BYOK_KEY", "")).strip()
    mdl = str(get_config("BYOK_MODEL", "")).strip()
    input_mode = str(get_config("BYOK_INPUT_MODE", "text")).lower()

    if input_mode == "audio":
        sys_prompt = build_translation_system_prompt(target_lang=target_lang, input_is_audio=True)
        out = call_byok_audio_completion(ep, key, mdl, sys_prompt, wav_bytes)
        return out, out

    transcript = transcribe_stage1_for_byok(wav_bytes)
    if not transcript:
        return "", ""
    sys_prompt = build_translation_system_prompt(target_lang=target_lang, input_is_audio=False)
    translated = call_byok_chat_completion(ep, key, mdl, sys_prompt, transcript)
    return transcript, translated


def test_byok_connection(
    endpoint: str,
    api_key: str,
    model: str,
    timeout: int = BYOK_REQUEST_TIMEOUT_SEC,
) -> tuple[bool, str]:
    """Effectue un POST minimal ping vers BYOK_ENDPOINT sans jamais exposer la clé API."""
    try:
        ep, key, mdl = _validate_byok_settings(endpoint, api_key, model)
    except Exception as exc:
        return False, str(exc)

    payload = {
        "model": mdl,
        "messages": [{"role": "user", "content": "ping"}],
        "max_completion_tokens": 16,
    }
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    if requests is None:
        return False, "Le package requests n'est pas installé."
    try:
        resp = requests.post(ep, json=payload, headers=headers, timeout=timeout)
        if resp.status_code == 400 and "max_completion_tokens" in (resp.text or "").lower():
            fallback_payload = {
                "model": mdl,
                "messages": [{"role": "user", "content": "ping"}],
            }
            resp = requests.post(ep, json=fallback_payload, headers=headers, timeout=timeout)
        snippet = redact_secrets_in_text((resp.text or "")[:180].strip().replace("\n", " "), [key])
        ok = 200 <= resp.status_code < 300
        return ok, f"HTTP {resp.status_code} — {snippet or 'OK'}"
    except Exception as exc:
        safe_err = redact_secrets_in_text(str(exc), [key])
        return False, f"Erreur connexion : {safe_err}"


def test_gemini_connection(
    api_key: str,
    model: str = GEMINI_STAGE1_MODEL,
    timeout: int = 15,
) -> tuple[bool, str]:
    """Teste la validité de la clé API Gemini via un appel minimal sans exposer la clé."""
    key = str(api_key or "").strip()
    mdl = str(model or GEMINI_STAGE1_MODEL).strip() or GEMINI_STAGE1_MODEL
    if not key:
        return False, get_msg("err_no_gemini_key")
    if genai is None or genai_types is None:
        return False, "Le package google-genai n'est pas installé."
    try:
        client = genai.Client(
            api_key=key,
            http_options=genai_types.HttpOptions(api_version="v1beta"),
        )
        resp = client.models.generate_content(model=mdl, contents="ping")
        text = redact_secrets_in_text((getattr(resp, "text", "") or "").strip()[:120], [key])
        return True, f"HTTP 200 — {text or 'OK'}"
    except Exception as exc:
        safe_err = redact_secrets_in_text(str(exc), [key])
        return False, f"Erreur Gemini : {safe_err[:180]}"
