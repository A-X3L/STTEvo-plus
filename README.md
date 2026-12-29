# 🎙️ Speech to Translate Evolution+ (STTEvo+)

**Utilitaire de bureau Windows 11 natif (100 % Python / PyQt6)** dédié à la dictée vocale instantanée, à la traduction automatique *batch* et à l'injection de texte sans vol de focus dans n'importe quelle application active (jeux, Discord, navigateurs, éditeurs de code, messageries).

---

## ✨ Fonctionnalités principales

### 1. Moteurs IA unifiés (100 % Batch)
STTEvo+ fonctionne en mode *batch* (parler → relâcher → traitement → injection) afin de garantir la prise en charge uniforme des styles, du dictionnaire personnel, du nettoyage de ponctuation et de la modération locale :

| Moteur | Pipeline | Modèles par défaut | Points forts |
| :--- | :--- | :--- | :--- |
| **Google Gemini** *(défaut)* | 1 appel multimodal (WAV → texte) | `gemini-flash-lite-latest` | Simplicité (1 clé), qualité et rapidité |
| **Groq** | 2 appels (Whisper STT → LLM) | `whisper-large-v3-turbo` + `qwen-3.8-27b` | Très faible latence, pas d'entraînement sur vos données |
| **BYOK** *(Bring Your Own Key)* | 2 étages HTTP (`requests`) ou audio natif | Endpoint compatible OpenAI (`chat/completions`) | Libre choix du LLM (DeepSeek, OpenRouter, OpenAI, etc.) |

> **Note de migration** : Microsoft Azure Speech SDK et le streaming continu ont été retirés. Au premier lancement avec un ancien `config.json` Azure, un assistant propose de migrer automatiquement vers Gemini ou Groq tout en conservant vos autres réglages.

### 2. HUD Windows 11 Desktop Acrylic & System Tray
- **Architecture à deux fenêtres sans perte de focus** (`WS_EX_NOACTIVATE` + `HWND_TOPMOST`) :
  - **Tiroir HUD** (`HudDrawerWindow`) : bouton micro/sourdine, curseur de volume d'entrée micro Windows, onde vocale radiale non rotative (spectre FFT logarithmique sur 24 bandes en temps réel) et badge drapeau cliquable.
  - **Languette rétractable** (`HudTabWindow`) : permet de replier/déplier le tiroir en un clic.
- **Rendu Desktop Acrylic natif** : combinaison de `DwmSetWindowAttribute` (`DWMWA_SYSTEMBACKDROP_TYPE = 38`, `DWMWA_WINDOW_CORNER_PREFERENCE = 33`) et de `SetWindowCompositionAttribute` avec alpha DWM/Qt découplé, image de fond optionnelle façon Windows Terminal, et repli sombre opaque `#1f1f1f` hors Windows 11.
- **Ancrage intelligent** : bords `top`, `left`, `right` (bord `bottom` désactivé et migré vers `top`) ou mode **flottant** avec glisser-déposer et aimantation automatique sur les bords.
- **Couleur d'accentuation dynamique** : synchronisée avec Windows 11 (`UISettings` / registre DWM) ou personnalisable.

