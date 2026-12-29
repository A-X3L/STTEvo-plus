from __future__ import annotations

import json
import re
import threading
import unicodedata
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    import requests
except Exception:
    requests = None  # type: ignore[assignment]

from config import (
    get_config,
    get_moderation_base_path,
    get_msg,
    get_target_language_info,
    hud_bridge,
    log_msg,
    resolve_data_file_path,
    resolve_user_filters_path,
)

LDNOOBW_EN_URL = (
    "https://raw.githubusercontent.com/LDNOOBW/List-of-Dirty-Naughty-Obscene-and-Otherwise-Bad-Words/master/en"
)

# Repli minimal hors ligne uniquement si la base %APPDATA% n'a pas encore pu être téléchargée
MINIMAL_OFFLINE_FALLBACK_TERMS: tuple[str, ...] = (
    "fuck",
    "shit",
    "bitch",
    "asshole",
    "connard",
    "salope",
    "pute",
)

STYLE_INSTRUCTIONS: dict[str, str] = {
    "formal": (
        "Register: Formal / Professional Email. Use polite, complete phrasing with no slang, "
        "no casual abbreviations, and proper formal grammar."
    ),
    "standard": (
        "Register: Standard. Use clear, natural, everyday conversational phrasing."
    ),
    "casual": (
        "Register: Casual / Gaming. Preserve gaming callouts, slang, and common abbreviations "
        "naturally without over-formalizing."
    ),
}

_LEET_MAP = str.maketrans(
    {
        "0": "o",
        "1": "i",
        "!": "i",
        "|": "i",
        "3": "e",
        "4": "a",
        "@": "a",
        "$": "s",
        "5": "s",
        "7": "t",
        "+": "t",
    }
)

_mod_download_lock = threading.Lock()
_mod_download_running = False


def build_translation_system_prompt(
    target_lang: str,
    style: str | None = None,
    punctuation_cleanup: str | None = None,
    input_is_audio: bool = True,
    custom_prompt: str | None = None,
) -> str:
    """Construit la consigne système unifiée pour Gemini, Groq et BYOK (zéro modération LLM)."""
    lang_info = get_target_language_info(target_lang)
    lang_name = lang_info.get("en", target_lang.upper())

    eff_style = str(style or get_config("LLM_STYLE", "standard")).lower()
    if eff_style == "custom":
        eff_custom = str(
            get_config("CUSTOM_LLM_PROMPT", "") if custom_prompt is None else custom_prompt
        ).strip()
        if eff_custom:
            style_rule = f"Custom instruction: {eff_custom}"
        else:
            style_rule = STYLE_INSTRUCTIONS["standard"]
    else:
        style_rule = STYLE_INSTRUCTIONS.get(eff_style, STYLE_INSTRUCTIONS["standard"])

    eff_punct = str(punctuation_cleanup or get_config("PUNCTUATION_CLEANUP", "prompt_and_strip")).lower()

    if input_is_audio:
        lead = (
            f"You are a speech translator for desktop and multiplayer chat. "
            f"Listen to the spoken audio and translate it naturally into {lang_name} ({target_lang})."
        )
    else:
        lead = (
            f"You are a speech translator for desktop and multiplayer chat. "
            f"Translate the following spoken transcript naturally into {lang_name} ({target_lang})."
        )

    parts = [lead, style_rule]

    if eff_punct != "off":
        parts.append(
            "Punctuation rules: Do not punctuate thinking pauses or hesitations. "
            "Only terminate a sentence at a complete grammatical boundary. "
            "Do not add a trailing period to a segment that is not a complete sentence."
        )

    if bool(get_config("MAGIC_PHRASE_ENABLED", True)):
        magic = str(get_config("MAGIC_PHRASE", "evo changement de mode") or "evo changement de mode").strip()
        if magic:
            parts.append(
                f"If the speaker says '{magic}' or asks to toggle/switch command mode with 'Evo', "
                f"output '{magic}' verbatim without translating it."
            )

    parts.append(
        "Output ONLY the raw translated and styled text: no preamble, no quotes, no markdown, no explanations."
    )
    return " ".join(parts)


