# 🎙️ Speech to Translate Evolution — Description du Fork STTEvo+

Ce document constitue la présentation officielle et la fiche descriptive du fork **STTEvo+** de l'application **Speech to Translate Evolution**, créé via la fonctionnalité *remix* sur Google AI Studio.

---

## 1. Contexte & Démarche d'Isolation

Le projet **Speech to Translate Evolution** constitue un utilitaire de bureau local natif Windows 11 dédié à la dictée vocale instantanée, à la traduction automatique et à l'injection de texte sans perte de focus dans les applications actives.

Afin de préserver la stabilité de la branche principale (*main*) et de garantir une version de production parfaitement fonctionnelle pour l'usage quotidien, la création de ce fork via *remix* répond à une stratégie de développement modulaire et sécurisée :
* **Préservation du socle stable** : La branche d'origine conserve son architecture éprouvée, notamment PyQt6, Google Gemini et Windows 11 DWM Acrylic, sans risque de régression.
* **Espace d'expérimentation isolé** : Le fork **STTEvo+** accueille l'implémentation de nouvelles briques avancées (mode commande par phrase d'activation, édition vocale par épellation, dictionnaire personnel silencieux, styles de registres LLM, filtrage de modération et architecture BYOK).

---

## 2. Socle Technique Hérité de la Branche Principale

Le fork **STTEvo+** s'appuie sur la fondation logicielle robuste établie dans la branche principale :

* **Interface Graphique & Intégration Windows 11 DWM** :
  * Tuile translucide en verre dépoli (*Acrylic*) via le pipeline SWCA (`SetWindowCompositionAttribute`, `ACCENT_ENABLE_ACRYLICBLURBEHIND`) sur fenêtre frameless et layered, avec canal alpha Qt (`WA_TranslucentBackground`). Sous Windows 11, `DWMWA_SYSTEMBACKDROP_TYPE` (`38`) est réglé sur `DWMSBT_NONE` et `DWMSBT_TRANSIENTWINDOW` n'est utilisé qu'en repli si SWCA échoue. La tuile est ancrée au bord de l'écran par-dessus la barre des tâches via `screen.geometry()`.
  * Le même pipeline SWCA est utilisé sous Windows 10 (build < 22621). En cas d'échec des appels DWM/SWCA (ou hors Windows), repli sur un rendu sombre opaque (`#1f1f1f`) avec coins arrondis (`DWMWCP_ROUND`).
  * Languette rétractable manuelle (`DockTabWidget`) au ras de l'écran et gestion exclusive des paramètres via le **System Tray** (`QSystemTrayIcon`).
* **Pipeline de traduction batch** :
  * **Google Gemini (`google-genai`)** : Capture audio multimodale en mémoire (`sounddevice` / `numpy`), optimisée pour l'argot *gaming* et la dictée fluide.
  * **Groq** : Transcription audio via Whisper, suivie d'un traitement LLM pour la traduction.
  * **BYOK** : Pipeline configurable utilisant un endpoint compatible avec le format d'API OpenAI.
* **Injection & Contrôles Globaux** :
  * Détection automatique du champ éditable actif via **Windows UI Automation** (`UIAutomationCore.dll`) et repli **Win32** (`GetGUIThreadInfo`).
  * Injection instantanée via le presse-papiers (`pyperclip` + `Ctrl+V`) ou frappe simulée, suivie de la validation optionnelle `Entrée`.
  * Raccourcis clavier globaux (`pynput`) et support manette Xbox (`XInput` via `ctypes`) en modes *Hold* (Push-to-Talk) ou *Toggle*.
  * Atténuation automatique du volume système (*Audio Ducking* via `pycaw`) pendant la prise de parole avec restauration garantie dans un bloc `finally`.
  * Indicateur d'activité polaire vectoriel (`CircularWaveWidget`) à 60 FPS synchronisé sur la couleur d'accentuation Windows (`DwmGetColorizationColor`).

---

## 3. Nouvelles Fonctionnalités & Innovations (Périmètre STTEvo+)

### 3.0. Moteurs Supportés

STTEvo+ s'appuie sur trois moteurs de traduction unifiés,
tous compatibles avec les fonctionnalités d'édition (styles, modération,
dictionnaire personnel) :

| Moteur | Rôle | Pipeline | Points forts |
|---|---|---|---|
| **Google Gemini Flash Lite** (`gemini-flash-lite-latest`) | Défaut | 1 appel multimodal (WAV → texte) | Qualité, simplicité, 1 clé |
| **Groq** (Whisper + LLM) | Alternative « privacy + vitesse » | 2 appels (Whisper STT → LLM traduction) | Vitesse, 8h/j gratuit, **pas d'entraînement sur les données** |
| **BYOK** (Claude, DeepSeek, GPT, tout endpoint compatible OpenAI) | Avancé | 2 appels (étage 1 audio→texte + BYOK post-traitement) | N'importe quel LLM |

