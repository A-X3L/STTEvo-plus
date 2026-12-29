### Architecture en Tandem : Répartition Modulaire entre STTEvo+ et le Compagnon OCR

#### 1\. Clarification du Périmètre et Principes d'Isolation

L'évolution de l'écosystème Speech to Translate repose sur une séparation nette des responsabilités entre deux applications complémentaires travaillant en tandem. Cette architecture modulaire garantit une isolation stricte des processus : un incident sur le traitement visuel ou l'analyse OCR n'interrompt pas le flux principal de dictée vocale, et inversement.  
Le premier pilier,  **STTEvo+** , conserve la responsabilité exclusive de la chaîne d'émission et de dictée vocale basse latence. Le second pilier, le  **Compagnon Vision/OCR** , prend en charge la perception visuelle de l'écran, la traduction de la langue de l'interlocuteur vers la langue de l'utilisateur, le filtrage de modération et la navigation spatiale guidée par la structure des documents.

#### 2\. Matrice Comparative de Répartition des Fonctionnalités

Le tableau ci-dessous synthétise la répartition des rôles, des moteurs sous-jacents et des exigences de performance entre les deux modules.  
Dimension Fonctionnelle,Module 1 : STTEvo+ (Dictée & Émission),Module 2 : Compagnon OCR (Lecture & Navigation)  
Objectif Principal,"Capture microphone, traduction et injection de la voix de l'utilisateur.","Analyse d'écran, traduction des réponses reçues et contrôle spatial."  
Sens du Flux d'Information,Sortant (Utilisateur → Application cible).,Entrant (Écran / Application cible → Utilisateur).  
Moteurs Majeurs,"Azure Speech / Whisper, Gemini, BYOK, SendInput Win32.","Windows OCR API / Tesseract, Gemini, Direct3D / GDI Capture."  
Dictionnaire & Vocabulaire,"Dictionnaire personnel local, paires phonétiques, raccourcis.",Inexistant (s'appuie sur le dictionnaire partagé si nécessaire).  
Contrainte de Latence,Temps réel strict (\< 300 ms pour l'injection).,"Asynchrone / À la demande (500 ms à 1,5 s selon la zone)."  
Filtrage Parental / Offensant,Filtre léger optionnel en pré-injection.,Filtre principal bi-directionnel (textes lus à l'écran & contextes).  
Mode Commande Vocale,Tampon local restreint (dernière injection/ligne).,"Navigation visuelle avancée (""remonte de N lignes"", paragraphes)."  
Interface Graphique (UI),"HUD Languette Acrylic Windows 11, sélecteur de drapeaux.","Overlay d'affichage contextuel, bulles de traduction sur profil."

#### 3\. Module 1 : STTEvo+ (Noyau de Dictée Vocale & Émission)

Le module STTEvo+ constitue le cœur battant du système de dictée. Sa priorité absolue est le traitement fluide du signal sonore et l'injection rapide du texte traduit dans la fenêtre active.

##### 3.1. Gestion du Dictionnaire Personnel et Raccourcis Locaux

Le dictionnaire personnel réside exclusivement dans STTEvo+ afin d'intervenir au plus près du pipeline de transcription et de traduction sortante :

* **Substitutions Phonétiques**  : Correction automatique des termes mal transcrits par le moteur STT (ex.  *Cohen*  transformé en  *Qwen* , ou  *AI Studio*  perçu comme  *EYE* ).  
* **Raccourcis et Abréviations**  : Expansion automatique d'expressions courtes en texte complet (ex.  *gg*  →  *good game* ,  *brb*  →  *be right back* ).  
* **Apprentissage Silencieux**  : Enregistrement direct des nouvelles règles en arrière-plan lors de l'utilisation des commandes d'épellation vocale, sans interrompre la dictée par des fenêtres de confirmation.

##### 3.2. Adaptabilité des Registres de Langue (Styles LLM)

Lorsqu'une clé LLM (Gemini ou BYOK) est activée pour repasser sur le texte dicté, STTEvo+ applique les consignes de style définies par l'utilisateur :

* **Styles Intégrés**  : Registre  *Formel / Courrier* ,  *Standard* , ou  *Familier / Gaming* .  
* **Emplacement UI**  : Réglage rapide accessible dans la boîte de dialogue associée au drapeau de langue sur le HUD.  
* **Garantie de Sortie Brute**  : Consigne système stricte imposant au modèle d'émettre uniquement le texte traduit et stylisé, prêt à l'injection sans préambule.

##### 3.3. Engine d'Injection et Tampon d'Édition Immédiate

* **Injection Windows Natif**  : Utilisation du presse-papiers et des événements synthétiques Win32 pour garantir une écriture instantanée sans perte de focus.  
* **Tampon Restreint de Secours**  : Conservation en mémoire du texte dicté lors de la séquence courante tant que la touche  *Entrée*  n'a pas été actionnée, permettant une annulation ou une correction de dernier recours.

#### 4\. Module 2 : Compagnon Vision/OCR (Lecture, Traduction Entrante & Navigation)

Le Compagnon OCR transforme l'application d'un simple outil de dictée en un véritable assistant de communication bidirectionnel et de navigation contextuelle.

##### 4.1. Lecture d'Écran et Traduction Entrante

* **Capture de Zones Ciblées**  : Analyse optique des fenêtres de chat, zones de saisie ou documents ouverts à l'écran via l'API Windows OCR.  
* **Traduction Inverse**  : Traduction automatique de la langue de l'interlocuteur vers la langue maternelle de l'utilisateur.  
* **Overlay Translucide**  : Affichage des traductions sous forme de bulles élégantes ou de surbrillances directement positionnées au-dessus du texte original.

##### 4.2. Centralisation du Filtrage Parental et Offensant

Le module OCR constitue l'emplacement idéal pour héberger le moteur de modération du contenu :

* **Analyse Bi-directionnelle**  : Filtrage des propos à caractère sexuel, injurieux ou racial sur les textes lus à l'écran (messages reçus) ainsi qu'en vérification croisée sur le flux de dictée.  
* **Comportement Modulable**  : Possibilité de masquer les termes sensibles (masquage par caractères d'étoiles \*\*\*), de les remplacer par des équivalents neutres ou de bloquer l'affichage de la zone.

##### 4.3. Navigation Visuelle par Phrase Magique et Mode Commande Spatiale

L'intégration de la reconnaissance optique offre au mode commande une dimension spatiale impossible à obtenir avec le seul moteur STT :

* **Détection des Lignes et Paragraphes**  : L'OCR identifie la numérotation des lignes (dans les éditeurs de code) ou la disposition des blocs de texte à l'écran.  
* **Commandes Vocales Spatiales**  : Prise en charge des ordres complexes tels que  *"Evo, change de mode"* , suivi de  *"remonte de 4 lignes"* ,  *"va au paragraphe suivant"*  ou  *"remplace la ligne 12"* .  
* **Exécution Précise**  : Traduction de l'ordre vocal en déplacement exact du curseur (envois de touches fléchées calculés ou clics positionnels ciblés).

#### 5\. Protocoles d'Interconnexion et Architecture Système

Pour maintenir une indépendance totale tout en permettant une expérience utilisateur unifiée, les deux modules échangent via un bus de communication local ultra-léger.  
\+-------------------------------------------------------------------+  
\|                        APPLICATION CIBLE                          \|  
\|                 (Jeux, Discord, VS Code, Notepad)                 \|  
\+-------------------------------------------------------------------+  
       ▲                                               │  
       │ (Injection Win32)                             │ (Capture Écran)  
       │                                               ▼  
\+-----------------------------+               \+-----------------------------+  
\|        MODULE 1             \|  IPC Local    \|          MODULE 2           \|  
\|         STTEvo+             \| ────────────\> \|        COMPAGNON OCR        \|  
\|  (Dictée, STT, Dictionnaire)\| \<──────────── \| (Lecture, Filtrage, Visual) \|  
\+-----------------------------+  (Sockets/UDP)+-----------------------------+  
       ▲                                               ▲  
       │                                               │  
       └──────────────────────┬────────────────────────┘  
                              │  
                    \+-------------------+  
                    \| CONFIGURATION JSON\|  
                    \|     PARTAGÉE      \|  
                    \+-------------------+

##### 5.1. Communication Inter-Processus (IPC)

* **Canal Socket UDP / Pipe Nommé Local**  : Échange d'événements courts entre les deux applications (ex. signalement d'activation du mode commande visuel ou transmission du statut du dictionnaire).  
* **Zero-Latency Impact**  : Si l'un des deux modules est fermé ou plante, l'autre continue de fonctionner sans blocage ni attente réseau.

##### 5.2. Partage du Fichier de Configuration

* **Structure JSON Unique**  : Les deux applications partagent la même structure de clés (config.json), garantissant la cohérence des paramètres d'API (Azure, Gemini, BYOK) et des préférences de thèmes visuels Acrylic Windows 11\.

#### 6\. Plan d'Implémentation Recommandé

* **Phase 1 : Finalisation du Fork STTEvo+**  
* Implémenter le dictionnaire local, les styles LLM, le support BYOK et le mode commande restreint au tampon local.  
* Valider la stabilité de l'injection Win32 et du HUD PyQt6.  
* **Phase 2 : Développement du Noyau du Compagnon OCR**  
* Créer l'application compagnon avec capture d'écran Windows OCR et affichage Overlay.  
* Intégrer la traduction entrante et le moteur de filtrage parental.  
* **Phase 3 : Connexion IPC et Commandes Visuelles Spatiales**  
* Relier les deux modules via le bus IPC local.  
* Activer les commandes vocales basées sur le repérage visuel des lignes et paragraphes.