def strip_short_segment_punctuation(text: str, mode: str | None = None) -> str:
    """Supprime un point final isolé sur segment court (< 8 mots) sans majuscule suivante."""
    cleaned = re.sub(r"\s{2,}", " ", (text or "").strip())
    if not cleaned:
        return ""

    eff_mode = str(mode or get_config("PUNCTUATION_CLEANUP", "prompt_and_strip")).lower()
    if eff_mode in ("off", "prompt_only"):
        return cleaned

    def _replace_mid_period(match: re.Match[str]) -> str:
        prefix = cleaned[: match.start()]
        last_clause = re.split(r"[.!?…]+", prefix)[-1].strip()
        words = [w for w in last_clause.split() if w]
        if len(words) < 8:
            return " " + match.group(1)
        return match.group(0)

    cleaned = re.sub(r"(?<!\.)\.\s+([a-zà-öø-ÿ])", _replace_mid_period, cleaned)

    if not cleaned.endswith(("?", "!", "...", "…")):
        if re.search(r"(?<!\.)\.$", cleaned):
            words = [w for w in cleaned[:-1].strip().split() if w]
            if len(words) < 8:
                cleaned = cleaned[:-1].strip()

    return cleaned


def _get_dict_path(path: Path | None = None) -> Path:
    return path or resolve_data_file_path("DICTIONARY_PERSONAL_PATH", "dictionary_personal.json")


def _get_filters_path(path: Path | None = None) -> Path:
    return path or resolve_user_filters_path()


def load_personal_dictionary(path: Path | None = None) -> list[dict[str, Any]]:
    target = _get_dict_path(path)
    if not target.exists():
        return []
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            return []
        entries: list[dict[str, Any]] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            wrong = str(item.get("wrong", "")).strip()
            correct = str(item.get("correct", "")).strip()
            if wrong and correct:
                entries.append(
                    {
                        "wrong": wrong,
                        "correct": correct,
                        "case_sensitive": bool(item.get("case_sensitive", False)),
                    }
                )
        return entries
    except Exception as exc:
        log_msg(f"Erreur lecture dictionnaire personnel: {exc}", level="WARN")
        return []


def save_personal_dictionary(entries: list[dict[str, Any]], path: Path | None = None) -> None:
    target = _get_dict_path(path)
    cleaned: list[dict[str, Any]] = []
    for item in entries:
        wrong = str(item.get("wrong", "")).strip()
        correct = str(item.get("correct", "")).strip()
        if wrong and correct:
            cleaned.append(
                {
                    "wrong": wrong,
                    "correct": correct,
                    "case_sensitive": bool(item.get("case_sensitive", False)),
                }
            )
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(cleaned, indent=2, ensure_ascii=False), encoding="utf-8")


def add_personal_dictionary_entry(
    wrong: str,
    correct: str,
    case_sensitive: bool = False,
    path: Path | None = None,
) -> bool:
    w_clean = str(wrong or "").strip()
    c_clean = str(correct or "").strip()
    if not w_clean or not c_clean or w_clean.lower() == c_clean.lower():
        return False

    entries = load_personal_dictionary(path)
    for entry in entries:
        if entry["wrong"].lower() == w_clean.lower():
            if entry["correct"] == c_clean and entry["case_sensitive"] == bool(case_sensitive):
                return False
            entry["correct"] = c_clean
            entry["case_sensitive"] = bool(case_sensitive)
            save_personal_dictionary(entries, path)
            return True

    entries.append(
        {
            "wrong": w_clean,
            "correct": c_clean,
            "case_sensitive": bool(case_sensitive),
        }
    )
    save_personal_dictionary(entries, path)
    return True


