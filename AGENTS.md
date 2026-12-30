# AGENTS.md — Directives & Cadrage de l'Agent AI Studio

Ce document constitue la **feuille de route absolue et non négociable** pour tout agent d'IA intervenant sur le dépôt **STTEvo+** (fork expérimental de Speech to Translate Evolution).

---

## 0 — ORDRE DE LECTURE OBLIGATOIRE

Avant toute intervention, lire dans cet ordre :

1. `AGENTS.md` (ce document) — règles et interdictions
2. `.opencode` — plans et skills pour agent
3. `docs/config-schema.md` — schéma des clés `config.json`
4. `docs/description-fork-sttevo+.md` — description fonctionnelle du fork (3.0 à 3.9)
5. `docs/architecture-tandem.md` — contexte écosystème (Phase 2-3, hors scope Phase 1)

`README.md` à la racine est maintenu à jour (présentation, fonctionnalités, installation, lancement, validation) : il peut être lu et cité, mais il ne remplace jamais `AGENTS.md`, `docs/config-schema.md` ni `docs/description-fork-sttevo+.md` pour les spécifications techniques et les interdictions.

---

## 0.bis — INTERDICTIONS FORMELLES

### 0.bis.1 — Application 100 % locale Python / PyQt6

Le projet est un **utilitaire de bureau Windows 11 natif** (exécutable `.exe` via PyInstaller).
L'interface graphique repose **exclusivement sur PyQt6** et sur le code Python à la racine du dépôt (`main.py`, `config.py`, `core/`, `ui/`).

**INTERDICTIONS** :
- ❌ Ne jamais créer, modifier, maintenir ou proposer une **interface web** ou un **frontend JS/TS**.
- ❌ Ne jamais introduire `src/`, `App.tsx`, `index.html`, `vite.config.ts`, `package.json`, `tsconfig.json`, ou tout autre artefact de stack web à la racine du repo.
- ❌ Ne jamais suggérer de migration vers **Electron, Tauri, WinUI, WPF, Avalonia, PySide6** ou tout autre framework GUI.
- ❌ N'ajouter aucune dépendance Python externe lorsque la bibliothèque standard ou les paquets existants suffisent.

Toute intervention de code se fait **exclusivement dans les fichiers Python réels du dépôt** (`main.py`, `config.py`, `core/`, `ui/`, et `tools/`, `tests/`, `docs/` lorsque la demande le précise). Le dossier `src/` (artefacts web historiques) est interdit.

### 0.bis.2 — Moteurs IA autorisés et interdits

**Moteurs AUTORISÉS** (uniquement ceux-ci) :
- **`gemini`** (défaut) — `gemini-flash-lite-latest` via `google-genai`. 1 appel multimodal (WAV → texte). Seul modèle Gemini autorisé.
- **`groq`** — Whisper (`whisper-large-v3-turbo`) + LLM (`qwen-3.8-27b`). 2 appels batch.
- **`byok`** — 2 étages HTTP via `requests` (pas le SDK `openai`) : étage 1 audio→texte (Gemini ou Groq), étage 2 texte→texte vers `BYOK_ENDPOINT` (URL complète, ex. `https://api.deepseek.com/v1/chat/completions`).

