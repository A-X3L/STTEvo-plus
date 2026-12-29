from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

from config import FLAGS_CACHE_DIR, ensure_directories, get_target_language_info, hud_bridge, log_msg

_flag_executor = ThreadPoolExecutor(max_workers=6, thread_name_prefix="flag_dl")
_pending_codes: set[str] = set()
_pending_lock = threading.Lock()


def get_flag_path(lang_code: str) -> Path:
    info = get_target_language_info(lang_code)
    country = info["flag"].lower()
    return FLAGS_CACHE_DIR / f"{country}.png"


def is_flag_cached(lang_code: str) -> bool:
    path = get_flag_path(lang_code)
    return path.exists() and path.stat().st_size > 100


def ensure_flag_async(lang_code: str) -> None:
    """Charge le drapeau depuis cache/flags/ ou le télécharge en arrière-plan via Flagcdn."""
    ensure_directories()
    norm = (lang_code or "en").strip().lower()
    path = get_flag_path(norm)
    if path.exists() and path.stat().st_size > 100:
        hud_bridge.flag_loaded.emit(norm, str(path))
        return

    with _pending_lock:
        if norm in _pending_codes:
            return
        _pending_codes.add(norm)

    _flag_executor.submit(_download_flag_worker, norm, path)


def _download_flag_worker(lang_code: str, target_path: Path) -> None:
    info = get_target_language_info(lang_code)
    country = info["flag"].lower()
    url = f"https://flagcdn.com/w80/{country}.png"
    tmp_path = target_path.with_suffix(".tmp")
    last_err: Exception | None = None

    try:
        for attempt in range(2):
            try:
                resp = requests.get(
                    url,
                    timeout=6.0,
                    headers={"User-Agent": "Mozilla/5.0 SpeechToTranslate/1.1"},
                )
                resp.raise_for_status()
                if len(resp.content) > 100:
                    tmp_path.write_bytes(resp.content)
                    tmp_path.replace(target_path)
                    hud_bridge.flag_loaded.emit(lang_code, str(target_path))
                    return
            except Exception as exc:
                last_err = exc
                if attempt == 0:
                    time.sleep(0.25)

        if last_err is not None:
            log_msg(f"Téléchargement drapeau impossible ({country}): {last_err}", level="WARN")
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        with _pending_lock:
            _pending_codes.discard(lang_code)