def apply_personal_dictionary(
    text: str,
    entries: list[dict[str, Any]] | None = None,
    path: Path | None = None,
) -> str:
    out = str(text or "")
    if not out:
        return ""
    rules = entries if entries is not None else load_personal_dictionary(path)
    for item in rules:
        wrong = str(item.get("wrong", "")).strip()
        correct = str(item.get("correct", "")).strip()
        if not wrong or not correct:
            continue
        case_sensitive = bool(item.get("case_sensitive", False))
        escaped = re.escape(wrong)
        prefix = r"(?<!\w)" if re.match(r"^\w", wrong) else ""
        suffix = r"(?!\w)" if re.search(r"\w$", wrong) else ""
        flags = 0 if case_sensitive else re.IGNORECASE
        out = re.sub(f"{prefix}{escaped}{suffix}", lambda _m, repl=correct: repl, out, flags=flags)
    return out


def load_moderation_base_terms(base_path: Path | None = None) -> tuple[list[str], bool]:
    """Charge la base EN lecture seule depuis %APPDATA%\\STTEvo+ (ou repli minimal hors ligne)."""
    target = base_path or get_moderation_base_path()
    if target.exists():
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
            words = raw.get("words", []) if isinstance(raw, dict) else raw
            if isinstance(words, list):
                cleaned = [str(w).strip() for w in words if str(w).strip()]
                if cleaned:
                    return cleaned, True
        except Exception as exc:
            log_msg(f"Erreur lecture base modération %APPDATA%: {exc}", level="WARN")
    return list(MINIMAL_OFFLINE_FALLBACK_TERMS), False


def download_moderation_base(
    base_path: Path | None = None,
    timeout: int = 12,
    url: str = LDNOOBW_EN_URL,
) -> tuple[bool, int, str]:
    """Télécharge la base anglaise LDNOOBW et la stocke dans %APPDATA%\\STTEvo+ (lecture seule)."""
    target = base_path or get_moderation_base_path()
    try:
        if requests is not None:
            resp = requests.get(url, timeout=timeout)
            if resp.status_code >= 400:
                raise RuntimeError(f"HTTP {resp.status_code}")
            body = resp.text
        else:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                body = resp.read().decode("utf-8", errors="replace")

        seen: set[str] = set()
        words: list[str] = []
        for line in body.splitlines():
            w = line.strip()
            if not w or w.startswith("#"):
                continue
            key = w.lower()
            if key not in seen:
                seen.add(key)
                words.append(w)

        if not words:
            raise RuntimeError("Liste LDNOOBW vide.")

        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "source": "LDNOOBW/en",
            "read_only": True,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "words": words,
        }
        target.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        msg = get_msg("mod_base_status_ok", count=len(words))
        log_msg(f"Base modération EN mise à jour : {len(words)} termes.", level="INFO")
        return True, len(words), msg
    except Exception as exc:
        err = f"Échec téléchargement base modération : {exc}"
        log_msg(err, level="WARN")
        return False, 0, err


def ensure_moderation_base_async(force: bool = False) -> None:
    """Télécharge la base LDNOOBW en arrière-plan au premier lancement si absente de %APPDATA%."""
    global _mod_download_running
    if not force and get_moderation_base_path().exists():
        return
    with _mod_download_lock:
        if _mod_download_running:
            return
        _mod_download_running = True

    def _worker() -> None:
        global _mod_download_running
        try:
            ok, count, msg = download_moderation_base()
            hud_bridge.moderation_base_updated.emit(ok, count, msg)
        finally:
            with _mod_download_lock:
                _mod_download_running = False

    threading.Thread(target=_worker, name="moderation_base_download", daemon=True).start()


