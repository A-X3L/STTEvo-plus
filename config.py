from __future__ import annotations

import copy
import json
import os
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from core.security import (
    API_KEY_FIELDS,
    decrypt_secret,
    encrypt_secret,
    is_dpapi_available,
    is_encrypted_secret,
    redact_secrets_in_text,
)

if TYPE_CHECKING:
    from PyQt6.QtCore import QObject, pyqtSignal
else:
    try:
        from PyQt6.QtCore import QObject, pyqtSignal
    except ImportError:  # Permet les tests unitaires hors environnement GUI PyQt6
        class _DummySignal:
            def __init__(self) -> None:
                self._callbacks: list[Any] = []

            def connect(self, cb: Any) -> None:
                self._callbacks.append(cb)

            def emit(self, *args: Any) -> None:
                for cb in list(self._callbacks):
                    cb(*args)

        class QObject:
            def __init__(self, parent: Any = None) -> None:
                pass

        def pyqtSignal(*_types: Any) -> _DummySignal:
            return _DummySignal()


def _resolve_runtime_dirs() -> tuple[Path, Path]:
    if getattr(sys, "frozen", False):
        base = Path(sys.executable).resolve().parent
        return base, Path(getattr(sys, "_MEIPASS", base))
    base = Path(__file__).resolve().parent
    return base, base


BASE_DIR, BUNDLE_DIR = _resolve_runtime_dirs()

CONFIG_PATH: Path = BASE_DIR / "config.json"
ASSETS_DIR: Path = BUNDLE_DIR / "assets"
SOUNDS_DIR: Path = ASSETS_DIR / "sounds"
CACHE_DIR: Path = BASE_DIR / "cache"
FLAGS_CACHE_DIR: Path = CACHE_DIR / "flags"
LOG_PATH: Path = BASE_DIR / "speech_to_translate.log"

SOUND_EVENT_KEYS: dict[str, tuple[str, str]] = {
    "dictation_start": ("SOUND_PATH_DICTATION_START", "dictation_start.wav"),
    "dictation_stop": ("SOUND_PATH_DICTATION_STOP", "dictation_stop.wav"),
    "command_enter": ("SOUND_PATH_COMMAND_ENTER", "command_enter.wav"),
    "command_exit": ("SOUND_PATH_COMMAND_EXIT", "command_exit.wav"),
}

VALID_SPEECH_ENGINES: tuple[str, ...] = ("gemini", "groq", "byok")
VALID_DOCK_EDGES: tuple[str, ...] = ("top", "left", "right")

# MODEL ID officiels du plan gratuit Groq (console.groq.com/docs/rate-limits).
DEFAULT_GROQ_STT_MODEL = "whisper-large-v3-turbo"
DEFAULT_GROQ_LLM_MODEL = "qwen/qwen3.8-27b"
GROQ_STT_MODELS: tuple[str, ...] = (
    "whisper-large-v3-turbo",
    "whisper-large-v3",
)
GROQ_LLM_MODELS: tuple[str, ...] = (
    "qwen/qwen3.8-27b",
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
)
# Anciens noms (sans préfixe ou modèle retiré du plan gratuit) -> MODEL ID canonique.
GROQ_LLM_MODEL_MIGRATIONS: dict[str, str] = {
    "qwen-3.8-27b": "qwen/qwen3.8-27b",
    "qwen/qwen3.8-27b": "qwen/qwen3.8-27b",
    "gpt-oss-120b": "openai/gpt-oss-120b",
    "openai/gpt-oss-120b": "openai/gpt-oss-120b",
    "gpt-oss-20b": "openai/gpt-oss-20b",
    "openai/gpt-oss-20b": "openai/gpt-oss-20b",
    "llama-3.3-70b-versatile": "qwen/qwen3.8-27b",
}


def normalize_groq_stt_model(value: Any) -> str:
    """Retourne un MODEL ID STT Groq valide (valeur vide -> défaut)."""
    model = str(value or "").strip()
    return model or DEFAULT_GROQ_STT_MODEL


def normalize_groq_llm_model(value: Any) -> str:
    """Migre les anciens noms Groq vers leur MODEL ID officiel complet."""
    model = str(value or "").strip()
    if not model:
        return DEFAULT_GROQ_LLM_MODEL
    return GROQ_LLM_MODEL_MIGRATIONS.get(model.lower(), model)
VALID_LLM_STYLES: tuple[str, ...] = ("formal", "standard", "casual", "custom")
VALID_MODERATION_MODES: tuple[str, ...] = ("mask", "replace", "block")
VALID_PUNCTUATION_MODES: tuple[str, ...] = ("prompt_only", "prompt_and_strip", "off")
VALID_KEY_STORAGE: tuple[str, ...] = ("dpapi", "plain")

LEGACY_AZURE_KEYS: tuple[str, ...] = (
    "AZURE_SPEECH_KEY",
    "AZURE_SPEECH_REGION",
    "AZURE_SOURCE_LANG",
    "AZURE_SILENCE_TIMEOUT_MS",
)

DEFAULT_CONFIG: dict[str, Any] = {
    "SPEECH_ENGINE": "gemini",
    "GEMINI_API_KEY": "",
    "GEMINI_MODEL": "gemini-flash-lite-latest",
    "GROQ_API_KEY": "",
    "GROQ_STT_MODEL": DEFAULT_GROQ_STT_MODEL,
    "GROQ_LLM_MODEL": DEFAULT_GROQ_LLM_MODEL,
    "BYOK_ENDPOINT": "",
    "BYOK_KEY": "",
    "BYOK_MODEL": "",
    "BYOK_INPUT_MODE": "text",
    "BYOK_AUDIO_PROVIDER": "gemini",
    "LLM_STYLE": "standard",
    "CUSTOM_LLM_PROMPT": "",
    "MODERATION_ENABLED": False,
    "MODERATION_MODE": "mask",
    "DICTIONARY_PERSONAL_PATH": "dictionary_personal.json",
    "FILTERS_PATH": "",
    "MAGIC_PHRASE": "evo changement de mode",
    "MAGIC_PHRASE_ENABLED": True,
    "COMMAND_MODE_TIMEOUT_SEC": 0,
    "PUNCTUATION_CLEANUP": "prompt_and_strip",
    "KEY_STORAGE": "dpapi",
    "TARGET_LANG": "en",
    "CUSTOM_LANGUAGES": [],
    "RECORD_MODE": "hold",
    "HOTKEY": "f8",
    "GAMEPAD_BUTTON": "R_THUMB",
    "AUTO_ENTER": False,
    "INJECTION_METHOD": "clipboard_paste",
    "SAMPLE_RATE": 16000,
    "MIC_GAIN": 1.0,
    "MIC_WINDOWS_VOLUME": 100,
    "DUCKING_LEVEL": 0.5,
    "INPUT_DEVICE": None,
    "UI_LANG": "fr",
    "SHOW_LANG_SELECTOR": True,
    "DOCK_EDGE": "top",
    "HUD_MODE": "docked_expanded",
    "DOCK_OFFSET": 0.5,
    "HUD_FLOAT_X": 120,
    "HUD_FLOAT_Y": 120,
    "ACRYLIC_OPACITY": 0.72,
    "ACCENT_COLOR_MODE": "windows",
    "CUSTOM_ACCENT_COLOR": "#22d3ee",
    "BG_IMAGE_ENABLED": False,
    "BG_IMAGE_PATH": "",
    "BG_IMAGE_OPACITY": 0.35,
    "COMMAND_RAINBOW_CYCLE_SEC": 3.5,
    "SOUNDS_ENABLED": True,
    "SOUNDS_VOLUME": 70,
    "SOUND_PATH_DICTATION_START": "",
    "SOUND_PATH_DICTATION_STOP": "",
    "SOUND_PATH_COMMAND_ENTER": "",
    "SOUND_PATH_COMMAND_EXIT": "",
    "IS_MUTED": False,
}

