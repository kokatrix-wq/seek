# Seek

Seek est un poste individuel de recherche d’emploi pour Windows. Le serveur, l’interface et la base de données tournent sur votre PC, sans compte Seek, abonnement ni télémétrie applicative. Vous choisissez où tourne l’IA et quand interroger les sites d’offres. Avec un fournisseur IA cloud, les documents nécessaires à la génération quittent le poste.

## Les espaces de travail

| Espace | Ce que vous pouvez y faire |
| --- | --- |
| Studio CV | Importez plusieurs PDF, DOCX, TXT, MD ou images (JPEG, PNG, WebP). Fusionnez les sources en un **Profil Maître** éditable. Relisez les notes d’audit pour corriger les affirmations sans preuve avant de générer un CV. La saisie manuelle est également possible. |
| CVthèque | Nommez, sauvegardez et révisez vos CV. L’architecture A dispose le texte sur deux colonnes, l’architecture B sur une seule. Ajustez palette sectorielle, en-tête, motifs SVG décoratifs et densité dans l’aperçu. Le texte reste extractible pour les logiciels de recrutement. Chromium produit un PDF vectoriel et Seek contrôle la page A4 et l’extraction du texte. Un contenu trop dense peut demander une révision. |
| Métiers compatibles | Découvrez les métiers ROME 4.0 en trois niveaux de priorité. Examinez les critères remplis et manquants. Une preuve relie un critère à une citation et à son champ dans le Profil Maître. Pour chaque métier suivi, définissez des expressions requises et appréciées afin de filtrer et classer les offres. |
| Radar | Synchronisez les sources choisies, importez une URL ou collez le texte d’une annonce. Recherchez en plein texte, combinez les filtres et consultez distance et temps de trajet lorsqu’ils sont disponibles. La déduplication rapproche les annonces de plusieurs sources. Le Radar distingue les offres actives, retirées et republiées et conserve la liste des exclusions. |
| Atelier dossier | Depuis une offre suivie, générez un CV adapté ou une lettre de motivation sur mesure. Relisez la lettre, copiez le texte brut ou exportez le PDF A4 assorti au CV. |
| Candidatures | Faites évoluer le dossier de « À approfondir » à « Postulée », puis consignez entretien, réponse ou proposition. Le délai sans réponse aide à repérer les dossiers à relancer. Retrouvez l’offre et les documents associés après son retrait. « Abandonner » retire le dossier du suivi actif et conserve son historique. |
| Console et Paramètres | Filtrez le journal local par texte et niveau, suivez les opérations en direct ou consultez les événements plus anciens. Configurez modèles, domicile, rayon, routage et identifiants. Téléchargez une sauvegarde SQLite. |

## Installation et premier lancement