def load_filters(path: Path | None = None) -> dict[str, Any]:
    target = _get_filters_path(path)
    default_struct: dict[str, Any] = {
        "version": 1,
        "categories": {"insults": [], "sexual": [], "racial": []},
    }
    if not target.exists():
        return default_struct
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("categories"), dict):
            cats: dict[str, list[dict[str, Any]]] = {}
            for cat_name, items in raw["categories"].items():
                if not isinstance(items, list):
                    continue
                cats[str(cat_name)] = [
                    {
                        "pattern": str(x.get("pattern", "")).strip(),
                        "is_regex": bool(x.get("is_regex", False)),
                        "replacement": str(x.get("replacement", "***") or "***"),
                    }
                    for x in items
                    if isinstance(x, dict) and str(x.get("pattern", "")).strip()
                ]
            return {"version": int(raw.get("version", 1)), "categories": cats}
        if isinstance(raw, list):
            cats_flat: dict[str, list[dict[str, Any]]] = {"insults": [], "sexual": [], "racial": []}
            for x in raw:
                if isinstance(x, dict) and str(x.get("pattern", "")).strip():
                    cat = str(x.get("category", "insults"))
                    cats_flat.setdefault(cat, []).append(
                        {
                            "pattern": str(x.get("pattern", "")).strip(),
                            "is_regex": bool(x.get("is_regex", False)),
                            "replacement": str(x.get("replacement", "***") or "***"),
                        }
                    )
            return {"version": 1, "categories": cats_flat}
    except Exception as exc:
        log_msg(f"Erreur lecture filtres utilisateur: {exc}", level="WARN")
    return default_struct


def save_filters(data: dict[str, Any], path: Path | None = None) -> None:
    target = _get_filters_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def flatten_filter_rules(data: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    categories = data.get("categories", {}) if isinstance(data, dict) else {}
    if isinstance(categories, dict):
        for cat_name, items in categories.items():
            if not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict):
                    continue
                pat = str(item.get("pattern", "")).strip()
                if not pat:
                    continue
                rows.append(
                    {
                        "category": str(cat_name),
                        "pattern": pat,
                        "is_regex": bool(item.get("is_regex", False)),
                        "replacement": str(item.get("replacement", "***") or "***"),
                    }
                )
    return rows


def unflatten_filter_rules(rows: list[dict[str, Any]]) -> dict[str, Any]:
    categories: dict[str, list[dict[str, Any]]] = {"insults": [], "sexual": [], "racial": []}
    for row in rows:
        pat = str(row.get("pattern", "")).strip()
        if not pat:
            continue
        cat = str(row.get("category", "insults") or "insults").strip().lower()
        categories.setdefault(cat, []).append(
            {
                "pattern": pat,
                "is_regex": bool(row.get("is_regex", False)),
                "replacement": str(row.get("replacement", "***") or "***"),
            }
        )
    return {"version": 1, "categories": categories}


def _strip_accents_lower(value: str) -> str:
    nfd = unicodedata.normalize("NFD", str(value or "").lower())
    return "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")


def normalize_moderation_variants(token: str) -> tuple[str, str]:
    """Retourne (forme_sans_repetitions, forme_doubles_preserves) après accents/leetspeak/séparateurs."""
    base = _strip_accents_lower(token).translate(_LEET_MAP)
    alnum = re.sub(r"[^a-z0-9]", "", base)
    if not alnum:
        return "", ""
    collapsed_single = re.sub(r"(.)\1+", r"\1", alnum)
    collapsed_double = re.sub(r"(.)\1{2,}", r"\1\1", alnum)
    return collapsed_single, collapsed_double


def _collect_effective_rules(
    rules: list[dict[str, Any]] | None,
    path: Path | None,
) -> list[dict[str, Any]]:
    if rules is not None:
        return list(rules)
    if path is not None:
        return flatten_filter_rules(load_filters(path))

    # Production : fusionne règles utilisateur (%APPDATA%) + base anglaise (%APPDATA% ou repli minimal)
    user_rules = flatten_filter_rules(load_filters(None))
    base_terms, _ = load_moderation_base_terms()
    existing_pats = {str(r.get("pattern", "")).strip().lower() for r in user_rules}
    merged = list(user_rules)
    for term in base_terms:
        if term.lower() not in existing_pats:
            merged.append(
                {
                    "category": "base_en",
                    "pattern": term,
                    "is_regex": False,
                    "replacement": "***",
                }
            )
    return merged