### 3. Mode Commande Vocal (Tier 1) & Halo Arc-en-Ciel
- **Activation** : prononcez la phrase magique **« Evo changement de mode »** (tolérance phonétique et distance de Levenshtein ≤ 2) pour basculer en Mode Commande.
- **Identité visuelle dédiée** : halo **arc-en-ciel HSV animé** (~30 FPS uniquement lorsqu'il est actif) avec respiration douce (`±15 %`, période `2 s`) et fondus d'entrée/sortie de `300 ms` sur la bordure, la teinte acrylique, l'onde vocale et la languette repliée. La vitesse du cycle est réglable dans l'onglet *Apparence* (`2,0 s – 8,0 s`, défaut `3,5 s`). L'état `erreur` conserve la priorité absolue en rouge uni.
- **Commandes vocales disponibles sur le tampon local** :
  - *Dictée libre* : accumule les phrases dans le tampon local sans injection immédiate.
  - **`envoie`** / **`valide`** / **`send`** : nettoie, applique le post-traitement et injecte le contenu du tampon, puis le vide.
  - **`annule`** / **`efface`** / **`cancel`** : vide le tampon sans rien injecter.
  - **`remplace le dernier mot par <X>`** : corrige le dernier mot du tampon.
  - **`épelle le dernier mot`** ou **`épelle le mot précédent`** : dictez lettre par lettre avec l'alphabet phonétique fusionné **OTAN + français** (ex. *« Québec William Echo Nicolas »* → `qwen`) ; le mot corrigé est appris silencieusement dans `dictionary_personal.json`.
  - **`volume +`** / **`volume -`** : ajuste le volume principal Windows.
  - **Sortie du mode commande** : répétez la phrase magique, dites **`repasse en dictée`**, appuyez sur **`Échap`** ou faites un **clic droit** sur le HUD (sans expiration automatique par défaut, `COMMAND_MODE_TIMEOUT_SEC = 0`).

### 4. Styles de réponse, Dictionnaire & Modération 100 % locale
- **Registres LLM** (via le badge drapeau du HUD) : **Standard**, **Formel / Courrier**, **Familier / Gaming** et **Personnalisé** (fenêtre modale multiligne dédiée).
- **Nettoyage de ponctuation** : consigne anti-ponctuation sur pauses de réflexion + suppression locale du point final isolé sur les segments courts (< 8 mots).
- **Dictionnaire personnel** (`dictionary_personal.json`) : corrections STT éditables et sensibles ou non à la casse.
- **Modération 100 % locale** (aucun filtrage envoyé au LLM) :
  - 3 modes : `mask` (`***`), `replace` (équivalent neutre) ou `block` (blocage de la phrase).
  - Séparation propre dans `%APPDATA%\STTEvo+` entre la base anglaise LDNOOBW en lecture seule (`moderation_base_en.json`, mise à jour à la demande) et vos règles/regex personnalisées (`filters_user.json`), avec détection des variantes (leetspeak, espaces, séparateurs).

### 5. Audio, Sons de déclenchement & Contrôles
- **Microphones WASAPI uniquement** (dédoublonnés), gain logiciel (`MIC_GAIN`), contrôle du volume d'entrée micro Windows synchronisé entre le HUD et les paramètres (`pycaw`), et **Audio Ducking** automatique pendant la capture avec restauration garantie.
- **4 événements sonores personnalisables** (`dictation_start`, `dictation_stop`, `command_enter`, `command_exit`) : bips UI doux Windows 11 par défaut dans `assets/sounds/`, sélection de fichiers `.wav` personnalisés, volume global, lecture asynchrone non superposable (`QSoundEffect`) et repli silencieux vers le son par défaut si un fichier personnalisé est introuvable.
- **Raccourcis globaux & Manette** : clavier global (`pynput`, défaut `F8`) et manette Xbox (`XInput` via `ctypes`, défaut `R_THUMB`) en mode *Hold* (Push-to-Talk) ou *Toggle*.
- **Sécurité des clés API** : chiffrement inline **Windows DPAPI** (`dpapi:<base64>`) directement dans `config.json` (repli `plain` configurable) et masquage automatique des secrets dans les journaux.

---

## 🛠️ Prérequis & Installation (Windows 11)

- **Système** : Windows 11 (recommandé pour le rendu Desktop Acrylic DWM ; repli opaque fonctionnel sous Windows 10)
- **Python** : **Python 3.10+** disponible dans le `PATH`

### Lancement rapide (recommandé)
Double-cliquez sur le lanceur Windows ou exécutez-le depuis un terminal :

```bat
speech_to_translate\run_speech_to_translate.bat
```

Ce script crée automatiquement un environnement virtuel portable (`.venv`), installe les dépendances de `speech_to_translate/requirements.txt` et démarre l'application sans fenêtre console (`pythonw.exe`). Ajoutez `--console` pour afficher les logs en direct dans le terminal.

### Installation manuelle

```powershell
cd speech_to_translate
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

---

## ⚙️ Configuration rapide

1. Au lancement, l'icône apparaît dans le **System Tray** (zone de notification Windows) et le **HUD** s'affiche sur le bord supérieur de l'écran.
2. Faites un **clic droit** sur l'icône du System Tray (ou double-clic) → **Atelier de Configuration...** (7 onglets : *Général & Langues*, *Moteurs IA*, *Audio & Micro*, *Raccourcis & Mode*, *Dictionnaire & Modération*, *Apparence*, *Aide*).
3. Dans l'onglet **Moteurs IA**, renseignez votre clé API (**Gemini**, **Groq** ou **BYOK**) et cliquez sur **Tester la connexion**.
4. Cliquez sur le **drapeau** du HUD pour choisir la langue cible et le style de réponse.

> La liste complète des clés `config.json` est documentée dans [`docs/config-schema.md`](docs/config-schema.md).

---

## 📁 Architecture du projet

```text
speech_to_translate/
├── main.py                          # Point d'entrée, mutex instance unique, migration & mode --check
├── config.py                        # Configuration thread-safe, i18n FR/EN, hud_bridge, DPAPI
├── config.json                      # Paramètres persistants
├── requirements.txt                 # Dépendances Python
├── run_speech_to_translate.bat      # Lanceur Windows (venv + pythonw)
├── dictionary_personal.json         # Dictionnaire personnel de corrections STT
├── filters.json                     # Modèle/repli de filtres de modération
├── assets/sounds/                   # Sons WAV Windows 11 par défaut (4 événements)
├── core/
│   ├── api.py                       # Pipeline batch thread-safe (TranslationPipeline)
│   ├── audio.py                     # Capture WASAPI, spectre FFT 24 bandes & AudioDucker pycaw
│   ├── byok_speech.py               # Client BYOK 2 étages HTTP & test de connexion
│   ├── command_mode.py              # Mode commande Tier 1, phrase magique & épellation phonétique
│   ├── flags.py                     # Téléchargement asynchrone et cache des drapeaux
│   ├── groq_speech.py               # Client Groq batch (Whisper + LLM)
│   ├── injector.py                  # Injection Presse-papiers+Ctrl+V / SendInput Unicode Win32
│   ├── inputs.py                    # Raccourcis clavier globaux pynput & manette Xbox XInput
│   ├── security.py                  # Chiffrement DPAPI Windows & rédaction des secrets
│   ├── sounds.py                    # Lecteur QSoundEffect non bloquant et non superposable
│   └── text_processing.py           # Prompts styles, ponctuation, dictionnaire & modération locale
├── ui/
│   ├── acrylic.py                   # API DWM Acrylic + courbe d'opacité non linéaire
│   ├── activity_state.py            # Source unique d'état, accent Windows & halo arc-en-ciel 30 FPS
│   ├── circular_wave_widget.py      # Onde vocale polaire pilotée par le spectre FFT réel
│   ├── dock_geometry.py             # Géométrie d'ancrage (top/left/right) & mode flottant
│   ├── help.py                      # Panneau d'aide intégré bilingue FR/EN
│   ├── hud.py                       # HudDrawerWindow, HudTabWindow, HudWindow & TrayController
│   ├── language_dialog.py           # Sélecteur de langue cible, styles & prompt personnalisé
│   └── settings.py                  # Atelier de Configuration (7 onglets)
├── tools/
│   └── diag_dwm.py                  # Outil diagnostic DWM autonome (génère diag_dwm_report.txt)
└── tests/
    └── test_core_logic.py           # Suite de tests unitaires
```

---

## 🧪 Tests, Diagnostics & Packaging `.exe`

### Vérification statique et tests unitaires
Depuis la racine du dépôt :

```bash
python -m py_compile speech_to_translate/main.py speech_to_translate/config.py speech_to_translate/core/*.py speech_to_translate/ui/*.py
python -m unittest speech_to_translate/tests/test_core_logic.py -v
python speech_to_translate/main.py --check
```

### Diagnostic DWM Acrylic (Windows 11)
Pour vérifier les attributs appliqués par le compositeur DWM (`WS_EX_LAYERED`, `DWMWA_SYSTEMBACKDROP_TYPE`, `SetWindowCompositionAttribute`) :

```powershell
python speech_to_translate\tools\diag_dwm.py
```

Le rapport détaillé est écrit dans `speech_to_translate/tools/diag_dwm_report.txt`.

### Packaging autonome via PyInstaller (Windows)
Les chemins de ressources (`ASSETS_DIR`, `SOUNDS_DIR`) utilisent `BUNDLE_DIR` (`sys._MEIPASS` en mode *frozen*). Exemple de compilation en exécutable unique :

```powershell
pip install pyinstaller
pyinstaller --noconfirm --onefile --windowed ^
  --name "STTEvo+" ^
  --add-data "speech_to_translate\assets;assets" ^
  --add-data "speech_to_translate\dictionary_personal.json;." ^
  --add-data "speech_to_translate\filters.json;." ^
  speech_to_translate\main.py
```

---

## 🤝 Écosystème Tandem (Feuille de route)

**STTEvo+** constitue le pilier **Dictée & Émission** d'une architecture modulaire en tandem (cf. [`docs/Architecture en Tandem _ Répartition Modulaire entre STTEvo+ et le Compagnon OCR.md`](docs/Architecture%20en%20Tandem%20_%20R%C3%A9partition%20Modulaire%20entre%20STTEvo+%20et%20le%20Compagnon%20OCR.md)). Le futur **Compagnon OCR** prendra en charge la lecture d'écran entrante et les commandes vocales spatiales (Tier 2) via un bus IPC local sans impact sur la latence de dictée.
