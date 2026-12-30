# Schéma `config.json` — STTEvo+ (Phase 1)

## Clés héritées (inchangées)
- `TARGET_LANG`, `CUSTOM_LANGUAGES`, `RECORD_MODE`, `HOTKEY`,
  `GAMEPAD_BUTTON`, `AUTO_ENTER`, `INJECTION_METHOD`, `SAMPLE_RATE`,
  `MIC_GAIN`, `DUCKING_LEVEL`, `INPUT_DEVICE`, `UI_LANG`,
  `SHOW_LANG_SELECTOR`, `HUD_MODE`, `DOCK_OFFSET`,
  `HUD_FLOAT_X`, `HUD_FLOAT_Y`, `ACRYLIC_OPACITY`, `ACCENT_COLOR_MODE`,
  `CUSTOM_ACCENT_COLOR`, `BG_IMAGE_ENABLED`, `BG_IMAGE_PATH`,
  `BG_IMAGE_OPACITY`, `IS_MUTED`, `GEMINI_API_KEY`, `GEMINI_MODEL`

## Apparence HUD

| Clé | Type | Plage UI | Valeur par défaut | Stockage |
|---|---|---:|---:|---|
| `ACRYLIC_OPACITY` | float | 0.10–0.95 (10–95 %) | `0.72` | fraction décimale ; pilote le voile RGBA Qt via `compute_acrylic_tint_alpha()` |
| `BG_IMAGE_OPACITY` | float | 0.05–0.85 (5–85 %) | `0.35` | fraction décimale ; opacité de l'image, couche distincte via `compute_bg_image_opacity()` |

**Attention :** ces valeurs ne correspondent pas directement à l'alpha final de la fenêtre. La composition combine le flou SWCA/DWM, le voile Qt et éventuellement l'image de fond. Dans l'état actuel du code, `compute_acrylic_tint_alpha()` mappe 0.10 → 12/255 et 0.95 → 242/255 (progression linéaire), et `compute_bg_image_opacity()` mappe 0.05 → 0.03 et 0.85 → 0.75 (courbe non linéaire). L'appel SWCA Acrylic utilise `AccentFlags=0` pour que le matériau système ne superpose pas de couche sombre fixe par-dessus le voile Qt (nécessaire pour que la progression 10 → 95 % reste perceptible).

## Clés supprimées (migration requise)
- ❌ `AZURE_SPEECH_KEY`
- ❌ `AZURE_SPEECH_REGION`
- ❌ `AZURE_SOURCE_LANG`
  → À détecter dans `main.py` au premier lancement et à supprimer
    silencieusement après avertissement utilisateur.

## Clés modifiées
- `SPEECH_ENGINE` : valeurs autorisées `"gemini"` | `"groq"` | `"byok"`
  (défaut : `"gemini"`). L'ancienne valeur `"azure"` doit être migrée
  automatiquement vers `"gemini"` ou `"groq"`.
- `DOCK_EDGE` : valeurs autorisées `"top"` | `"left"` | `"right"`
  (défaut : `"top"`). L'ancienne valeur `"bottom"` est supprimée et migrée
  silencieusement vers `"top"`.

## Nouvelles clés

### Groq
- `GROQ_API_KEY` : string, `""`
- `GROQ_STT_MODEL` : `"whisper-large-v3-turbo"` | `"whisper-large-v3"` (défaut : `"whisper-large-v3-turbo"`)
- `GROQ_LLM_MODEL` : `"qwen/qwen3.8-27b"` | `"openai/gpt-oss-120b"` | `"openai/gpt-oss-20b"` (défaut : `"qwen/qwen3.8-27b"`)
  - MODEL ID officiels du plan gratuit Groq (préfixe complet obligatoire).
  - Migration rétrocompatible au chargement : `qwen-3.8-27b` → `qwen/qwen3.8-27b`, `gpt-oss-120b` → `openai/gpt-oss-120b`, `gpt-oss-20b` → `openai/gpt-oss-20b`, et le modèle obsolète `llama-3.3-70b-versatile` → `qwen/qwen3.8-27b`.

### BYOK
- `BYOK_ENDPOINT` : string, `""`
- `BYOK_KEY` : string, `""` (chiffré DPAPI au repos)
- `BYOK_MODEL` : string, `""`
- `BYOK_INPUT_MODE` : `"text"` | `"audio"` (défaut `"text"`)
- `BYOK_AUDIO_PROVIDER` : `"gemini"` | `"groq"` (étage 1 quand
  `BYOK_INPUT_MODE == "text"`, défaut `"gemini"`)

### Styles
- `LLM_STYLE` : `"formal"` | `"standard"` | `"casual"` (défaut `"standard"`)

### Modération
- `MODERATION_ENABLED` : bool, `false`
- `MODERATION_MODE` : `"mask"` | `"replace"` | `"block"` (défaut `"mask"`)

### Dictionnaires
- `DICTIONARY_PERSONAL_PATH` : `"dictionary_personal.json"`
- `FILTERS_PATH` : `"filters.json"`

### Mode commande
- `MAGIC_PHRASE` : `"evo changement de mode"`
- `MAGIC_PHRASE_ENABLED` : bool, `true`
- `COMMAND_MODE_TIMEOUT_SEC` : int, `0..120` (défaut `0`)
  - `0` signifie que le mode commande ne se désactive pas automatiquement par expiration. Une valeur positive active une expiration en secondes.

### Ponctuation
- `PUNCTUATION_CLEANUP` : `"prompt_only"` | `"prompt_and_strip"` | `"off"`
  (défaut `"prompt_and_strip"`)

### Sécurité
- `KEY_STORAGE` : `"dpapi"` | `"plain"` (défaut `"dpapi"`)

### Halo & Sons (Lot 5)
- `COMMAND_RAINBOW_CYCLE_SEC` : float, `[2.0, 8.0]` (défaut `3.5`)
- `SOUNDS_ENABLED` : bool, `true`
- `SOUNDS_VOLUME` : int, `0..100` (défaut `70`)
- `SOUND_PATH_DICTATION_START`, `SOUND_PATH_DICTATION_STOP`, `SOUND_PATH_COMMAND_ENTER`, `SOUND_PATH_COMMAND_EXIT` : string (`""` = `.wav` par défaut dans `assets/sounds/`)