**Moteurs INTERDITS** :
- ❌ **Azure Speech** — supprimé définitivement (non-LLM, incompatible styles/modération/ponctuation).
- ❌ **Streaming temps réel** — supprimé (100 % batch : parle → relâche → 300-1500 ms → texte).
- ❌ **Gemma 4** en STT — retiré du sélecteur (26B/31B ne reçoivent pas d'audio natif). La branche `startswith("gemma-")` dans `api.py` est du code mort à supprimer.
- ❌ **Ollama, llama.cpp, LM Studio** — explicitement interdits, ce n'est pas un oubli.
- ❌ **SDK `openai`** pour BYOK — utiliser `requests` HTTP direct (compatibilité max, zéro dépendance, débogabilité).

### 0.bis.3 — Pas d'entrée texte

L'application est **100 % voix** (comme Win+H). Aucune zone de saisie de texte dans l'UI principale. La dictée et les commandes se font à la voix.

---

## 1 — OBJECTIF & ENVIRONNEMENT

**STTEvo+** est un utilitaire de bureau Windows 11 natif pour :
- Dictée vocale instantanée et traduction batch via Gemini Flash Lite, Groq ou BYOK.
- Injection automatique du texte traduit dans le champ actif (jeux, Discord, navigateurs, éditeurs) via presse-papiers (`pyperclip`) ou frappe simulée (`pynput`).
- HUD translucide Desktop Acrylic (DWM Windows 11) ancré `top`/`left`/`right` ou flottant, réversible en languette rétractable, pilotable via System Tray.

**Dépendances métier** : `NumPy`, `sounddevice`, `pycaw`, `comtypes`, `pynput`, `pyperclip`, `google-genai`, `groq`, `requests`.

---

## 2 — MOTEURS IA (rappel synthétique)

Détail complet dans `docs/config-schema.md`.

| Clé | Valeurs | Défaut |
|---|---|---|
| `SPEECH_ENGINE` | `"gemini"` \| `"groq"` \| `"byok"` | `"gemini"` |
| `GROQ_STT_MODEL` | — | `"whisper-large-v3-turbo"` |
| `GROQ_LLM_MODEL` | — | `"qwen-3.8-27b"` |
| `BYOK_ENDPOINT` | URL complète `chat/completions` | `""` |
| `BYOK_INPUT_MODE` | `"text"` \| `"audio"` | `"text"` |
| `BYOK_AUDIO_PROVIDER` | `"gemini"` \| `"groq"` | `"gemini"` |
| `KEY_STORAGE` | `"dpapi"` \| `"plain"` | `"dpapi"` |
| `DOCK_EDGE` | `"top"` \| `"left"` \| `"right"` | `"top"` |

**Stockage des clés API** : chiffrement DPAPI Windows inline (`dpapi:` + base64) dans `config.json`. **Pas de fichier `secrets.dat` séparé.** Repli `"plain"` hors Windows ou pour debug. Rechiffrement silencieux des clés en clair au premier `load_config()` quand `KEY_STORAGE == "dpapi"`.

**Dictionnaires** (`dictionary_personal.json`, `filters.json`) : **pas de DPAPI** (mots uniquement, pas de secrets). Éditables via l'onglet « Dictionnaire & Modération » (index 4).

---

## 3 — ARBORESCENCE OFFICIELLE

Le dépôt est à plat à la racine (il n'existe pas de dossier `speech_to_translate/` ; seul le fichier de log `speech_to_translate.log` porte encore ce nom). Toutes les interventions de code se situent **exclusivement** dans les fichiers Python réels du dépôt :

```text
STTEvo-plus/                         # Racine du dépôt (à plat)
├── main.py                          # Point d'entrée, mutex instance unique, garde-fou headless
├── config.py                        # Config thread-safe, i18n FR/EN, hud_bridge, DPAPI
├── config.json                      # Paramètres persistants (clés chiffrées dpapi:)
├── requirements.txt                 # Dépendances Python officielles
├── dictionary_personal.json         # Dictionnaire personnel (corrections STT)
├── filters.json                     # Modération locale (mots + regex par catégorie)
├── run_speech_to_translate.bat      # Lanceur Windows (venv + pythonw)
├── README.md                        # Présentation, installation, lancement, validation
├── AGENTS.md                        # Règles et cadrage des agents
├── assets/
│   ├── icons/
│   │   ├── arrow_down.svg           # Flèche listes déroulantes / bouton bas SpinBox
│   │   └── arrow_up.svg             # Flèche bouton haut SpinBox
│   └── sounds/
│       ├── command_enter.wav        # Sons par défaut des événements
│       ├── command_exit.wav
│       ├── dictation_start.wav
│       └── dictation_stop.wav
├── cache/
│   └── flags/                       # Cache local des drapeaux (généré à l'exécution)
├── core/
│   ├── __init__.py
│   ├── api.py                       # Pipeline de traduction thread-safe (TranslationPipeline)
│   ├── audio.py                     # Capture micro + Audio Ducking pycaw (Context Manager)
│   ├── byok_speech.py               # Client BYOK 2 étages HTTP + test_byok_connection()
│   ├── command_mode.py              # Mode commande Tier 1 (phrase magique, buffer local, épellation)
│   ├── flags.py                     # Cache & téléchargement asynchrone des drapeaux
│   ├── groq_speech.py               # Client Groq batch (Whisper + LLM)
│   ├── injector.py                  # Détection focus éditable + injection texte
│   ├── inputs.py                    # Raccourcis globaux pynput + manette Xbox XInput
│   ├── security.py                  # Chiffrement DPAPI (ctypes crypt32.dll)
│   ├── sounds.py                    # Retours sonores des événements
│   └── text_processing.py           # Pipeline déterministe (styles, ponctuation, dict, filtres)
├── ui/
│   ├── __init__.py
│   ├── acrylic.py                   # Helpers DWM centralisés (configure, paint_backdrop, topmost)
│   ├── activity_state.py            # Source unique d'état visuel + accentuation DWM
│   ├── circular_wave_widget.py      # Onde vocale polaire (spectre FFT réel)
│   ├── dock_geometry.py             # Calculs de positionnement HUD (top/left/right + floating)
│   ├── help.py                      # Panneau d'aide bilingue FR/EN
│   ├── hud.py                       # Fenêtres HUD (HudDrawerWindow + HudTabWindow) + Tray
│   ├── language_dialog.py           # Sélecteur de langue + styles LLM
│   └── settings.py                  # Atelier de Configuration (7 onglets)
├── tools/
│   ├── diag_dwm.py                  # Outil diagnostic DWM autonome (lecture seule)
│   └── test_acrylic_stability.py    # Outil de test d'exécution réel sur Windows 11
├── tests/
│   └── test_core_logic.py           # Tests unitaires
└── docs/
    ├── config-schema.md             # Schéma des clés config.json
    ├── description-fork-sttevo+.md  # Description fonctionnelle du fork
    └── architecture-tandem.md       # Contexte écosystème (Phase 2-3)
```

> Note : le dossier `src/` présent à la racine contient des artefacts web historiques (`App.tsx`, `index.css`, `main.tsx`) interdits par §0.bis.1 ; il ne doit jamais être utilisé ni étendu.
---
    
## 4 — SPÉCIFICATIONS TECHNIQUES
### 4.A — Sécurité des threads & signaux Qt
Thread UI sacré : aucune I/O bloquante (audio, requêtes API, injection) sur le thread principal PyQt6.

Pont hud_bridge & ActivityState : toute communication workers → UI passe par hud_bridge (pyqtSignal). ActivityState est la source unique de vérité pour l'état (repos, ecoute, transcription, erreur, commande), la sourdine, le niveau audio lissé et le spectre FFT.

### 4.B — DWM Acrylic (HUD uniquement)
Périmètre acrylique : seuls HudTabWindow et HudDrawerWindow utilisent le matériau Desktop Acrylic. SettingsWindow, LanguageDialog et tous les sous-dialogs restent opaques (#1f1f1f + _apply_dark_titlebar uniquement).

#### 4.B.1 — API & constantes DWM
Utiliser DwmSetWindowAttribute() avec vérification systématique du HRESULT.

DWMWA_SYSTEMBACKDROP_TYPE = 38 (Windows 11 build ≥ 22621, vérifier sys.getwindowsversion().build) :

0 AUTO | 1 NONE | 2 MICA (DWMSBT_MAINWINDOW) | 3 DESKTOP ACRYLIC (DWMSBT_TRANSIENTWINDOW) | 4 MICA ALT (DWMSBT_TABBEDWINDOW).

DWMWA_WINDOW_CORNER_PREFERENCE = 33 (DWMWCP_ROUND = 2, DWMWCP_DONOTROUND = 1).

DWMWA_USE_IMMERSIVE_DARK_MODE = 20.

#### 4.B.2 — Cycle de vie du HWND
Récupérer QWidget.winId() uniquement après création effective de la fenêtre de premier niveau.

Éviter de réinitialiser les attributs à chaque rafraîchissement (cache la dernière configuration appliquée).

Appliquer configure_dwm_acrylic_window() au showEvent et à chaque changement de géométrie significatif (mais pas à chaque paintEvent).

#### 4.B.3 — Ne pas masquer le matériau DWM
Inspecter les stylesheets Qt (QSS), palettes et autoFillBackground : aucun fond opaque ne doit recouvrir l'acrylique système.

Les couleurs RGBA sont autorisées pour les widgets enfants, mais les zones nécessitant une lisibilité stricte (champs de saisie, tableaux) restent opaques.

Qt.WA_TranslucentBackground uniquement en combinaison avec FramelessWindowHint, et uniquement sur Windows 10 (build < 22621) — voir §4.B.4. Sur Windows 11, `WA_TranslucentBackground = False` (setAttribute(..., False)) est obligatoire sur les fenêtres HUD.

Formule de teinte dans paint_acrylic_backdrop() : courbe non linéaire `compute_acrylic_tint_alpha(op) = int(round(10 + 116 * norm ** 1.48))` avec `norm = clamp((op - 0.08) / 0.88, 0.0, 1.0)` (à ACRYLIC_OPACITY=0.72 → ~82/255 ≈ 32 % ; à 0.10 → 10/255). Contrainte stricte : tint_alpha ∈ [70, 110] à 0.72, jamais > 130 sur [0.10, 0.95]. Un tint_alpha trop élevé masque le flou DWM (bug historique).

#### 4.B.4 — Séparation Windows 10 / Windows 11 (CRITIQUE)
La stratégie acrylique dépend de sys.getwindowsversion().build (helper uses_native_win11_backdrop() dans ui/acrylic.py) :

**Windows 11 (build ≥ 22621) — pipeline officiel natif, fenêtre NON layered :**
- WA_TranslucentBackground est ACTIVÉ (setAttribute(..., True)) sur HudDrawerWindow et HudTabWindow, dans `__init__` avant toute création de HWND : `self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)`. En effet WA_TranslucentBackground force le canal alpha du backing store Qt, nécessaire au flou SWCA (SetWindowCompositionAttribute) qui fonctionne avec WS_EX_LAYERED. DWMSBT_TRANSIENTWINDOW (background acrylic) est neutralisé par configure_dwm_acrylic_window.
- Séquence appliquée par configure_dwm_acrylic_window() : DwmExtendFrameIntoClientArea(hwnd, marges -1) + DwmSetWindowAttribute(DWMWA_SYSTEMBACKDROP_TYPE=38, DWMSBT_NONE=1) + DwmSetWindowAttribute(DWMWA_WINDOW_CORNER_PREFERENCE=33, 2) + SetWindowCompositionAttribute(ACCENT_ENABLE_ACRYLICBLURBEHIND, gradient alpha bas). Sur Windows 10, WS_EX_LAYERED est actif ; sur Windows 11, WS_EX_LAYERED est aussi actif (forçant le canal alpha).
- paintEvent / paint_acrylic_backdrop() ne peint qu'un voile RGBA léger en CompositionMode_Source, d'alpha proportionnel au curseur 10 %..100 % (tint_alpha = compute_acrylic_tint_alpha(), bornes §4.B.3), plus l'image de fond optionnelle et la bordure. En mode flottant (HudDrawerWindow, `rounded_corners=True`), le voile est clippé via QPainterPath.addRoundedRect (import local) et la bordure est tracée par drawRoundedRect ; le chemin par défaut `rounded_corners=False` reste strictement fillRect/drawRect.

**Windows 10 (build < 22621) — pipeline historique layered, inchangé :**
- WA_TranslucentBackground reste activé (fenêtre layered WS_EX_LAYERED).
- Sur fenêtre layered, DWMWA_SYSTEMBACKDROP_TYPE est ignoré par DWM (no-op silencieux, retourne S_OK — piège classique) : seul SetWindowCompositionAttribute(ACCENT_ENABLE_ACRYLICBLURBEHIND) avec AccentState=4 produit le rendu acrylique.
- Le GradientColor ABGR de SetWindowCompositionAttribute est synchronisé sur ACRYLIC_OPACITY via compute_dwm_gradient_alpha() (alpha strictement non nul à 10 %, 2/255, borné ≤ 0x30 à 95 %).
- Ne jamais return True après DwmSetWindowAttribute(DWMWA_SYSTEMBACKDROP_TYPE) sur ce chemin : le fallback SetWindowCompositionAttribute doit toujours s'exécuter, quel que soit le HRESULT.

Diagnostic obligatoire avant tout debug acrylique : python tools/diag_dwm.py → produit tools/diag_dwm_report.txt avec HRESULT des Set, WS_EX_LAYERED, attributs effectifs via DwmGetWindowAttribute. Vérifier en priorité :

- Windows 11 attendu : WS_EX_LAYERED = True, DWMWA_SYSTEMBACKDROP_TYPE effectif = 1, DwmSetWindowAttribute(38, 1) = 0x00000000 (S_OK) ; le flou SWCA fonctionne avec le canal alpha Qt.
- Validation automatisée : .venv\\Scripts\\python.exe tools\\test_acrylic_stability.py --duration 10 (adapte ses vérifications au build : Win11 = layered + SWCA + backdrop 1 ; Win10 = layered + SWCA gradient).
- Windows 10 attendu : WS_EX_LAYERED = True, SetWindowCompositionAttribute : True, GradientColor non nul synchronisé sur ACRYLIC_OPACITY.
- Validation automatisée : .venv\\Scripts\\python.exe tools\\test_acrylic_stability.py --duration 10 (adapte ses vérifications au build : Win11 = layered + SWCA + backdrop 1 ; Win10 = layered + SWCA gradient).

#### 4.B.5 — Fallback opaque
Si l'appel DWM échoue ou si build < 22621, basculer proprement sur un rendu sombre opaque #1f1f1f à coins arrondis. Ne jamais laisser la fenêtre sans fond ni backdrop (rendu fantôme).

#### 4.B.6 — Zéro crash DWM
❌ Interdiction absolue d'appliquer QGraphicsDropShadowEffect sur une fenêtre principale utilisant DWM/transparence → provoque UpdateLayeredWindowIndirect failed.

Les effets de lumière et bordures sont dessinés exclusivement dans les paintEvent internes des widgets enfants.

### 4.C — Ancrage HUD
Bords autorisés : top | left | right + mode floating (via HUD_MODE = "floating"). bottom supprimé définitivement (chevauchement barre des tâches insoluble).

DOCK_EDGE = "bottom" migre silencieusement vers "top" au load_config().

screen.geometry() vs availableGeometry() :

top : availableGeometry() (ne pas mordre sur le haut de la barre des tâches si elle est en haut).

left / right : screen.geometry() (permet le chevauchement taskbar latérale / auto-hide), avec gestion des coins bas-gauche / bas-droit via place_topmost_over_taskbar().

floating : aucune contrainte taskbar.

Conserver Qt.WindowType.WindowStaysOnTopHint, WA_ShowWithoutActivating et SetWindowPos(HWND_TOPMOST, ..., SWP_NOACTIVATE) pour ne pas voler le focus.

### 4.D — Audio ducking & capture micro
AudioDucker (core/audio.py) : Context Manager (__enter__ / __exit__) avec pycaw / comtypes, restauration garantie du volume système dans un finally.

Normalisation du signal et émission à 25-50 ms d'intervalle vers ActivityState.

Le spectre FFT (SPECTRUM_BAND_COUNT bandes) alimente ActivityState.spectrum et CircularWaveWidget — interdiction de simuler une animation de rotation en lieu et place du spectre réel.

### 4.E — Garde-fou sandbox & PyInstaller
Si sys.platform != "win32" et absence de serveur X (DISPLAY), main.py exécute une validation statique (py_compile) et quitte proprement (sys.exit(0)) sans lancer QApplication.exec().

Tous les chemins calculés via BASE_DIR et BUNDLE_DIR (sys._MEIPASS en mode frozen).

## 5 — MÉTHODE DE DIAGNOSTIC & LIVRAISON
Avant toute modification :

Analyser le code source existant (cycle de vie fenêtre, stylesheets, HWND, flags actifs, layered ou non).

Privilégier des modifications minimales, modulaires, réversibles.

Ne jamais modifier la logique métier (audio, API, raccourcis) lors d'une intervention purement graphique.

Ne pas déborder du périmètre demandé : si la tâche est « corriger l'acrylique », ne pas refactorer settings.py ou command_mode.py au passage.

Pour chaque livraison :

- Exécuter un test d'exécution réel sur Windows 11 avec `-X faulthandler` en vérifiant que le code de sortie Windows est bien `0x00000000`.
- Pour toute modification touchant à l'interface ou aux réglages, exécuter `.\.venv\Scripts\python.exe tools\test_acrylic_stability.py --duration 15` afin de garantir l'absence de régression.

Présenter brièvement l'approche et les fichiers modifiés.

Confirmer explicitement que `python -m py_compile main.py config.py core/*.py ui/*.py` (ou l'équivalent PowerShell avec chemins de fichiers explicites) passe sans erreur.

Fournir une procédure de test et un retour arrière si le rendu DWM est touché.

Ne jamais cocher une checklist visuelle DWM depuis un environnement Linux — déléguer explicitement à l'utilisateur ("checklist 6 en attente de validation manuelle").

## 6 — CHECKLIST VALIDATION VISUELLE ACRYLIQUE (Windows 11, manuelle)
Ces 4 critères dépendent du compositeur DWM et ne peuvent pas être validés par test unitaire. À cocher manuellement avant de clore 3.9 :

□ Slider opacité : ACRYLIC_OPACITY=0.10 nettement plus translucide que 0.90.
□ Image de fond : BG_IMAGE_ENABLED=true + BG_IMAGE_OPACITY=0.35 → image visible en transparence par-dessus l'acrylique.
□ Accent : ACCENT_COLOR_MODE="windows" → accent Windows sur bordures/états ; "custom" → couleur choisie prime.
□ Fenêtres & états : Tiroir ancré (top/left/right), Languette ancrée, Tiroir flottant, et distinction nette entre ecoute, transcription, erreur, commande.
Pré-test recommandé : tint_alpha=0 temporaire dans paint_acrylic_backdrop() → si flou visible, DWM fonctionne (calibrer alpha) ; si transparent net, vérifier return True prématuré ; si opaque, vérifier paintEvent / stylesheet.

PYQT6 POUR L'INTERFACE. CTYPES POUR L'INTEROPÉRABILITÉ. DWM POUR LE VÉRITABLE ACRYLIC.