TARGET_LANGUAGES: list[dict[str, str]] = [
    {"code": "en", "flag": "gb", "fr": "Anglais (UK)", "en": "English (UK)"},
    {"code": "en-us", "flag": "us", "fr": "Anglais (US)", "en": "English (US)"},
    {"code": "fr", "flag": "fr", "fr": "Français", "en": "French"},
    {"code": "es", "flag": "es", "fr": "Espagnol", "en": "Spanish"},
    {"code": "de", "flag": "de", "fr": "Allemand", "en": "German"},
    {"code": "it", "flag": "it", "fr": "Italien", "en": "Italian"},
    {"code": "pt", "flag": "pt", "fr": "Portugais", "en": "Portuguese"},
    {"code": "ru", "flag": "ru", "fr": "Russe", "en": "Russian"},
    {"code": "uk", "flag": "ua", "fr": "Ukrainien", "en": "Ukrainian"},
    {"code": "ja", "flag": "jp", "fr": "Japonais", "en": "Japanese"},
    {"code": "ko", "flag": "kr", "fr": "Coréen", "en": "Korean"},
    {"code": "zh", "flag": "cn", "fr": "Chinois", "en": "Chinese"},
    {"code": "ar", "flag": "sa", "fr": "Arabe", "en": "Arabic"},
    {"code": "nl", "flag": "nl", "fr": "Néerlandais", "en": "Dutch"},
    {"code": "pl", "flag": "pl", "fr": "Polonais", "en": "Polish"},
    {"code": "tr", "flag": "tr", "fr": "Turc", "en": "Turkish"},
]

COUNTRY_ALIAS_MAP: dict[str, tuple[str, str, str, str]] = {
    "us": ("en-us", "us", "Anglais (US)", "English (US)"),
    "usa": ("en-us", "us", "Anglais (US)", "English (US)"),
    "en-us": ("en-us", "us", "Anglais (US)", "English (US)"),
    "uk": ("uk", "ua", "Ukrainien", "Ukrainian"),
    "ua": ("uk", "ua", "Ukrainien", "Ukrainian"),
    "gb": ("en", "gb", "Anglais (UK)", "English (UK)"),
    "en-gb": ("en", "gb", "Anglais (UK)", "English (UK)"),
    "jp": ("ja", "jp", "Japonais", "Japanese"),
    "kr": ("ko", "kr", "Coréen", "Korean"),
    "cn": ("zh", "cn", "Chinois", "Chinese"),
    "sv": ("sv", "se", "Suédois", "Swedish"),
    "se": ("sv", "se", "Suédois", "Swedish"),
    "da": ("da", "dk", "Danois", "Danish"),
    "dk": ("da", "dk", "Danois", "Danish"),
    "cs": ("cs", "cz", "Tchèque", "Czech"),
    "cz": ("cs", "cz", "Tchèque", "Czech"),
    "el": ("el", "gr", "Grec", "Greek"),
    "gr": ("el", "gr", "Grec", "Greek"),
    "fi": ("fi", "fi", "Finnois", "Finnish"),
    "no": ("no", "no", "Norvégien", "Norwegian"),
    "ro": ("ro", "ro", "Roumain", "Romanian"),
    "hu": ("hu", "hu", "Hongrois", "Hungarian"),
    "he": ("he", "il", "Hébreu", "Hebrew"),
    "hi": ("hi", "in", "Hindi", "Hindi"),
    "vi": ("vi", "vn", "Vietnamien", "Vietnamese"),
    "th": ("th", "th", "Thaï", "Thai"),
    "id": ("id", "id", "Indonésien", "Indonesian"),
}

