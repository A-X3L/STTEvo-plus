from __future__ import annotations

import re
import threading
import unicodedata
from typing import Any, Callable

from config import get_config, hud_bridge, log_msg
from core.text_processing import add_personal_dictionary_entry

PHONETIC_ALPHABET: dict[str, str] = {
    # OTAN + Table française fusionnée
    "alpha": "a", "alfa": "a", "anatole": "a",
    "bravo": "b", "berthe": "b",
    "charlie": "c", "celestin": "c",
    "delta": "d", "desire": "d",
    "echo": "e", "eugene": "e",
    "foxtrot": "f", "francois": "f",
    "golf": "g", "gaston": "g",
    "hotel": "h", "henri": "h",
    "india": "i", "irma": "i",
    "juliett": "j", "juliet": "j", "joseph": "j",
    "kilo": "k", "kleber": "k",
    "lima": "l", "louis": "l",
    "mike": "m", "marcel": "m",
    "november": "n", "nicolas": "n",
    "oscar": "o",
    "papa": "p", "pierre": "p",
    "quebec": "q", "quintal": "q",
    "romeo": "r", "raoul": "r",
    "sierra": "s", "suzanne": "s",
    "tango": "t", "therese": "t",
    "uniform": "u", "ursule": "u",
    "victor": "v",
    "whiskey": "w", "william": "w",
    "xray": "x", "xavier": "x",
    "yankee": "y", "yvonne": "y",
    "zulu": "z", "zoulou": "z", "zoe": "z",
    # Ponctuation / séparateurs épellation
    "tiret": "-", "trait": "-", "hyphen": "-", "dash": "-",
    "point": ".", "dot": ".",
    "espace": " ", "space": " ",
    "underscore": "_", "souligne": "_",
    # Chiffres parlés
    "zero": "0", "un": "1", "one": "1", "deux": "2", "two": "2",
    "trois": "3", "three": "3", "quatre": "4", "four": "4",
    "cinq": "5", "five": "5", "six": "6", "sept": "7", "seven": "7",
    "huit": "8", "eight": "8", "neuf": "9", "nine": "9",
}

_MAGIC_VARIANTS: tuple[tuple[str, ...], ...] = (
    ("evo", "changement", "de", "mode"),
    ("evo", "change", "de", "mode"),
    ("evo", "change", "mode"),
    ("evo", "mode", "change"),
    ("evo", "mode", "switch"),
    ("evo", "switch", "mode"),
    ("evo", "command", "mode"),
)


def normalize_command_text(text: str) -> str:
    """Normalise un texte STT : minuscules, suppression accents et ponctuation."""
    raw = str(text or "").strip().lower()
    if not raw:
        return ""
    nfd = unicodedata.normalize("NFD", raw)
    no_accents = "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")
    no_punct = re.sub(r"[^\w\s+\-]", " ", no_accents)
    return re.sub(r"\s+", " ", no_punct).strip()


