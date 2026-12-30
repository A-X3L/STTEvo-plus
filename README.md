# STTEvo+ — Speech to Translate Evolution+

**STTEvo+ est un utilitaire vocal de bureau natif Windows 11 qui capture la voix, la transcrit et la traduit en mode batch, puis injecte le texte final dans le champ actif de l'application cible.**

Fork expérimental de *Speech to Translate Evolution*, STTEvo+ conserve le socle de dictée et d'injection Windows et ajoute le mode commande par phrase magique, l'édition vocale, les styles de traduction, le dictionnaire personnel, la modération locale et l'architecture BYOK. L'application est 100 % locale côté interface : **Python + PyQt6**, sans frontend web, sans Electron ni framework JavaScript.

[Repository](https://github.com/A-X3L/STTEvo-plus) · [Description fonctionnelle](docs/description-fork-sttevo+.md) · [Schéma de configuration](docs/config-schema.md) · [Architecture tandem](docs/architecture-tandem.md) · [Règles agents](AGENTS.md)

## Sommaire

- [Fonctionnalités clés](#fonctionnalités-clés)
- [Pipeline vocal et moteurs IA](#pipeline-vocal-et-moteurs-ia)
- [Prérequis](#prérequis)
- [Installation et lancement](#installation-et-lancement)
- [Configuration initiale](#configuration-initiale)
- [Utilisation](#utilisation)
- [Phrase Magique et mode commande](#phrase-magique-et-mode-commande)
- [HUD translucide Windows — pipeline DWM/SWCA](#hud-translucide-windows--pipeline-dwmsca)
- [Raccourcis clavier et manette Xbox](#raccourcis-clavier-et-manette-xbox)
- [Validation et tests](#validation-et-tests)
- [Sécurité et données](#sécurité-et-données)
- [Arborescence](#arborescence)
- [Périmètre et limites](#périmètre-et-limites)

## Fonctionnalités clés

- **Dictée et traduction batch** : capture micro, transcription, traduction et traitement final injectés dans le champ actif.
- **HUD translucide Acrylic** : pipeline DWM/SWCA (`SetWindowCompositionAttribute`), fenêtre frameless et layered avec canal alpha Qt, voile RGBA et image de fond optionnelle, coins arrondis en mode flottant, ancrage `top` / `left` / `right`, languette rétractable et pilotage par System Tray.
- **Double onde audio dynamique** : `CircularWaveWidget` affiche une onde polaire fixe (sans rotation) modulée par le spectre FFT réel à 24 bandes, complétée d'une seconde onde en opposition de phase colorée par décalage de teinte (+120°).
- **Moteurs IA** : **Gemini** (`gemini-flash-lite-latest`, défaut), **Groq** (Whisper + LLM) et **BYOK** (deux étages HTTP vers un endpoint compatible OpenAI).
- **Phrase Magique et mode commande Tier 1** : bascule vocale « Evo changement de mode », buffer local, correction du dernier mot, épellation, annulation, envoi, volume.
- **Raccourcis clavier globaux et manette Xbox XInput** : modes *Hold* (push-to-talk) ou *Toggle*.
- **Audio Ducking** : atténuation temporaire du volume système pendant l'écoute, avec restauration garantie dans un bloc `finally`.
- **Traitement linguistique** : trois registres (Formel/Courrier, Standard, Familier/Gaming), prompt personnalisé, nettoyage de ponctuation, dictionnaire personnel, modération locale (masquer / remplacer / bloquer).
- **Injection Windows** : presse-papiers/collage ou frappe simulée, détection du focus éditable (UI Automation avec repli Win32), validation optionnelle par `Entrée`.

## Pipeline vocal et moteurs IA

Le pipeline est **100 % batch** : vous parlez, terminez votre segment, puis l'application envoie l'audio au moteur choisi et injecte le texte final. Le délai dépend de la connexion, du fournisseur et de la durée du segment. Le streaming continu et Azure Speech ont été supprimés.

| Moteur | Pipeline | Particularités |
|---|---|---|
| **Gemini** (défaut) | Un appel multimodal audio → texte via `google-genai` | Modèle : `gemini-flash-lite-latest` |
| **Groq** | Whisper (`whisper-large-v3-turbo`) puis LLM (`qwen/qwen3.8-27b`) | Deux appels batch ; modèles configurables |
| **BYOK** | Audio → texte via Gemini ou Groq, puis appel HTTP vers l'endpoint choisi | Endpoint, clé et modèle libres ; API OpenAI Chat Completions, sans SDK `openai` |

**Exclusions explicites** : Azure Speech, streaming vocal temps réel, Gemma en STT, Ollama / llama.cpp / LM Studio, SDK `openai` pour BYOK.

## Prérequis

- **Windows 11** (le pipeline SWCA gère aussi le repli Windows 10 build < 22621).
- **Python 3.12** installé et accessible dans le `PATH`.
- **PyQt6** et les autres dépendances listées dans [`requirements.txt`](requirements.txt), installées dans l'environnement virtuel `.venv`.
- Un microphone fonctionnel.
- Une connexion Internet et une clé API pour le moteur cloud choisi (Gemini, Groq ou BYOK).

## Installation et lancement

### Installation automatique (recommandée)

Depuis PowerShell, à la racine du dépôt :

```powershell
git clone https://github.com/A-X3L/STTEvo-plus.git
cd STTEvo-plus
.\run_speech_to_translate.bat
```

Au premier lancement, le lanceur crée l'environnement virtuel `.venv`, met à jour `pip`, installe les dépendances de `requirements.txt` puis démarre l'application en mode sans console (`pythonw`).

### Lancement avec console (débogage)

```powershell
.\run_speech_to_translate.bat --console
```

### Vérification sans ouvrir l'interface

```powershell
.\run_speech_to_translate.bat --console --check
```

Le mode `--check` charge la configuration et exécute la validation statique sans lancer l'interface ni les écouteurs matériels.

### Installation manuelle

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

## Configuration initiale

Tous les réglages se font depuis l'**Atelier de Configuration** (icône System Tray ou double-clic sur l'icône) :

1. Choisir le moteur IA et renseigner la clé API (et les paramètres BYOK éventuels).
2. Choisir la langue cible et les langues personnalisées.
3. Sélectionner le microphone, le gain et le volume micro Windows.
4. Configurer le raccourci clavier, le bouton manette, le mode d'écoute (`hold` / `toggle`), l'injection et l'option `Entrée` automatique.
5. Régler le HUD : ancrage, mode flottant, opacité Acrylic, accent Windows ou personnalisé, image de fond et sons.
6. Configurer le mode commande et la Phrase Magique.
7. Ajuster le dictionnaire personnel et la modération.

Les réglages sont persistés dans `config.json`. Sous Windows, les clés API sont chiffrées par **DPAPI** (`dpapi:` + base64) par défaut. Le stockage en clair (`KEY_STORAGE = "plain"`) existe uniquement comme repli de débogage. Le détail des clés et des migrations figure dans [`docs/config-schema.md`](docs/config-schema.md).

## Utilisation

1. Placer le focus dans le champ texte de l'application cible.
2. Déclencher l'écoute avec le raccourci configuré (par défaut `F8`) ou le bouton manette configuré (par défaut `R_THUMB`).
3. Parler dans le microphone.
4. Terminer le segment selon le mode d'écoute.
5. Attendre la transcription et le traitement batch.
6. STTEvo+ injecte automatiquement le texte final dans le champ actif.

La qualité dépend du signal audio, du moteur choisi, du contexte et de la capacité de l'application cible à accepter une injection Windows standard.

## Phrase Magique et mode commande

La phrase magique par défaut est **« Evo changement de mode »** (normalisation minuscule et sans accents). Elle bascule entre dictée et mode commande lorsque l'option est activée.

En mode commande, les phrases s'accumulent dans un tampon local sans injection immédiate. Les commandes Tier 1 opèrent sur ce tampon : correction du dernier mot, épellation et apprentissage du dictionnaire, annulation, envoi, réglage du volume et retour à la dictée (phrase de sortie, touche `Échap`, clic droit sur le HUD). Les commandes visuelles par lecture d'écran relèvent du Compagnon OCR, hors périmètre de STTEvo+.

Voir [`docs/description-fork-sttevo+.md`](docs/description-fork-sttevo+.md) et `core/command_mode.py` pour le détail.

## HUD translucide Windows — pipeline DWM/SWCA

STTEvo+ utilise PyQt6 et les API Windows via `ctypes` (`ui/acrylic.py`) pour produire un HUD translucide avec flou d'arrière-plan. Le pipeline actuellement implémenté repose sur **DWM + `SetWindowCompositionAttribute` (SWCA)** ; il ne s'agit pas du backdrop natif `DWMSBT_TRANSIENTWINDOW`.

- **Fenêtres HUD :** `HudDrawerWindow` et `HudTabWindow` sont frameless et layered (`WS_EX_LAYERED`). Qt active `WA_TranslucentBackground=True` et `WA_NoSystemBackground=True` pour préserver le canal alpha nécessaire au rendu.
- **Flou :** `SetWindowCompositionAttribute(ACCENT_ENABLE_ACRYLICBLURBEHIND)` avec `AccentFlags=0` applique le flou DWM. `DWMWA_SYSTEMBACKDROP_TYPE` est réglé sur `DWMSBT_NONE`. `DWMSBT_TRANSIENTWINDOW` n'est utilisé qu'en repli si SWCA échoue.
- **Voile Acrylic :** le curseur `ACRYLIC_OPACITY` (10–95 %) pilote un voile RGBA peint par Qt via `compute_acrylic_tint_alpha()` (progression linéaire : 12/255 à 10 %, 242/255 à 95 %). Ce curseur n'est pas une mesure directe de l'opacité finale du HUD, mais `AccentFlags=0` évite la couche sombre fixe qui écrasait la progression à faible opacité.
- **Image de fond :** optionnelle, peinte en couche distincte. Son curseur est limité à 5–85 % et utilise `compute_bg_image_opacity()`.
- **Coins :** coins arrondis en mode flottant ; géométrie carrée en mode ancré, selon le code de peinture du HUD.
- **Fenêtres de configuration :** Atelier, Aide et sélecteur de langue restent opaques.
- **Compatibilité :** le rendu dépend du compositeur Windows, des effets de transparence système et de la composition Qt/DWM. Les diagnostics automatisés contrôlent les appels et la stabilité, pas l'opacité finale ni la qualité visuelle du flou. Dans Windows, « Paramètres > Personnalisation > Couleurs > Effets de transparence » doit être activé.

## Raccourcis clavier et manette Xbox

- **Raccourci clavier global** configurable via `pynput` (défaut `F8`), en mode *Hold* (maintenir pour parler) ou *Toggle* (basculer).
- **Manette Xbox** via XInput (`ctypes`) : bouton configurable (défaut `R_THUMB`), combinaisons multi-boutons possibles.
- **Sourdine** : bouton micro du HUD ou entrée du menu System Tray.

## Validation et tests

Depuis la racine du dépôt, avec le venv du projet :

### Compilation statique

```powershell
Get-ChildItem main.py, config.py, core\*.py, ui\*.py, tools\*.py, tests\*.py |
  ForEach-Object { .\.venv\Scripts\python.exe -m py_compile $_.FullName }
```

### Tests unitaires

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

### Diagnostic DWM (lecture seule)

```powershell
.\.venv\Scripts\python.exe tools\diag_dwm.py
```

Le rapport est écrit dans `tools\diag_dwm_report.txt` : HRESULT des appels, attributs effectifs et styles étendus. Sur Windows 11, attendre `WS_EX_LAYERED : True`, `DWMWA_SYSTEMBACKDROP_TYPE = 1` (`NONE`), `DwmSetWindowAttribute(38)` en `S_OK` et `SetWindowCompositionAttribute` exécuté et accepté. Ce diagnostic contrôle les appels et attributs, pas l'opacité visuelle finale.

### Test de stabilité Acrylic (exécution réelle)

```powershell
.\.venv\Scripts\python.exe tools\test_acrylic_stability.py --duration 15
```

Le test ouvre le HUD ancré et flottant, la languette, l'Atelier de Configuration, exerce l'Audio Ducking et des workers COM. Sur Windows 11, il vérifie que `WS_EX_LAYERED` est actif sur les deux fenêtres HUD, que le backdrop vaut `1` (`NONE`), ainsi que les coins et le mode sombre ; sur Windows 10, le chemin layered + gradient SWCA. Résultat attendu : code de sortie `0` (`0x00000000`), aucune erreur. Ce test vérifie la stabilité et les caractéristiques techniques de fenêtre, pas l'alpha final ni le rendu visuel du flou.

### Contrôle visuel manuel (Windows 11)

À effectuer sur un bureau où les effets de transparence sont activés :

- [ ] Curseur d'opacité : `ACRYLIC_OPACITY = 0.10` nettement plus translucide que `0.90`.
- [ ] Image de fond activée (`BG_IMAGE_OPACITY = 0.35`) visible en transparence par-dessus l'Acrylic.
- [ ] Accent : mode `windows` (accent système) et mode `custom` (couleur choisie prioritaire).
- [ ] Fenêtres et états : tiroir ancré (`top` / `left` / `right`), languette, tiroir flottant à coins arrondis sans bordure carrée, distinction nette entre repos, écoute, transcription, erreur et commande.

## Sécurité et données

- Les segments audio sont envoyés au fournisseur IA cloud sélectionné : **STTEvo+ n'est pas une solution STT entièrement locale**.
- Les conditions de traitement et de conservation dépendent du fournisseur ; vérifier sa politique avant d'envoyer des données sensibles.
- Les clés API sont protégées par DPAPI par défaut et masquées dans les journaux.
- Le dictionnaire personnel et les règles de modération sont des fichiers JSON locaux, sans secret.
- Ne pas partager `config.json` sans vérification préalable : il contient des paramètres personnels et des clés chiffrées.

## Arborescence

```text
STTEvo-plus/
├── main.py                         # Point d'entrée, mutex instance unique, garde-fou headless
├── config.py                       # Configuration thread-safe, i18n FR/EN, hud_bridge, DPAPI
├── config.json                     # Paramètres persistants (clés chiffrées dpapi:)
├── requirements.txt                # Dépendances Python
├── run_speech_to_translate.bat     # Lanceur Windows (venv + python/pythonw)
├── README.md                       # Ce document
├── AGENTS.md                       # Règles d'architecture et de développement
├── dictionary_personal.json        # Dictionnaire personnel
├── filters.json                    # Modération locale
├── assets/
│   ├── icons/                      # Icônes SVG
│   └── sounds/                     # Sons d'événements
├── core/
│   ├── api.py                      # Pipeline de traduction thread-safe
│   ├── audio.py                    # Capture micro + Audio Ducking (pycaw)
│   ├── byok_speech.py              # Client BYOK 2 étages HTTP
│   ├── command_mode.py             # Phrase Magique et commande Tier 1
│   ├── flags.py                    # Cache et téléchargement des drapeaux
│   ├── groq_speech.py              # Client Groq batch (Whisper + LLM)
│   ├── injector.py                 # Focus Windows et injection texte
│   ├── inputs.py                   # Raccourcis pynput + manette Xbox XInput
│   ├── security.py                 # Chiffrement DPAPI
│   ├── sounds.py                   # Retours sonores
│   └── text_processing.py          # Styles, ponctuation, dictionnaire, filtres
├── ui/
│   ├── acrylic.py                  # Helpers DWM (config, peinture, topmost)
│   ├── activity_state.py           # État visuel unique + accent Windows
│   ├── circular_wave_widget.py     # Double onde polaire (spectre FFT réel)
│   ├── dock_geometry.py            # Positionnement HUD (top/left/right/floating)
│   ├── help.py                     # Panneau d'aide bilingue
│   ├── hud.py                      # HUD (tiroir + languette) + System Tray
│   ├── language_dialog.py          # Sélecteur de langue et styles LLM
│   └── settings.py                 # Atelier de Configuration
├── tools/
│   ├── diag_dwm.py                 # Diagnostic DWM autonome (lecture seule)
│   └── test_acrylic_stability.py   # Test d'exécution réelle Windows 11
├── tests/
│   └── test_core_logic.py          # Tests unitaires
└── docs/
    ├── config-schema.md            # Schéma des clés config.json
    ├── description-fork-sttevo+.md # Description fonctionnelle du fork
    └── architecture-tandem.md      # Contexte écosystème (Phases 2-3)
```

Le dossier `src/` présent à la racine contient des artefacts web historiques : il ne fait **pas** partie de l'application active et ne doit pas être utilisé ni étendu.

## Périmètre et limites

- STTEvo+ gère la voix **sortante** : capture, transcription/traduction, personnalisation et injection.
- Le **Compagnon OCR / Vision** destiné à lire les messages reçus est un projet séparé (architecture tandem), non livré dans cette application.
- Aucune saisie textuelle dans l'interface principale.
- Pas de streaming vocal continu, pas de moteur IA local, pas d'injection simultanée dans plusieurs fenêtres.
- La reconnaissance et la traduction ne sont pas garanties parfaites.
- L'opacité perçue du HUD résulte de la composition entre le flou DWM/SWCA, le voile Qt et l'image de fond optionnelle ; les curseurs ne sont pas une mesure directe de l'opacité finale.

## Documentation

- [`AGENTS.md`](AGENTS.md) — architecture autorisée, règles de développement, validation et interdictions.
- [`docs/config-schema.md`](docs/config-schema.md) — options de `config.json`, valeurs et migrations.
- [`docs/description-fork-sttevo+.md`](docs/description-fork-sttevo+.md) — fonctions et différences du fork.
- [`docs/architecture-tandem.md`](docs/architecture-tandem.md) — séparation STTEvo+ / Compagnon OCR et phases futures.

---

**STTEvo+ : parler, traduire, puis injecter le texte final dans le champ Windows actif, sans interface web ni intégration spécifique à l'application cible.**