MESSAGES_I18N: dict[str, dict[str, str]] = {
    "fr": {
        "app_name": "Speech to Translate Evolution+",
        "tray_settings": "Atelier de Configuration...",
        "tray_help": "Aide & Clés API",
        "tray_mute": "Couper le micro",
        "tray_dock_edge": "Bord d'ancrage",
        "tray_show_hide": "Afficher / Masquer le HUD",
        "tray_quit": "Quitter",
        "edge_top": "Haut",
        "edge_left": "Gauche",
        "edge_right": "Droite",
        "edge_floating": "Flottant",
        "hud_mute_tooltip": "Couper / Réactiver le micro",
        "hud_gain_tooltip": "Gain du microphone : {gain:.1f}x",
        "hud_mic_vol_tooltip": "Volume d'entrée micro (Windows) : {vol}%",
        "hud_wave_tooltip": "Cliquer pour démarrer ou arrêter la dictée",
        "hud_wave_command_tooltip": "Mode commande actif — cliquer pour dicter une commande (Échap ou clic droit pour quitter)",
        "hud_flag_tooltip": "Langue cible : {lang} (cliquer pour changer)",
        "hud_tab_expand": "Déplier le tiroir HUD",
        "hud_tab_retract": "Rétracter en languette",
        "state_repos": "Prêt",
        "state_ecoute": "Écoute en cours...",
        "state_transcription": "Traduction en cours...",
        "state_erreur": "Erreur de traduction",
        "state_commande": "Mode commande actif",
        "err_muted": "Microphone en sourdine : réactivez le micro pour dicter.",
        "err_no_gemini_key": "Clé API Gemini manquante dans l'Atelier de Configuration.",
        "err_no_groq_key": "Clé API Groq manquante dans l'Atelier de Configuration.",
        "err_no_byok_config": "Endpoint, modèle ou clé BYOK manquant dans l'Atelier de Configuration.",
        "err_empty_audio": "Aucun audio capturé.",
        "err_api_failure": "Échec de traduction : {detail}",
        "err_moderation_blocked": "Phrase bloquée par le filtre de modération.",
        "settings_title": "Atelier de Configuration — Speech to Translate Evolution+",
        "tab_general": "Général & Langues",
        "tab_engines": "Moteurs IA",
        "tab_audio": "Audio & Micro",
        "tab_inputs": "Raccourcis & Mode",
        "tab_dict_mod": "Dictionnaire & Modération",
        "tab_appearance": "Apparence",
        "tab_help": "Aide",
        "lbl_ui_lang": "Langue de l'interface",
        "lbl_target_lang": "Langue cible de traduction",
        "lbl_show_lang_selector": "Afficher le badge drapeau sur le HUD",
        "lbl_auto_enter": "Appuyer automatiquement sur Entrée après injection",
        "lbl_injection_method": "Méthode d'injection de texte",
        "inj_clipboard": "Presse-papiers + Ctrl+V (recommandé)",
        "inj_type": "Frappe clavier Unicode (SendInput)",
        "lbl_engine": "Moteur de reconnaissance & traduction",
        "engine_gemini": "Google Gemini Flash Lite (Multimodal)",
        "engine_groq": "Groq (Whisper STT + LLM)",
        "engine_byok": "BYOK (Endpoint compatible OpenAI)",
        "grp_gemini": "Google AI Studio — Gemini Flash Lite (google-genai)",
        "grp_groq": "Groq Cloud (Whisper + LLM)",
        "grp_byok": "BYOK (Endpoint compatible OpenAI)",
        "grp_postproc": "Post-traitement & Sécurité",
        "lbl_gemini_key": "Clé API Google Gemini",
        "lbl_gemini_model": "Modèle Gemini",
        "lbl_groq_key": "Clé API Groq",
        "lbl_groq_stt_model": "Modèle STT Groq (Whisper)",
        "lbl_groq_llm_model": "Modèle LLM Groq (Traduction)",
        "lbl_byok_endpoint": "Endpoint BYOK (URL complète)",
        "lbl_byok_key": "Clé API BYOK",
        "lbl_byok_model": "Modèle BYOK",
        "lbl_byok_input_mode": "Mode d'entrée BYOK",
        "byok_mode_text": "Texte uniquement — 2 étages (recommandé)",
        "byok_mode_audio": "Audio natif (endpoint multimodal)",
        "lbl_byok_audio_provider": "Fournisseur audio Étage 1",
        "provider_gemini": "Google Gemini Flash Lite",
        "provider_groq": "Groq Whisper",
        "btn_test_connection": "Tester la connexion",
        "testing_connection": "Test en cours...",
        "btn_test_byok": "Tester la connexion",
        "byok_testing": "Test en cours...",
        "lbl_punctuation_cleanup": "Nettoyage de ponctuation",
        "punct_prompt_and_strip": "Prompt LLM + strip segments courts (< 8 mots)",
        "punct_prompt_only": "Prompt LLM uniquement",
        "punct_off": "Désactivé",
        "lbl_key_storage": "Stockage des clés API",
        "key_storage_dpapi": "Chiffrement Windows DPAPI (recommandé)",
        "key_storage_plain": "Texte en clair (portable / debug)",
        "lbl_show_key": "Afficher",
        "lbl_input_device": "Microphone d'entrée (WASAPI)",
        "btn_refresh_devices": "Actualiser",
        "device_default": "Périphérique système par défaut",
        "lbl_sample_rate": "Fréquence d'échantillonnage",
        "lbl_mic_win_volume": "Volume d'entrée micro (Windows)",
        "lbl_mic_gain": "Gain logiciel (pré-amplification)",
        "lbl_ducking_level": "Atténuation audio pendant la dictée",
        "lbl_is_muted": "Microphone coupé au démarrage",
        "lbl_record_mode": "Mode de déclenchement",
        "mode_hold": "Maintenir la touche (Push-to-Talk)",
        "mode_toggle": "Appuyer pour démarrer / arrêter (Toggle)",
        "lbl_hotkey": "Raccourci clavier global",
        "btn_capture_hotkey": "Capturer une touche",
        "btn_capturing_hotkey": "Appuyez sur une combinaison...",
        "lbl_gamepad": "Raccourci manette Xbox (XInput)",
        "btn_capture_gamepad": "Capturer manette (8s)",
        "btn_capturing_gamepad": "Maintenez un ou plusieurs boutons ({sec}s)...",
        "btn_clear": "Effacer",
        "grp_command_mode": "Mode Commande & Phrase Magique (Tier 1)",
        "lbl_magic_phrase_enabled": "Activer la phrase magique vocale",
        "lbl_magic_phrase": "Phrase magique (toggle)",
        "lbl_command_timeout": "Délai d'expiration (0 = sans expiration, s)",
        "grp_personal_dict": "Dictionnaire personnel (corrections STT)",
        "grp_moderation": "Filtrage de modération (100 % local)",
        "lbl_moderation_enabled": "Activer le filtrage de modération local",
        "lbl_moderation_mode": "Comportement du filtre",
        "mod_mask": "Masquer par *** (mask)",
        "mod_replace": "Remplacer par un équivalent neutre (replace)",
        "mod_block": "Bloquer la phrase entière (block)",
        "btn_update_mod_base": "Mettre à jour la base",
        "mod_base_updating": "Téléchargement de la base EN...",
        "mod_base_status_ok": "Base EN (lecture seule, %APPDATA%) : {count} termes (LDNOOBW)",
        "mod_base_status_fallback": "Base EN absente : repli minimal local actif ({count} termes)",
        "btn_add_row": "Ajouter une ligne",
        "btn_edit_row": "Modifier",
        "btn_remove_row": "Supprimer la sélection",
        "col_wrong": "Terme erroné",
        "col_correct": "Correction",
        "col_case_sensitive": "Sensible à la casse",
        "col_category": "Catégorie",
        "col_pattern": "Mot / Motif",
        "col_is_regex": "Motif avancé",
        "col_replacement": "Remplacement",
        "tooltip_advanced_pattern": "Cochez pour interpréter le motif comme une expression régulière (ex. \\bmot\\b).",
        "tooltip_table_editable": "Double-cliquez sur une cellule ou sélectionnez une ligne puis cliquez sur Modifier.",
        "grp_appearance_glass": "Windows Terminal Acrylic",
        "grp_appearance_bg": "Image de fond",
        "lbl_acrylic_opacity": "Opacité du verre dépoli (Acrylique)",
        "lbl_accent_mode": "Couleur d'accentuation",
        "accent_windows": "Synchroniser avec Windows",
        "accent_custom": "Couleur personnalisée",
        "btn_pick_color": "Choisir une couleur...",
        "lbl_bg_image_enabled": "Afficher une image de fond dans le HUD (style Terminal)",
        "lbl_bg_image_path": "Image de fond",
        "btn_browse": "Parcourir...",
        "lbl_bg_image_opacity": "Opacité de l'image de fond",
        "lbl_rainbow_speed": "Vitesse du cycle arc-en-ciel",
        "rainbow_fast": "Rapide",
        "rainbow_balanced": "Équilibré",
        "rainbow_slow": "Lent",
        "grp_sounds": "Sons de déclenchement",
        "lbl_sounds_enabled": "Activer les sons de déclenchement",
        "lbl_sounds_volume": "Volume des sons",
        "lbl_sound_dictation_start": "Début de dictée",
        "lbl_sound_dictation_stop": "Fin de dictée",
        "lbl_sound_command_enter": "Entrée en mode commande",
        "lbl_sound_command_exit": "Sortie du mode commande",
        "sound_default_label": "Son par défaut",
        "btn_reset_sounds": "Réinitialiser les sons par défaut",
        "sound_dialog_filter": "Fichiers audio WAV (*.wav)",
        "btn_apply": "Appliquer",
        "btn_save": "Enregistrer",
        "btn_reset": "Valeurs par défaut",
        "btn_cancel": "Annuler",
        "lang_dialog_title": "Langue cible & Style",
        "lang_dialog_hint": "Sélectionnez la langue injectée :",
        "lbl_llm_style": "Registre / Style de réponse :",
        "style_standard": "Standard",
        "style_formal": "Formel / Courrier",
        "style_casual": "Familier / Gaming",
        "style_custom": "Personnalisé",
        "btn_edit_custom_prompt": "Éditer...",
        "custom_prompt_title": "Prompt personnalisé",
        "custom_prompt_hint": "Consigne système personnalisée (laisser vide pour utiliser le style Standard) :",
        "custom_prompt_placeholder": "Ex. : Traduis en gardant un ton naturel et direct, sans ponctuation finale...",
        "lang_add_placeholder": "Ajouter un code (ex: UK, US, SV, IT)...",
        "lang_add_btn": "Ajouter",
        "azure_migration_title": "Migration STTEvo+ — Retrait d'Azure Speech",
        "azure_migration_body": (
            "Microsoft Azure Speech SDK et le streaming continu ont été retirés de STTEvo+ "
            "pour unifier le pipeline 100 % batch (styles, modération locale et nettoyage de ponctuation).\n\n"
            "Vos autres réglages sont conservés et les anciennes clés Azure seront supprimées.\n"
            "Quel moteur souhaitez-vous utiliser désormais ?"
        ),
        "azure_migration_gemini": "Migrer vers Google Gemini Flash Lite (Recommandé)",
        "azure_migration_groq": "Migrer vers Groq (Whisper + LLM)",
        "help_title": "Aide — Speech to Translate Evolution+",
        "help_body": (
            "<h3>1. Google AI Studio — Gemini Flash Lite (Défaut)</h3>"
            "<p>Google AI Studio donne accès gratuitement au modèle multimodal <b>Gemini Flash Lite</b> sans carte bancaire requise :</p>"
            "<ol>"
            "<li>Ouvrez <a href='https://aistudio.google.com/apikey'>Google AI Studio — Clés API</a> et connectez-vous avec votre compte Google.</li>"
            "<li>Cliquez sur <b>Create API key</b> puis copiez la clé générée.</li>"
            "<li>Collez-la dans l'onglet <b>Moteurs IA → Clé API Google Gemini</b> et vérifiez via <b>Tester la connexion</b>.</li>"
            "</ol>"
            "<h3>2. Groq — Whisper + LLM (Alternative rapide)</h3>"
            "<p>Groq combine la transcription <b>whisper-large-v3-turbo</b> et un LLM rapide sans entraînement sur vos données :</p>"
            "<ol>"
            "<li>Créez une clé sur <a href='https://console.groq.com/keys'>console.groq.com/keys</a>.</li>"
            "<li>Collez-la dans <b>Moteurs IA → Clé API Groq</b>, sélectionnez le moteur <b>Groq</b> et cliquez sur <b>Tester la connexion</b>.</li>"
            "</ol>"
            "<h3>3. BYOK (Bring Your Own Key)</h3>"
            "<p>Compatible avec tout endpoint REST OpenAI (DeepSeek, OpenRouter, OpenAI, proxy Anthropic) en mode 2 étages (audio via Gemini/Groq puis post-traitement texte). Saisissez l'URL complète de complétion (ex. <code>https://api.deepseek.com/v1/chat/completions</code>) et testez via <b>Tester la connexion</b>.</p>"
            "<h3>4. Styles &amp; Prompt Personnalisé</h3>"
            "<p>Cliquez sur le <b>drapeau</b> du HUD pour changer la langue cible et le registre de réponse : <b>Standard</b>, <b>Formel / Courrier</b>, <b>Familier / Gaming</b> ou <b>Personnalisé</b> (ouvre une fenêtre modale multiligne ; vide = comportement Standard).</p>"
            "<h3>5. Mode Commande &amp; Épellation (Phrase magique)</h3>"
            "<p>Prononcez <b>« Evo changement de mode »</b> pour entrer en Mode Commande. Le mode reste actif jusqu'à votre sortie explicite :</p>"
            "<ul>"
            "<li><b>Dictée tampon</b> : vos phrases s'accumulent dans un tampon local sans injection immédiate.</li>"
            "<li><b>« envoie » / « valide »</b> : nettoie et injecte le contenu du tampon, puis le vide.</li>"
            "<li><b>« annule » / « efface »</b> : vide le tampon sans rien injecter.</li>"
            "<li><b>« remplace le dernier mot par <i>X</i> »</b> : corrige le dernier mot du tampon.</li>"
            "<li><b>« épelle le dernier mot »</b> puis alphabet OTAN/FR (ex. <i>« Québec William Echo Nicolas »</i> → <i>qwen</i>) : corrige le mot et l'enregistre dans votre dictionnaire personnel.</li>"
            "<li><b>« volume + » / « volume - »</b> : ajuste le volume principal Windows.</li>"
            "<li><b>Quitter le mode commande</b> : répétez <b>« Evo changement de mode »</b>, dites <b>« repasse en dictée »</b>, appuyez sur <b>Échap</b> ou faites un <b>clic droit</b> sur le HUD.</li>"
            "</ul>"
            "<h3>6. Dictionnaire &amp; Modération 100 % locale</h3>"
            "<p>La modération est entièrement locale (aucune requête IA). Une base anglaise en lecture seule (LDNOOBW) est stockée dans <code>%APPDATA%\\STTEvo+</code> via <b>Mettre à jour la base</b> ; vos mots français et motifs avancés (regex) personnalisés sont conservés séparément et modifiables par double-clic ou via le bouton <b>Modifier</b>.</p>"
        ),
    },
    "en": {
        "app_name": "Speech to Translate Evolution+",
        "tray_settings": "Configuration Workshop...",
        "tray_help": "Help & API Keys",
        "tray_mute": "Mute Microphone",
        "tray_dock_edge": "Dock Edge",
        "tray_show_hide": "Show / Hide HUD",
        "tray_quit": "Quit",
        "edge_top": "Top",
        "edge_left": "Left",
        "edge_right": "Right",
        "edge_floating": "Floating",
        "hud_mute_tooltip": "Mute / Unmute microphone",
        "hud_gain_tooltip": "Microphone gain: {gain:.1f}x",
        "hud_mic_vol_tooltip": "Microphone input volume (Windows): {vol}%",
        "hud_wave_tooltip": "Click to start or stop dictation",
        "hud_wave_command_tooltip": "Command mode active — click to speak a command (Escape or right-click to exit)",
        "hud_flag_tooltip": "Target language: {lang} (click to change)",
        "hud_tab_expand": "Expand HUD drawer",
        "hud_tab_retract": "Retract to tab",
        "state_repos": "Ready",
        "state_ecoute": "Listening...",
        "state_transcription": "Translating...",
        "state_erreur": "Translation error",
        "state_commande": "Command mode active",
        "err_muted": "Microphone is muted: unmute to dictate.",
        "err_no_gemini_key": "Missing Gemini API key in Configuration Workshop.",
        "err_no_groq_key": "Missing Groq API key in Configuration Workshop.",
        "err_no_byok_config": "Missing BYOK endpoint, model or key in Configuration Workshop.",
        "err_empty_audio": "No audio captured.",
        "err_api_failure": "Translation failed: {detail}",
        "err_moderation_blocked": "Utterance blocked by moderation filter.",
        "settings_title": "Configuration Workshop — Speech to Translate Evolution+",
        "tab_general": "General & Languages",
        "tab_engines": "AI Engines",
        "tab_audio": "Audio & Mic",
        "tab_inputs": "Hotkeys & Mode",
        "tab_dict_mod": "Dictionary & Moderation",
        "tab_appearance": "Appearance",
        "tab_help": "Help",
        "lbl_ui_lang": "Interface Language",
        "lbl_target_lang": "Target Translation Language",
        "lbl_show_lang_selector": "Show flag badge on HUD",
        "lbl_auto_enter": "Automatically press Enter after injection",
        "lbl_injection_method": "Text Injection Method",
        "inj_clipboard": "Clipboard + Ctrl+V (recommended)",
        "inj_type": "Unicode Keystrokes (SendInput)",
        "lbl_engine": "Speech & Translation Engine",
        "engine_gemini": "Google Gemini Flash Lite (Multimodal)",
        "engine_groq": "Groq (Whisper STT + LLM)",
        "engine_byok": "BYOK (OpenAI-compatible Endpoint)",
        "grp_gemini": "Google AI Studio — Gemini Flash Lite (google-genai)",
        "grp_groq": "Groq Cloud (Whisper + LLM)",
        "grp_byok": "BYOK (OpenAI-compatible Endpoint)",
        "grp_postproc": "Post-processing & Security",
        "lbl_gemini_key": "Google Gemini API Key",
        "lbl_gemini_model": "Gemini Model",
        "lbl_groq_key": "Groq API Key",
        "lbl_groq_stt_model": "Groq STT Model (Whisper)",
        "lbl_groq_llm_model": "Groq LLM Model (Translation)",
        "lbl_byok_endpoint": "BYOK Endpoint (Full URL)",
        "lbl_byok_key": "BYOK API Key",
        "lbl_byok_model": "BYOK Model",
        "lbl_byok_input_mode": "BYOK Input Mode",
        "byok_mode_text": "Text only — 2-stage pipeline (recommended)",
        "byok_mode_audio": "Native audio (multimodal endpoint)",
        "lbl_byok_audio_provider": "Stage 1 Audio Provider",
        "provider_gemini": "Google Gemini Flash Lite",
        "provider_groq": "Groq Whisper",
        "btn_test_connection": "Test Connection",
        "testing_connection": "Testing...",
        "btn_test_byok": "Test Connection",
        "byok_testing": "Testing...",
        "lbl_punctuation_cleanup": "Punctuation Cleanup",
        "punct_prompt_and_strip": "LLM prompt + strip short segments (< 8 words)",
        "punct_prompt_only": "LLM prompt only",
        "punct_off": "Disabled",
        "lbl_key_storage": "API Key Storage",
        "key_storage_dpapi": "Windows DPAPI Encryption (recommended)",
        "key_storage_plain": "Plaintext (portable / debug)",
        "lbl_show_key": "Show",
        "lbl_input_device": "Input Microphone (WASAPI)",
        "btn_refresh_devices": "Refresh",
        "device_default": "System Default Device",
        "lbl_sample_rate": "Sample Rate",
        "lbl_mic_win_volume": "Microphone Input Volume (Windows)",
        "lbl_mic_gain": "Software Gain (Pre-amp)",
        "lbl_ducking_level": "Audio Attenuation during Dictation",
        "lbl_is_muted": "Start with microphone muted",
        "lbl_record_mode": "Trigger Mode",
        "mode_hold": "Hold to Talk (Push-to-Talk)",
        "mode_toggle": "Press to Start / Stop (Toggle)",
        "lbl_hotkey": "Global Keyboard Hotkey",
        "btn_capture_hotkey": "Capture Key",
        "btn_capturing_hotkey": "Press a key combo...",
        "lbl_gamepad": "Xbox Gamepad Shortcut (XInput)",
        "btn_capture_gamepad": "Capture Gamepad (8s)",
        "btn_capturing_gamepad": "Hold one or more buttons ({sec}s)...",
        "btn_clear": "Clear",
        "grp_command_mode": "Command Mode & Magic Phrase (Tier 1)",
        "lbl_magic_phrase_enabled": "Enable voice magic phrase",
        "lbl_magic_phrase": "Magic phrase (toggle)",
        "lbl_command_timeout": "Inactivity timeout (0 = unlimited, s)",
        "grp_personal_dict": "Personal Dictionary (STT corrections)",
        "grp_moderation": "Moderation Filter (100% local)",
        "lbl_moderation_enabled": "Enable local moderation filtering",
        "lbl_moderation_mode": "Filter behavior",
        "mod_mask": "Mask with *** (mask)",
        "mod_replace": "Replace with neutral equivalent (replace)",
        "mod_block": "Block entire utterance (block)",
        "btn_update_mod_base": "Update Base",
        "mod_base_updating": "Downloading EN base...",
        "mod_base_status_ok": "EN Base (read-only, %APPDATA%): {count} terms (LDNOOBW)",
        "mod_base_status_fallback": "EN Base missing: minimal local fallback active ({count} terms)",
        "btn_add_row": "Add Row",
        "btn_edit_row": "Edit",
        "btn_remove_row": "Remove Selected",
        "col_wrong": "Wrong term",
        "col_correct": "Correction",
        "col_case_sensitive": "Case sensitive",
        "col_category": "Category",
        "col_pattern": "Word / Pattern",
        "col_is_regex": "Advanced pattern",
        "col_replacement": "Replacement",
        "tooltip_advanced_pattern": "Check to interpret the Pattern column as a regular expression (e.g. \\bword\\b).",
        "tooltip_table_editable": "Double-click any cell or select a row and click Edit.",
        "grp_appearance_glass": "Windows Terminal Acrylic",
        "grp_appearance_bg": "Background Image",
        "lbl_acrylic_opacity": "Frosted Glass Opacity (Acrylic)",
        "lbl_accent_mode": "Accent Color",
        "accent_windows": "Sync with Windows",
        "accent_custom": "Custom Color",
        "btn_pick_color": "Pick Color...",
        "lbl_bg_image_enabled": "Use a background image in HUD (Terminal style)",
        "lbl_bg_image_path": "Background Image",
        "btn_browse": "Browse...",
        "lbl_bg_image_opacity": "Background Image Opacity",
        "lbl_rainbow_speed": "Rainbow cycle speed",
        "rainbow_fast": "Fast",
        "rainbow_balanced": "Balanced",
        "rainbow_slow": "Slow",
        "grp_sounds": "Trigger Sounds",
        "lbl_sounds_enabled": "Enable trigger sound effects",
        "lbl_sounds_volume": "Sound effects volume",
        "lbl_sound_dictation_start": "Dictation start",
        "lbl_sound_dictation_stop": "Dictation stop",
        "lbl_sound_command_enter": "Enter command mode",
        "lbl_sound_command_exit": "Exit command mode",
        "sound_default_label": "Default sound",
        "btn_reset_sounds": "Reset sounds to default",
        "sound_dialog_filter": "WAV audio files (*.wav)",
        "btn_apply": "Apply",
        "btn_save": "Save",
        "btn_reset": "Reset Defaults",
        "btn_cancel": "Cancel",
        "lang_dialog_title": "Target Language & Style",
        "lang_dialog_hint": "Select the target language to inject:",
        "lbl_llm_style": "Response Register / Style:",
        "style_standard": "Standard",
        "style_formal": "Formal / Email",
        "style_casual": "Casual / Gaming",
        "style_custom": "Custom",
        "btn_edit_custom_prompt": "Edit...",
        "custom_prompt_title": "Custom Prompt",
        "custom_prompt_hint": "Custom system instruction (leave empty to use Standard style):",
        "custom_prompt_placeholder": "E.g.: Translate naturally and concisely without a trailing period...",
        "lang_add_placeholder": "Add language code (e.g. UK, US, SV, IT)...",
        "lang_add_btn": "Add",
        "azure_migration_title": "STTEvo+ Migration — Azure Speech Removed",
        "azure_migration_body": (
            "Microsoft Azure Speech SDK and continuous streaming have been removed from STTEvo+ "
            "to unify the 100% batch pipeline (styles, local moderation, punctuation cleanup).\n\n"
            "Your other settings are preserved and legacy Azure keys will be deleted.\n"
            "Which engine would you like to use?"
        ),
        "azure_migration_gemini": "Migrate to Google Gemini Flash Lite (Recommended)",
        "azure_migration_groq": "Migrate to Groq (Whisper + LLM)",
        "help_title": "Help — Speech to Translate Evolution+",
        "help_body": (
            "<h3>1. Google AI Studio — Gemini Flash Lite (Default)</h3>"
            "<p>Google AI Studio gives free access to the multimodal <b>Gemini Flash Lite</b> model with no credit card required:</p>"
            "<ol>"
            "<li>Open <a href='https://aistudio.google.com/apikey'>Google AI Studio — API Keys</a> and sign in with your Google account.</li>"
            "<li>Click <b>Create API key</b> and copy the generated key.</li>"
            "<li>Paste it into <b>AI Engines → Google Gemini API Key</b> and verify with <b>Test Connection</b>.</li>"
            "</ol>"
            "<h3>2. Groq — Whisper + LLM (Fast Alternative)</h3>"
            "<p>Groq pairs <b>whisper-large-v3-turbo</b> transcription with a fast LLM and zero training on your data:</p>"
            "<ol>"
            "<li>Create an API key on <a href='https://console.groq.com/keys'>console.groq.com/keys</a>.</li>"
            "<li>Paste it into <b>AI Engines → Groq API Key</b>, select <b>Groq</b>, and click <b>Test Connection</b>.</li>"
            "</ol>"
            "<h3>3. BYOK (Bring Your Own Key)</h3>"
            "<p>Works with any OpenAI-compatible REST endpoint (DeepSeek, OpenRouter, OpenAI, etc.) using a 2-stage pipeline (audio via Gemini/Groq then text post-processing). Enter the full completions URL (e.g. <code>https://api.deepseek.com/v1/chat/completions</code>) and verify with <b>Test Connection</b>.</p>"
            "<h3>4. Styles &amp; Custom Prompt</h3>"
            "<p>Click the HUD <b>flag badge</b> to change target language and response style: <b>Standard</b>, <b>Formal / Email</b>, <b>Casual / Gaming</b>, or <b>Custom</b> (opens a dedicated multiline prompt dialog; empty falls back to Standard).</p>"
            "<h3>5. Command Mode &amp; Spelling (Magic Phrase)</h3>"
            "<p>Say <b>\"Evo changement de mode\"</b> to enter Command Mode. It stays active until you explicitly exit:</p>"
            "<ul>"
            "<li><b>Local buffer</b>: dictated phrases are held in a local buffer instead of being injected right away.</li>"
            "<li><b>\"envoie\" / \"valide\" / \"send\"</b>: cleans, injects, and clears the local buffer.</li>"
            "<li><b>\"annule\" / \"efface\" / \"cancel\"</b>: clears the buffer without injecting.</li>"
            "<li><b>\"remplace le dernier mot par <i>X</i>\"</b>: replaces the last buffered word.</li>"
            "<li><b>\"épelle le dernier mot\"</b> then NATO/French spelling (e.g. <i>\"Québec William Echo Nicolas\"</i> → <i>qwen</i>): fixes the word and saves it to your personal dictionary.</li>"
            "<li><b>\"volume +\" / \"volume -\"</b>: adjusts Windows master volume.</li>"
            "<li><b>Exit Command Mode</b>: repeat <b>\"Evo changement de mode\"</b>, say <b>\"repasse en dictée\"</b>, press <b>Escape</b>, or <b>right-click</b> the HUD.</li>"
            "</ul>"
            "<h3>6. Dictionary &amp; 100% Local Moderation</h3>"
            "<p>Moderation is 100% local (no AI prompt filtering). A read-only English word base (LDNOOBW) is downloaded into <code>%APPDATA%\\STTEvo+</code> via <b>Update Base</b>; your custom French/local terms and advanced patterns (regex) are stored separately and can be edited by double-clicking or clicking <b>Edit</b>.</p>"
        ),
    },
}