def levenshtein_distance(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        curr = [i]
        for j, cb in enumerate(b, start=1):
            cost = 0 if ca == cb else 1
            curr.append(min(curr[-1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def _fuzzy_token_match(token: str, target: str, max_dist: int = 2) -> bool:
    if token == target:
        return True
    if len(target) <= 2:
        return levenshtein_distance(token, target) <= 1
    return levenshtein_distance(token, target) <= max_dist


def matches_magic_phrase(text: str, configured_phrase: str | None = None) -> bool:
    """Détecte la phrase magique avec normalisation et tolérance Levenshtein <= 2."""
    norm = normalize_command_text(text)
    if not norm:
        return False

    phrase = configured_phrase if configured_phrase is not None else str(
        get_config("MAGIC_PHRASE", "evo changement de mode")
    )
    norm_cfg = normalize_command_text(phrase)

    # Normaliser certaines scissions fréquentes de STT ("he vo", "e vo" -> "evo")
    norm_merged = re.sub(r"\b(?:he|eh|e)\s+vo\b", "evo", norm)
    tokens = norm_merged.split()
    if not tokens:
        return False

    candidates: list[tuple[str, ...]] = []
    if norm_cfg:
        candidates.append(tuple(norm_cfg.split()))
    for var in _MAGIC_VARIANTS:
        if var not in candidates:
            candidates.append(var)

    for seq in candidates:
        n = len(seq)
        if len(tokens) < n:
            continue
        for start in range(len(tokens) - n + 1):
            window = tokens[start : start + n]
            if all(_fuzzy_token_match(w, t, max_dist=2) for w, t in zip(window, seq)):
                return True
    return False


def parse_phonetic_spelling(utterance: str) -> str:
    """Convertit une dictée lettre par lettre (OTAN + table française) en mot reconstitué."""
    norm = normalize_command_text(utterance)
    if not norm:
        return ""

    # Retirer un éventuel préfixe de commande d'épellation
    norm = re.sub(
        r"^(?:evo\s+)?(?:epelle|epeler|spell)(?:\s+le\s+(?:dernier\s+mot|mot\s+precedent))?\s*",
        "",
        norm,
    ).strip()

    tokens = norm.split()
    chars: list[str] = []
    for tok in tokens:
        if tok in PHONETIC_ALPHABET:
            chars.append(PHONETIC_ALPHABET[tok])
        elif len(tok) == 1 and tok.isalnum():
            chars.append(tok)
        else:
            # Tolérance Levenshtein <= 1 sur les mots phonétiques >= 4 lettres
            matched = None
            for key, val in PHONETIC_ALPHABET.items():
                if len(key) >= 4 and levenshtein_distance(tok, key) <= 1:
                    matched = val
                    break
            if matched is not None:
                chars.append(matched)
    return "".join(chars).strip()


class CommandModeManager:
    """Gestionnaire thread-safe du Mode Commande & Buffer local Tier 1 (Phase 1)."""

    def __init__(self, on_timeout: Callable[[], None] | None = None) -> None:
        self._lock = threading.RLock()
        self._active = False
        self._buffer_words: list[str] = []
        self._awaiting_spelling = False
        self._spelling_target = "last"  # "last" | "previous"
        self._timeout_timer: threading.Timer | None = None
        self._on_timeout = on_timeout

    @property
    def is_active(self) -> bool:
        with self._lock:
            return self._active

    @property
    def awaiting_spelling(self) -> bool:
        with self._lock:
            return self._awaiting_spelling

    def get_buffer_text(self) -> str:
        with self._lock:
            return " ".join(self._buffer_words).strip()

    def set_buffer_text(self, text: str) -> str:
        with self._lock:
            self._buffer_words = [w for w in (text or "").strip().split() if w]
            joined = self.get_buffer_text()
        hud_bridge.command_buffer_changed.emit(joined)
        return joined

    def append_to_buffer(self, text: str) -> str:
        words = [w for w in (text or "").strip().split() if w]
        if not words:
            return self.get_buffer_text()
        with self._lock:
            self._buffer_words.extend(words)
            joined = self.get_buffer_text()
            self._reset_timeout_locked()
        hud_bridge.command_buffer_changed.emit(joined)
        return joined

    def clear_buffer(self) -> None:
        with self._lock:
            self._buffer_words.clear()
            self._awaiting_spelling = False
        hud_bridge.command_buffer_changed.emit("")

    def enter(self, reason: str = "magic_phrase") -> bool:
        with self._lock:
            was_active = self._active
            self._active = True
            self._awaiting_spelling = False
            self._reset_timeout_locked()
        if not was_active:
            log_msg(f"Entrée en mode commande ({reason}).", level="INFO")
        hud_bridge.command_mode_changed.emit(True, reason)
        return True

    def exit(self, reason: str = "manual") -> bool:
        with self._lock:
            was_active = self._active
            self._active = False
            self._awaiting_spelling = False
            self._cancel_timeout_locked()
        if was_active:
            log_msg(f"Sortie du mode commande ({reason}).", level="INFO")
            hud_bridge.command_mode_changed.emit(False, reason)
        return was_active

    def toggle(self, reason: str = "magic_phrase") -> bool:
        with self._lock:
            if self._active:
                self.exit(reason)
                return False
            self.enter(reason)
            return True

    def stop(self) -> None:
        with self._lock:
            self._cancel_timeout_locked()
            self._active = False
            self._awaiting_spelling = False

    def _cancel_timeout_locked(self) -> None:
        if self._timeout_timer is not None:
            try:
                self._timeout_timer.cancel()
            except Exception:
                pass
            self._timeout_timer = None

    def _reset_timeout_locked(self) -> None:
        self._cancel_timeout_locked()
        if not self._active:
            return
        timeout_sec = int(get_config("COMMAND_MODE_TIMEOUT_SEC", 0) or 0)
        if timeout_sec <= 0:
            # Mode Commande persistant sans expiration automatique jusqu'à sortie explicite
            return
        timeout_sec = max(3, timeout_sec)
        timer = threading.Timer(float(timeout_sec), self._handle_timeout)
        timer.daemon = True
        timer.name = "command_mode_timeout"
        self._timeout_timer = timer
        timer.start()

    def _handle_timeout(self) -> None:
        exited = self.exit("timeout")
        if exited and self._on_timeout is not None:
            try:
                self._on_timeout()
            except Exception:
                pass

    def _replace_word_at(self, target_kind: str, replacement: str, learn: bool = False) -> tuple[str, str]:
        with self._lock:
            if not self._buffer_words:
                return "", ""
            idx = -1 if target_kind == "last" or len(self._buffer_words) < 2 else -2
            old_raw = self._buffer_words[idx]
            old_clean = re.sub(r"^[^\w]+|[^\w]+$", "", old_raw)
            if replacement:
                self._buffer_words[idx] = replacement
            else:
                self._buffer_words.pop(idx)
            joined = self.get_buffer_text()
        if learn and old_clean and replacement and old_clean.lower() != replacement.lower():
            add_personal_dictionary_entry(old_clean, replacement, case_sensitive=False)
        hud_bridge.command_buffer_changed.emit(joined)
        return old_clean, joined

    def process_utterance(self, raw_text: str) -> dict[str, Any]:
        """Interprète une prise vocale lorsque le Mode Commande est actif (Tier 1 buffer local)."""
        text = (raw_text or "").strip()
        if not text:
            return {"action": "noop", "buffer": self.get_buffer_text()}

        if bool(get_config("MAGIC_PHRASE_ENABLED", True)) and matches_magic_phrase(text):
            self.exit("magic_phrase")
            return {"action": "exit_command", "buffer": self.get_buffer_text()}

        with self._lock:
            self._reset_timeout_locked()
            in_spelling = self._awaiting_spelling
            target = self._spelling_target

        if in_spelling:
            spelled = parse_phonetic_spelling(text)
            with self._lock:
                self._awaiting_spelling = False
            if spelled:
                old_word, buf = self._replace_word_at(target, spelled, learn=True)
                return {
                    "action": "spelled",
                    "old_word": old_word,
                    "word": spelled,
                    "buffer": buf,
                }
            return {"action": "spelling_failed", "buffer": self.get_buffer_text()}

        norm = normalize_command_text(text)

        # 1. Sortie vocale explicite
        if any(
            _fuzzy_token_match(norm, pat, max_dist=2)
            for pat in ("repasse en dictee", "retour dictee", "mode dictee", "quitte commande")
        ):
            self.exit("voice_command")
            return {"action": "exit_command", "buffer": self.get_buffer_text()}

        # 2. Envoie le buffer local
        if norm in ("envoie", "envoyer", "valide", "valider", "injecte", "injecter", "send"):
            payload = self.get_buffer_text()
            self.clear_buffer()
            return {"action": "send", "text": payload, "buffer": ""}

        # 3. Annule / efface le buffer local
        if norm in ("annule", "annuler", "efface", "effacer", "supprime", "cancel", "clear"):
            self.clear_buffer()
            return {"action": "cancel", "buffer": ""}

        # 4. Volume + / -
        if norm in ("volume +", "volume plus", "monte le volume", "monte volume", "plus fort"):
            return {"action": "volume_up", "buffer": self.get_buffer_text()}
        if norm in ("volume -", "volume moins", "baisse le volume", "baisse volume", "moins fort"):
            return {"action": "volume_down", "buffer": self.get_buffer_text()}

        # 5. Remplace le dernier mot [par X]
        m_replace = re.match(
            r"^(?:evo\s+)?remplace(?:r)?\s+(?:le\s+)?dernier\s+mot(?:\s+par\s+(.+))?$",
            norm,
        )
        if m_replace:
            repl_norm = (m_replace.group(1) or "").strip()
            # Extraire le mot original avec sa casse si présent dans raw_text
            raw_match = re.search(r"\bpar\s+(.+)$", text, flags=re.IGNORECASE)
            repl_final = raw_match.group(1).strip().rstrip(".") if raw_match else repl_norm
            old_w, buf = self._replace_word_at("last", repl_final, learn=False)
            return {
                "action": "replace_last",
                "old_word": old_w,
                "word": repl_final,
                "buffer": buf,
            }

        # 6. Épellation du mot précédent ou dernier mot (inline ou en 2 temps)
        m_spell = re.match(
            r"^(?:evo\s+)?(?:epelle|epeler|spell)(?:\s+le\s+(dernier\s+mot|mot\s+precedent))?(?:\s+(.+))?$",
            norm,
        )
        if m_spell:
            target_phrase = (m_spell.group(1) or "").strip()
            inline_tail = (m_spell.group(2) or "").strip()
            target_kind = "previous" if "precedent" in target_phrase else "last"
            if inline_tail:
                spelled = parse_phonetic_spelling(inline_tail)
                if spelled:
                    old_w, buf = self._replace_word_at(target_kind, spelled, learn=True)
                    return {
                        "action": "spelled",
                        "old_word": old_w,
                        "word": spelled,
                        "buffer": buf,
                    }
            with self._lock:
                self._awaiting_spelling = True
                self._spelling_target = target_kind
            return {
                "action": "awaiting_spelling",
                "target": target_kind,
                "buffer": self.get_buffer_text(),
            }

        # 7. Dictée normale en Mode Commande → ajoutée au buffer local dédié (non injectée)
        buf = self.append_to_buffer(text)
        return {"action": "buffered", "buffer": buf}