**Les trois moteurs sont compatibles** avec les fonctionnalités de post-traitement :
styles, modération, dictionnaire personnel et nettoyage de ponctuation.
Cette unification évite une expérience utilisateur incohérente où certaines
options seraient grisées ou inactives selon le moteur sélectionné.

**Traitement batch** : STTEvo+ fonctionne en mode batch (parle →
relâche → traitement → texte). Ce choix unifie les moteurs et permet
l'application cohérente des styles, de la modération, du dictionnaire
personnel et du nettoyage de ponctuation.

### 3.1. Mode Commande & Phrase Magique
* **Phrase unique** : « Evo changement de mode » (et variantes tolérées :
  « évo », « hé vo », « change de mode », « change mode »). Un seul
  déclencheur, un toggle — la même phrase fait entrer en mode commande et
  revenir en mode dictée.
* **Tolérance STT** : normalisation minuscule + suppression d'accents +
  suppression de ponctuation + distance de Levenshtein ≤ 2 sur les mots-clés.
* **Retour visuel** : halo cyan/ambre pulsant 1,2 s sur le HUD et la
  languette, source = couleur d'accent Windows (`DwmGetColorizationColor`).
* **Sortie de secours** : `Escape` clavier global + clic droit HUD +
  expiration optionnelle si `COMMAND_MODE_TIMEOUT_SEC` est réglé sur une valeur positive
  (défaut `0` : pas d'expiration automatique du mode commande) → retour dictée auto.

**Découpage Tier 1 / Tier 2** :
- **Tier 1 (Phase 1, buffer local)** : « remplace le dernier mot »,
  « épelle », « annule », « envoie », « volume +/-, », « repasse en dictée ».
- **Tier 2 (Phase 3, via IPC Compagnon OCR)** : « remonte de N lignes »,
  « va au paragraphe suivant », « remplace la ligne 12 ».

### 3.2. Édition Vocale & Épellation Dynamique
* **Ordres d'action Tier 1** (cf. §3.1) opérant exclusivement sur le
  buffer texte interne non encore injecté.
* **Épellation vocale** : « Evo épelle le dernier mot » ou « Evo épelle le
  mot précédent » → dictée lettre par lettre, table phonétique
  (OTAN + française fusionnées, désambiguïsation par contexte).
* **Mémoire restreinte** : jamais au-delà du buffer courant non envoyé.
  Le « mot sous le curseur » est **impossible** sans OCR → exclu du Tier 1.

### 3.3. Dictionnaires & Termes Étrangers
**Deux dictionnaires distincts, à ne pas confondre** :

* **`dictionary_personal.json`** — STTEvo+ uniquement, **éditable**, sert à
  corriger les erreurs STT récurrentes (ex. *Cohen* → *Qwen*). Chaque entrée
  = `{ "wrong": "Cohen", "correct": "Qwen", "case_sensitive": false }`.
  Appliqué en post-traitement sur la transcription, avant l'injection.
  Enregistrement silencieux possible via une commande d'épellation.

* **`filters.json`** — **dupliqué en dur dans chaque repo** (STTEvo+ et
  Compagnon OCR), **éditable dans chaque app**. Sert au filtrage de
  modération (§3.5). Structure : liste de mots + regex, classés par
  catégorie (insultes, sexuel, racial). Versionné à l'identique dans les
  deux repos pour garantir un comportement cohérent.

### 3.4. Registres & Styles de Réponse (LLM uniquement)
* **Trois styles** : *Formel / Courrier* (pas d'abréviation, pas d'argot),
  *Standard* (défaut), *Familier / Gaming* (argot, callouts, abréviations
  préservés).
* **UI** : intégré à la boîte de dialogue ouverte au clic sur le drapeau
  du HUD (à côté du sélecteur de langue cible) — 3 boutons radio.
* **Application** : consigne système injectée dans le prompt Gemini / Groq
  / BYOK. Les trois moteurs supportent les styles.
* **Garantie de sortie brute** : instruction stricte au LLM d'émettre
  uniquement le texte traduit et stylisé, sans préambule ni markdown.

### 3.5. Filtrage de Modération (« Filtrage Parental »)
* **Option activable** (`MODERATION_ENABLED`), avec 3 modes :
  `mask` (masquage par `***`), `replace` (équivalent neutre), `block`
  (blocage complet de la phrase).
* **Double mécanisme** : consigne système dans le prompt LLM (Gemini /
  Groq / BYOK) + **filtre local Python** exécuté en post-traitement final,
  avant injection. Le filtre local est la garantie — le LLM peut échouer.
* **Base** : `filters.json` (§3.3).

### 3.6. Architecture BYOK (Bring Your Own Key)
* **3 champs libres** dans l'Atelier : `BYOK_ENDPOINT`, `BYOK_KEY`,
  `BYOK_MODEL`. Aucune liste de fournisseurs pré-enregistrée.
* **Pas d'Ollama, pas de llama.cpp, pas de modèles locaux** — interdit
  explicitement (cf. AGENTS.md).
* **Pipeline à 2 étages obligatoire** (les LLM texte-only sont la norme) :
  1. **Étage 1 (audio → texte)** : Gemini Flash Lite **ou** Groq Whisper,
     selon le moteur principal sélectionné.
  2. **Étage 2 (texte → texte final)** : endpoint BYOK (transcription +
     traduction + style + modération).
* **Flag `BYOK_INPUT_MODE`** (`"text"` par défaut, `"audio"` optionnel) :
  autorise les endpoints multimodaux (GPT-4o, Gemini endpoint custom) à
  fusionner en un seul appel.
* **Sécurité** : clés stockées via Windows DPAPI (`CryptProtectData`),
  jamais dans les logs, jamais dans `config.json` en clair.

### 3.7. Nettoyage de Ponctuation
* **Instruction de prompt** aux LLM : « Ne ponctue pas les pauses de
  réflexion. Ne termine une phrase que sur une frontière grammaticale
  complète. N'ajoute pas de point final à un segment qui n'est pas une
  phrase complète. »
* **Strip local** en post-traitement : suppression d'un point final isolé
  sur segment court (< 8 mots) sans majuscule suivante dans le segment
  concaténé.
* **Segmentation batch** : le pipeline ne dépend pas d'un paramètre de
  segmentation du silence propre à un moteur de streaming.

### 3.8. Configuration et migration
La configuration est centralisée dans `config.json`. Au premier lancement,
les anciennes clés ou valeurs devenues obsolètes doivent être détectées et
migrées proprement, avec une information claire de l'utilisateur lorsque
la migration modifie le comportement du moteur sélectionné.

---

## 4. Choix de Conception & Périmètre d'Exclusion

Dans le souci de maintenir une application réactive, robuste et focalisée sur son cas d'usage principal, une fonctionnalité exploratoire a été **explicitement écartée** lors des arbitrages d'architecture :

* **Exclusion de l'injection simultanée multi-fenêtres** : L'injection synchrone dans plusieurs champs texte ou fenêtres distinctes (sur le modèle de la sélection multiple par la touche *Alt* dans l'éditeur Kate) a été abandonnée. La gestion du focus Win32 sur plusieurs processus tiers distincts présente une complexité extrême et des risques élevés de perte de focus ou de sauts de curseur, pour une utilité réelle très marginale au quotidien.

---

## 5. Synthèse des Capacités : Main vs. Fork STTEvo+

| Fonctionnalité | Branche Principale (STTEvo Main) | Fork Expérimental (STTEvo+) |
| :--- | :--- | :--- |
| **Interface HUD Acrylic DWM** | ✅ Prise en charge native Windows 11 | ✅ Identique + retours lumineux dédiés |
| **Moteurs de traduction** | ✅ Architecture de la branche principale | ✅ Gemini, Groq et BYOK en traitement batch |
| **Injection UIA & Win32 / Ducking** | ✅ Fonctionnels et stabilisés | ✅ Conservés sans modification |
| **Mode Commande & Phrase Magique** | ❌ Non présent | 🚀 **Actif (*« Evo, change de mode »*)** |
| **Édition & Épellation Vocale** | ❌ Non présent | 🚀 **Actif (Remplacement & Table phonétique)** |
| **Dictionnaire Personnel Silencieux** | ❌ Non présent | 🚀 **Actif (Auto-enregistrement silencieux)** |
| **Styles de Réponse (Formel/Gaming)** | ❌ Non présent | 🚀 **Actif (Intégré à la tuile drapeau)** |
| **Filtrage de Modération** | ❌ Non présent | 🚀 **Actif (Optionnel hybride LLM/Local)** |
| **Modèles Personnalisés BYOK** | ❌ Limité aux modèles prédéfinis | 🚀 **Actif (Endpoints REST / OpenAI)** |

---

## 6. Directives de Contribution & Déploiement

Le fork **STTEvo+** suit les mêmes directives d'architecture stricte définies dans `AGENTS.md` :
1. Application **100% Python / PyQt6** locale sous Windows 11 (aucune couche web React/Vite/TS).
2. Validation statique obligatoire via `python -m py_compile` avant toute soumission.
3. Exécution non-bloquante sur le thread principal PyQt6 avec communication thread-safe via `hud_bridge`.