class HudBridge(QObject):
    """Pont de signaux thread-safe entre les workers backend et l'interface PyQt6."""

    state_changed = pyqtSignal(str)
    volume_changed = pyqtSignal(float)
    spectrum_changed = pyqtSignal(object)
    status_message = pyqtSignal(str, str)
    partial_text = pyqtSignal(str)
    final_text = pyqtSignal(str)
    muted_changed = pyqtSignal(bool)
    mic_gain_changed = pyqtSignal(float)
    target_lang_changed = pyqtSignal(str)
    mic_volume_changed = pyqtSignal(int)
    flag_loaded = pyqtSignal(str, str)
    config_updated = pyqtSignal()
    open_settings_requested = pyqtSignal()
    open_help_requested = pyqtSignal()
    open_lang_dialog_requested = pyqtSignal()
    toggle_hud_visibility_requested = pyqtSignal()
    dock_edge_requested = pyqtSignal(str)
    quit_requested = pyqtSignal()
    hotkey_captured = pyqtSignal(str)
    gamepad_captured = pyqtSignal(str)
    command_mode_changed = pyqtSignal(bool, str)
    command_buffer_changed = pyqtSignal(str)
    byok_test_finished = pyqtSignal(bool, str)
    gemini_test_finished = pyqtSignal(bool, str)
    groq_test_finished = pyqtSignal(bool, str)
    moderation_base_updated = pyqtSignal(bool, int, str)