def apply_local_moderation(
    text: str,
    enabled: bool | None = None,
    mode: str | None = None,
    rules: list[dict[str, Any]] | None = None,
    path: Path | None = None,
) -> tuple[str, bool]:
    """Filtre 100 % local (mask / replace / block) avec détection de variantes (accents, leetspeak, répétitions)."""
    out = str(text or "")
    eff_enabled = bool(get_config("MODERATION_ENABLED", False) if enabled is None else enabled)
    if not eff_enabled or not out:
        return out, False

    eff_mode = str(mode or get_config("MODERATION_MODE", "mask")).lower()
    if out.strip().upper() == "[BLOCKED]":
        if eff_mode == "block":
            return "", True
        return "***", False

    eff_rules = _collect_effective_rules(rules, path)

    # 1) Expressions exactes / multi-mots / motifs avancés (regex)
    variant_index: dict[str, str] = {}
    for rule in eff_rules:
        pat = str(rule.get("pattern", "")).strip()
        if not pat:
            continue
        is_regex = bool(rule.get("is_regex", False))
        replacement = str(rule.get("replacement", "***") or "***")
        sub_val = replacement if eff_mode == "replace" else "***"

        try:
            if is_regex:
                regex = re.compile(pat, re.IGNORECASE)
            else:
                esc = re.escape(pat)
                prefix = r"(?<!\w)" if re.match(r"^\w", pat) else ""
                suffix = r"(?!\w)" if re.search(r"\w$", pat) else ""
                regex = re.compile(f"{prefix}{esc}{suffix}", re.IGNORECASE)
        except re.error:
            regex = None

        if regex is not None and regex.search(out):
            if eff_mode == "block":
                return "", True
            out = regex.sub(lambda _m, r=sub_val: r, out)

        if not is_regex and " " not in pat:
            c1, c2 = normalize_moderation_variants(pat)
            if len(c1) >= 3:
                variant_index.setdefault(c1, sub_val)
            if len(c2) >= 3:
                variant_index.setdefault(c2, sub_val)

    # 2) Détection locale de variantes par mot (accents, leetspeak @/0/1/3/$, répétitions, f.u.c.k, f@ck, f*ck)
    if variant_index:
        def _match_wildcard_mask(raw_core: str) -> str | None:
            if not any(ch in raw_core for ch in ("*", "@", "#")):
                return None
            base_w = _strip_accents_lower(raw_core)
            parts: list[str] = []
            mask_count = 0
            for ch in base_w:
                if ch in ("*", "@", "#"):
                    parts.append("[a-z0-9]")
                    mask_count += 1
                elif ch in _LEET_MAP:
                    parts.append(_LEET_MAP[ch])
                elif ch.isalnum():
                    parts.append(ch)
            if mask_count == 0 or len(parts) < 4:
                return None
            try:
                wild_re = re.compile(f"^{''.join(parts)}$")
            except re.error:
                return None
            for key, repl_val in variant_index.items():
                if wild_re.match(key):
                    return repl_val
            return None

        def _replace_chunk(match: re.Match[str]) -> str:
            chunk = match.group(0)
            m_edges = re.match(r"^([^\w@$!+|]*)(.*?)([^\w@$!+|]*)$", chunk)
            if not m_edges:
                return chunk
            lead, core, trail = m_edges.groups()
            if not core:
                return chunk
            c1, c2 = normalize_moderation_variants(core)
            repl = variant_index.get(c2) or variant_index.get(c1) or _match_wildcard_mask(core)
            if repl is None:
                return chunk
            if eff_mode == "block":
                raise StopIteration()
            return f"{lead}{repl}{trail}"

        try:
            out = re.sub(r"\S+", _replace_chunk, out)
        except StopIteration:
            return "", True

    return out, False


def postprocess_outgoing_text(text: str) -> tuple[str, bool]:
    """Pipeline post-traitement 100 % local avant injection : nettoyage -> dictionnaire -> modération locale."""
    cleaned = (text or "").strip().strip('"').strip("'").strip()
    if not cleaned:
        return "", False
    cleaned = strip_short_segment_punctuation(cleaned)
    cleaned = apply_personal_dictionary(cleaned)
    cleaned, blocked = apply_local_moderation(cleaned)
    if blocked:
        return "", True
    return cleaned.strip(), False
