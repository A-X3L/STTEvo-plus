from __future__ import annotations

import base64
import ctypes
import sys
from ctypes import wintypes
from typing import Iterable

DPAPI_PREFIX = "dpapi:"
API_KEY_FIELDS: tuple[str, ...] = ("GEMINI_API_KEY", "GROQ_API_KEY", "BYOK_KEY")

_CRYPTPROTECT_UI_FORBIDDEN = 0x01


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


def is_dpapi_available() -> bool:
    """Retourne True si l'API Windows DPAPI (crypt32.dll) est disponible."""
    if sys.platform != "win32":
        return False
    try:
        crypt32 = ctypes.windll.crypt32
        return hasattr(crypt32, "CryptProtectData") and hasattr(crypt32, "CryptUnprotectData")
    except Exception:
        return False


def _dpapi_protect(raw_bytes: bytes) -> bytes:
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32

    buf = (ctypes.c_ubyte * len(raw_bytes)).from_buffer_copy(raw_bytes)
    in_blob = _DATA_BLOB(len(raw_bytes), buf)
    out_blob = _DATA_BLOB()

    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "STTEvo+ API Key",
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError("CryptProtectData failed")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(out_blob.pbData)


def _dpapi_unprotect(cipher_bytes: bytes) -> bytes:
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32

    buf = (ctypes.c_ubyte * len(cipher_bytes)).from_buffer_copy(cipher_bytes)
    in_blob = _DATA_BLOB(len(cipher_bytes), buf)
    out_blob = _DATA_BLOB()

    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError("CryptUnprotectData failed")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            kernel32.LocalFree(out_blob.pbData)


def is_encrypted_secret(value: str) -> bool:
    return isinstance(value, str) and value.startswith(DPAPI_PREFIX)


def encrypt_secret(plain_text: str, storage_mode: str = "dpapi") -> str:
    """Chiffre un secret en base64 inline avec préfixe `dpapi:` si actif et supporté."""
    text = str(plain_text or "")
    if not text:
        return ""
    if is_encrypted_secret(text):
        if str(storage_mode).lower() == "plain":
            return decrypt_secret(text)
        return text
    if str(storage_mode).lower() != "dpapi" or not is_dpapi_available():
        return text
    protected = _dpapi_protect(text.encode("utf-8"))
    b64 = base64.b64encode(protected).decode("ascii")
    return f"{DPAPI_PREFIX}{b64}"


def decrypt_secret(stored_value: str) -> str:
    """Déchiffre un secret préfixé `dpapi:` (ou retourne la valeur brute si en clair)."""
    val = str(stored_value or "")
    if not val:
        return ""
    if not is_encrypted_secret(val):
        return val
    if not is_dpapi_available():
        return ""
    payload_b64 = val[len(DPAPI_PREFIX) :]
    try:
        raw_cipher = base64.b64decode(payload_b64.encode("ascii"), validate=True)
        plain_bytes = _dpapi_unprotect(raw_cipher)
        return plain_bytes.decode("utf-8")
    except Exception:
        return ""


def mask_secret(value: str) -> str:
    """Masque totalement une clé API pour l'affichage diagnostic ou les logs."""
    return "***" if str(value or "").strip() else ""


def redact_secrets_in_text(text: str, secrets: Iterable[str]) -> str:
    """Remplace toute occurrence de clé API en clair ou chiffrée par `***` avant journalisation."""
    out = str(text or "")
    for secret in secrets:
        s = str(secret or "").strip()
        if s and len(s) >= 4:
            out = out.replace(s, "***")
    return out