hud_bridge = HudBridge()

_config_lock = threading.RLock()
_config_data: dict[str, Any] = copy.deepcopy(DEFAULT_CONFIG)
_pending_azure_migration: dict[str, Any] | None = None


def get_appdata_dir() -> Path:
    """Retourne le dossier utilisateur persistant (%APPDATA%\\STTEvo+ sous Windows)."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    else:
        base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "STTEvo+"


def ensure_directories() -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    FLAGS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    get_appdata_dir().mkdir(parents=True, exist_ok=True)


def resolve_app_icon_path() -> Path | None:
    """Retourne l'icône officielle STTEvo+ puis les icônes personnalisées de secours."""
    candidates = [
        ASSETS_DIR / "icons" / "STTEvo+.ico",
        ASSETS_DIR / "icons" / "STTEvo+.png",
    ]
    for folder in (ASSETS_DIR / "icons", ASSETS_DIR, BASE_DIR):
        for name in ("app_icon.ico", "app_icon.png", "icon.ico", "icon.png"):
            candidates.append(folder / name)
    for candidate in candidates:
        if candidate.exists() and candidate.is_file():
            return candidate
    return None


def resolve_sound_file_path(event_name: str) -> Path:
    """Résout le .wav personnalisé d'un événement ou se rabat silencieusement sur le son par défaut."""
    cfg_key, default_name = SOUND_EVENT_KEYS.get(event_name, ("", "dictation_start.wav"))
    if cfg_key:
        raw = str(get_config(cfg_key, "") or "").strip()
        if raw:
            custom_path = Path(raw)
            if not custom_path.is_absolute():
                custom_path = CONFIG_PATH.parent / custom_path
            try:
                if custom_path.exists() and custom_path.is_file() and custom_path.stat().st_size > 44:
                    return custom_path
            except Exception:
                pass
    bundled = SOUNDS_DIR / default_name
    if bundled.exists():
        return bundled
    return BASE_DIR / "assets" / "sounds" / default_name