1. Installez Python **3.11 ou ultérieur, 64 bits**, avec le lanceur Windows `py` ou la commande `python` accessible dans le PATH. Prévoyez plusieurs Go libres pour l’environnement Python, Chromium et le modèle d’embeddings.
2. Extrayez **tout** le ZIP dans un dossier accessible en écriture. Ouvrez ce dossier et double-cliquez sur **start.bat**. Au premier lancement, une connexion Internet est nécessaire. Le script crée `.venv`, installe les dépendances de `requirements.txt`, installe Chromium via Playwright et démarre Seek.
3. Gardez la console ouverte. L’interface s’ouvre sur [127.0.0.1:8765](http://127.0.0.1:8765) et la [documentation interactive de l’API](http://127.0.0.1:8765/docs) est disponible pendant la session. La fermeture du dernier onglet Seek arrête normalement le serveur après cinq secondes. Vous pouvez aussi utiliser Ctrl+C.
4. Pour une fenêtre Windows dédiée, installez WebView2 et exécutez la commande suivante depuis le dossier Seek. Activez ensuite PyWebView dans **Paramètres** et redémarrez Seek.

```powershell
.\.venv\Scripts\python.exe -m pip install pywebview
```

### Extension de capture locale

- **Chrome ou Edge** — Ouvrez `chrome://extensions` ou `edge://extensions`, activez le mode développeur, cliquez sur « Charger l’extension non empaquetée » et sélectionnez le dossier `browser_extension/`.
- **Firefox** — Ouvrez `about:debugging#/runtime/this-firefox`, cliquez sur « Charger un module complémentaire temporaire » et sélectionnez `browser_extension/manifest.json`. Renouvelez le chargement après chaque redémarrage de Firefox.
- Démarrez Seek et ouvrez la fiche détaillée de l’offre dans son propre onglet. Cliquez sur l’extension Seek pour transmettre le texte au serveur local. La confirmation indique si l’annonce a été créée ou mise à jour.

## De la première configuration à la candidature

1. **Paramètres** — Choisissez et testez votre modèle IA. Enregistrez une commune proposée et le rayon souhaité.
2. **Studio CV → CVthèque** — Déposez vos sources, lancez la fusion et vérifiez le profil ligne par ligne. Corrigez-le, générez un CV de référence et enregistrez la version relue dans la CVthèque.
3. **Métiers compatibles** — Lancez « Analyser mon profil », examinez les preuves, ajustez les priorités et sélectionnez les métiers à surveiller. « Relier au profil » permet de rattacher un critère à un extrait exact.
4. **Radar** — Cliquez sur « Synchroniser les offres », choisissez vos sources, puis triez les résultats. **J / K** parcourent les fiches, **S** ajoute aux favoris, **X** masque, **B** exclut une entreprise et **C** ouvre le suivi.
5. **Atelier dossier** — Choisissez l’offre suivie, adaptez le CV, générez et relisez la lettre puis exportez les documents que vous souhaitez envoyer.
6. **Candidatures** — Après envoi, passez le dossier à « Postulée ». Mettez son statut à jour au fil des réponses et retrouvez ses pièces depuis le suivi.

## Configuration et services externes

**IA et recherche sémantique.** Pour une IA locale, chargez votre modèle dans Ollama ou LM Studio et renseignez son nom et son endpoint compatible OpenAI (par exemple `http://127.0.0.1:11434/v1` pour Ollama). Pour Gemini, OpenAI ou Anthropic, fournissez votre propre clé (BYOK). Le fournisseur reçoit les contenus nécessaires à la tâche et peut facturer les appels. Les images nécessitent un modèle multimodal. Les embeddings utilisent `intfloat/multilingual-e5-small` sur CPU, avec téléchargement initial dans `data/cache/`. Pour utiliser le classement lexical TF-IDF hors ligne, lancez Seek depuis PowerShell ainsi. L’analyse finale des critères et la rédaction demandent toujours un modèle conversationnel.

```powershell
$env:SEEK_TFIDF = "1"
.\start.bat
```

**Référentiel ROME.** Les 108 fiches embarquées permettent de démarrer. L’analyse peut compléter cet échantillon via l’archive Open Data de France Travail, indépendamment de l’habilitation à l’API des offres. La mise à jour manuelle et l’import JSON ou CSV sont disponibles dans Paramètres. Le CSV accepte notamment `code_rome`, `libelle`, `definition`, `acces_metier`, `appellations` et `competences`, avec une barre verticale entre éléments d’une liste. L’échantillon provient de France Travail, ROME 4.0, octobre 2026 (v62), sous Licence Ouverte. [Référentiel officiel](https://www.data.gouv.fr/datasets/repertoire-operationnel-des-metiers-et-des-emplois-rome)

**Domicile et trajets.** L’autocomplétion et la résolution de communes interrogent les services publics français d’adresse et de géographie. Le rayon filtre à vol d’oiseau. OSRM ou OpenRouteService (avec votre clé) reçoivent les coordonnées nécessaires à l’itinéraire routier. Les résultats sont mis en cache. En cas d’indisponibilité du routage, la distance à vol d’oiseau reste consultable.

| Source du Radar | Fonctionnement |
| --- | --- |
| France Travail (Web) | Chromium isolé consulte les annonces publiques sans clé. Seek espace les requêtes, reprend la pagination et réutilise les fiches déjà enregistrées. La modale propose par défaut 14 jours d’ancienneté et 80 nouvelles fiches. Le site couvre jusqu’à 100 km. Seek filtre au rayon exact et signale les couvertures partielles et les refus d’accès. |
| HelloWork, Indeed, LinkedIn | Seek appelle `python-jobspy` à la demande et vérifie l’état de la fiche publique et la possibilité de postuler. Les sites peuvent limiter l’accès. Une collecte partielle ne suffit pas à déclarer une annonce retirée. |
| API France Travail | L’API officielle est facultative et réservée aux applications habilitées. Renseignez vos identifiants dans Paramètres si votre organisme dispose de cet accès. [Conditions d’accès](https://www.data.gouv.fr/dataservices/api-offres-demploi) |
| Import et extension | Importez une URL, collez une annonce ou capturez la fiche ouverte dans le navigateur. Ces entrées rejoignent le même Radar. |

En fin de synchronisation, les offres publiées depuis plus de 60 jours sont supprimées, sauf les favoris et celles liées à une candidature. Les offres sans date exploitable sont conservées. « Nettoyer » vide le Radar après confirmation. Les offres liées à une candidature ou à un document restent accessibles depuis le dossier.

## Confidentialité, sauvegarde et tests

Les données résident dans `data/app.db`, les originaux dans `data/uploads/`, les exports dans `data/exports/` et les caches dans `data/cache/`. Les clés masquées à l’écran sont **stockées en clair dans SQLite**, y compris dans ses sauvegardes. Le serveur écoute sur la boucle locale. Le journal d’activité suit les opérations sans recopier les corps des requêtes ni les clés saisies dans Paramètres.

Pour sauvegarder la base en cours de session, utilisez le bouton de sauvegarde dans Paramètres. Pour conserver également les originaux et les PDF, fermez Seek, attendez l’arrêt du serveur et copiez tout le dossier `data/` dans un emplacement privé. Pour restaurer, Seek arrêté, mettez le dossier actuel de côté puis replacez la copie à son emplacement. Si vous ne disposez que de la sauvegarde SQLite, placez-la sous le nom `app.db` dans un dossier `data/` neuf. Les fichiers d’origine et PDF doivent être restaurés séparément.

Depuis le dossier Seek, après installation des dépendances et de Chromium, lancez la suite complète. Les tests utilisent des bases temporaires, des réponses IA simulées et Chromium pour les vérifications de rendu.

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

## Licence

Seek est distribué sous **Creative Commons Attribution – Pas d’Utilisation Commerciale 4.0 International (CC BY-NC 4.0)**. Vous pouvez utiliser, partager et adapter le projet à des fins non commerciales avec attribution, mention de la licence et indication des modifications. L’usage commercial est interdit par cette licence. Les données ROME conservent leur Licence Ouverte. [Texte intégral](license.txt)