def resolve_data_file_path(config_key: str, default_filename: str) -> Path:
    """Résout le chemin d'un fichier JSON de données relatif au dossier de config.json."""
    raw = str(get_config(config_key, default_filename) or default_filename).strip()
    candidate = Path(raw)
    if candidate.is_absolute():
        return candidate
    return CONFIG_PATH.parent / candidate


def resolve_user_filters_path() -> Path:
    """Résout le chemin des filtres utilisateur (%APPDATA%\\STTEvo+\\filters_user.json par défaut)."""
    raw = str(get_config("FILTERS_PATH", "") or "").strip()
    if raw and raw != "filters.json":
        candidate = Path(raw)
        if candidate.is_absolute():
            return candidate
        return get_appdata_dir() / candidate
    return get_appdata_dir() / "filters_user.json"


def get_moderation_base_path() -> Path:
    """Retourne le chemin lecture seule de la base anglaise téléchargée (%APPDATA%\\STTEvo+)."""
    return get_appdata_dir() / "moderation_base_en.json"


def _prepare_data_for_disk(data: dict[str, Any]) -> dict[str, Any]:
    """Chiffre les clés API au repos selon KEY_STORAGE avant écriture sur disque."""
    out = copy.deepcopy(data)
    storage_mode = str(out.get("KEY_STORAGE", "dpapi")).lower()
    if storage_mode not in VALID_KEY_STORAGE:
        storage_mode = "dpapi"
        out["KEY_STORAGE"] = storage_mode

    for field in API_KEY_FIELDS:
        val = str(out.get(field, "") or "")
        out[field] = encrypt_secret(val, storage_mode=storage_mode) if val else ""
    return out


def _normalize_loaded_values(merged: dict[str, Any]) -> bool:
    needs_resave = False

    groq_stt = normalize_groq_stt_model(merged.get("GROQ_STT_MODEL"))
    if merged.get("GROQ_STT_MODEL") != groq_stt:
        merged["GROQ_STT_MODEL"] = groq_stt
        needs_resave = True

    groq_llm = normalize_groq_llm_model(merged.get("GROQ_LLM_MODEL"))
    if merged.get("GROQ_LLM_MODEL") != groq_llm:
        merged["GROQ_LLM_MODEL"] = groq_llm
        needs_resave = True

    engine = str(merged.get("SPEECH_ENGINE", "gemini")).lower()
    if engine not in VALID_SPEECH_ENGINES:
        merged["SPEECH_ENGINE"] = "gemini"

    edge = str(merged.get("DOCK_EDGE", "top")).lower()
    if edge not in VALID_DOCK_EDGES:
        merged["DOCK_EDGE"] = "top"

    if str(merged.get("BYOK_INPUT_MODE", "text")).lower() not in ("text", "audio"):
        merged["BYOK_INPUT_MODE"] = "text"

    if str(merged.get("BYOK_AUDIO_PROVIDER", "gemini")).lower() not in ("gemini", "groq"):
        merged["BYOK_AUDIO_PROVIDER"] = "gemini"

    if str(merged.get("LLM_STYLE", "standard")).lower() not in VALID_LLM_STYLES:
        merged["LLM_STYLE"] = "standard"

    if str(merged.get("MODERATION_MODE", "mask")).lower() not in VALID_MODERATION_MODES:
        merged["MODERATION_MODE"] = "mask"

    if str(merged.get("PUNCTUATION_CLEANUP", "prompt_and_strip")).lower() not in VALID_PUNCTUATION_MODES:
        merged["PUNCTUATION_CLEANUP"] = "prompt_and_strip"

    if str(merged.get("KEY_STORAGE", "dpapi")).lower() not in VALID_KEY_STORAGE:
        merged["KEY_STORAGE"] = "dpapi"

    try:
        cyc = float(merged.get("COMMAND_RAINBOW_CYCLE_SEC", 3.5))
    except (TypeError, ValueError):
        cyc = 3.5
    merged["COMMAND_RAINBOW_CYCLE_SEC"] = max(2.0, min(8.0, round(cyc, 2)))

    try:
        snd_vol = int(merged.get("SOUNDS_VOLUME", 70))
    except (TypeError, ValueError):
        snd_vol = 70
    merged["SOUNDS_VOLUME"] = max(0, min(100, snd_vol))

    return needs_resave


def load_config(config_path: Path | None = None) -> dict[str, Any]:
    global _pending_azure_migration
    ensure_directories()
    target = config_path or CONFIG_PATH
    with _config_lock:
        merged = copy.deepcopy(DEFAULT_CONFIG)
        _pending_azure_migration = None
        needs_resave = False

        if target.exists():
            try:
                raw = json.loads(target.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    has_azure_keys = any(k in raw for k in LEGACY_AZURE_KEYS)
                    old_engine = str(raw.get("SPEECH_ENGINE", "")).lower()
                    if has_azure_keys or old_engine == "azure":
                        _pending_azure_migration = {
                            "detected": True,
                            "had_azure_key": bool(str(raw.get("AZURE_SPEECH_KEY", "")).strip()),
                            "old_engine": old_engine or "azure",
                        }
                        needs_resave = True

                    if str(raw.get("DOCK_EDGE", "")).lower() == "bottom":
                        raw["DOCK_EDGE"] = "top"
                        needs_resave = True

                    for key, val in raw.items():
                        if key in merged:
                            merged[key] = val

                    storage_mode = str(merged.get("KEY_STORAGE", "dpapi")).lower()
                    for field in API_KEY_FIELDS:
                        raw_secret = str(merged.get(field, "") or "")
                        if raw_secret:
                            if is_encrypted_secret(raw_secret):
                                merged[field] = decrypt_secret(raw_secret)
                            elif storage_mode == "dpapi" and is_dpapi_available():
                                needs_resave = True
            except Exception as exc:
                log_msg(f"Erreur lecture config.json: {exc}", level="WARN")
        else:
            needs_resave = True

        if _normalize_loaded_values(merged):
            needs_resave = True
        _config_data.clear()
        _config_data.update(merged)
        if needs_resave:
            _write_config_file(_config_data, target)
        return copy.deepcopy(_config_data)


def detect_legacy_azure_config() -> dict[str, Any] | None:
    """Retourne les métadonnées de migration Azure si détectée lors du dernier load_config()."""
    with _config_lock:
        return copy.deepcopy(_pending_azure_migration)


def migrate_legacy_azure_config(target_engine: str = "gemini", config_path: Path | None = None) -> dict[str, Any]:
    """Finalise la migration Azure → Gemini/Groq et nettoie l'état de migration en attente."""
    global _pending_azure_migration
    chosen = str(target_engine or "gemini").lower()
    if chosen not in ("gemini", "groq"):
        chosen = "gemini"
    with _config_lock:
        _config_data["SPEECH_ENGINE"] = chosen
        for k in LEGACY_AZURE_KEYS:
            _config_data.pop(k, None)
        _pending_azure_migration = None
        _write_config_file(_config_data, config_path)
        return copy.deepcopy(_config_data)


def _write_config_file(data: dict[str, Any], config_path: Path | None = None) -> None:
    target = config_path or CONFIG_PATH
    try:
        disk_payload = _prepare_data_for_disk(data)
        target.write_text(
            json.dumps(disk_payload, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
    except Exception as exc:
        print(f"[ERROR] Impossible d'écrire config.json: {exc}", file=sys.stderr)


def save_config(config_path: Path | None = None) -> None:
    with _config_lock:
        _write_config_file(_config_data, config_path)


def get_config(key: str, default: Any = None) -> Any:
    with _config_lock:
        return _config_data.get(key, DEFAULT_CONFIG.get(key, default))


def get_all_config() -> dict[str, Any]:
    with _config_lock:
        return copy.deepcopy(_config_data)


def set_config(key: str, value: Any, save: bool = True, notify: bool = False) -> None:
    with _config_lock:
        if key == "DOCK_EDGE" and str(value).lower() not in VALID_DOCK_EDGES:
            value = "top"
        _config_data[key] = value
        if save:
            _write_config_file(_config_data)
    if notify:
        hud_bridge.config_updated.emit()


def update_config(values: dict[str, Any], save: bool = True, notify: bool = True) -> None:
    with _config_lock:
        for key, val in values.items():
            if key in DEFAULT_CONFIG:
                if key == "DOCK_EDGE" and str(val).lower() not in VALID_DOCK_EDGES:
                    val = "top"
                _config_data[key] = val
        if save:
            _write_config_file(_config_data)
    if notify:
        hud_bridge.config_updated.emit()


def reset_config(save: bool = True, notify: bool = True) -> dict[str, Any]:
    global _pending_azure_migration
    with _config_lock:
        _pending_azure_migration = None
        _config_data.clear()
        _config_data.update(copy.deepcopy(DEFAULT_CONFIG))
        if save:
            _write_config_file(_config_data)
        snapshot = copy.deepcopy(_config_data)
    if notify:
        hud_bridge.config_updated.emit()
    return snapshot


def get_msg(key: str, **kwargs: Any) -> str:
    lang = str(get_config("UI_LANG", "fr")).lower()
    table = MESSAGES_I18N.get(lang, MESSAGES_I18N["fr"])
    template = table.get(key) or MESSAGES_I18N["fr"].get(key) or key
    if kwargs:
        try:
            return template.format(**kwargs)
        except Exception:
            return template
    return template


def get_all_target_languages() -> list[dict[str, str]]:
    """Fusionne les langues intégrées et les langues personnalisées sans doublon."""
    seen: set[str] = set()
    merged: list[dict[str, str]] = []
    custom = get_config("CUSTOM_LANGUAGES", [])
    items = list(TARGET_LANGUAGES)
    if isinstance(custom, list):
        items.extend(x for x in custom if isinstance(x, dict) and x.get("code"))

    for item in items:
        code = str(item.get("code", "")).strip().lower()
        if not code or code in seen:
            continue
        seen.add(code)
        merged.append(
            {
                "code": code,
                "flag": str(item.get("flag", code[:2])).strip().lower(),
                "fr": str(item.get("fr", code.upper())),
                "en": str(item.get("en", code.upper())),
            }
        )
    return merged


def add_custom_language(raw_code: str) -> dict[str, str] | None:
    """Ajoute une langue personnalisée par son code (ex: UK, US, SV) et la persiste."""
    norm = (raw_code or "").strip().lower().replace("_", "-")
    if not norm or len(norm) > 10:
        return None

    alias = COUNTRY_ALIAS_MAP.get(norm)
    if alias:
        code, flag, fr_name, en_name = alias
    else:
        code = norm
        flag = norm.split("-")[-1][:2]
        fr_name = code.upper()
        en_name = code.upper()

    for existing in get_all_target_languages():
        if existing["code"] == code:
            return existing

    entry = {"code": code, "flag": flag, "fr": fr_name, "en": en_name}
    with _config_lock:
        current = _config_data.get("CUSTOM_LANGUAGES", [])
        if not isinstance(current, list):
            current = []
        current.append(entry)
        _config_data["CUSTOM_LANGUAGES"] = current
        _write_config_file(_config_data)
    return entry


def get_target_language_info(code: str) -> dict[str, str]:
    norm = (code or "en").strip().lower()
    for item in get_all_target_languages():
        if item["code"] == norm:
            return item
    alias = COUNTRY_ALIAS_MAP.get(norm)
    if alias:
        c, f, fr_n, en_n = alias
        return {"code": c, "flag": f, "fr": fr_n, "en": en_n}
    return {"code": norm, "flag": norm.split("-")[-1][:2], "fr": norm.upper(), "en": norm.upper()}


def _collect_active_secrets() -> list[str]:
    with _config_lock:
        return [str(_config_data.get(field, "") or "") for field in API_KEY_FIELDS]


def log_msg(message: str, level: str = "INFO", i18n_key: str | None = None, **kwargs: Any) -> None:
    text = get_msg(i18n_key, **kwargs) if i18n_key else message
    text = redact_secrets_in_text(text, _collect_active_secrets())
    ts = datetime.now().strftime("%H:%M:%S")
    line = f"[{ts}] [{level}] {text}"
    try:
        print(line, flush=True)
    except Exception:
        pass
    try:
        with LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass
    if level in ("WARN", "ERROR"):
        try:
            hud_bridge.status_message.emit(level, text)
        except Exception:
            pass
