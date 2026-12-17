# Guide des fichiers d'ALERTE 3D

Ce guide explique le rôle de chaque dossier, de chaque fichier et de chaque script du projet, et comment ils
s'enchaînent. Il est écrit pour quelqu'un qui découvre le projet.

## Vue d'ensemble : qui parle à qui

```
                      ┌────────── Docker (docker-compose.yml) ──────────┐
 Ollama ou API LLM ◄──┤ sim/  (la simulation : habitants, crue, rues)    │
 (le « cerveau »)     │   │ écrit chaque événement                      │
                      │   ├──► data/runs/<run>.jsonl   (fichier)         │
 PostgreSQL ◄─────────┤   ├──► Kafka (topic alerte.events)               │
 (mémoire, RAG)       │   │        │                                     │
                      │   │        ▼                                     │
                      │   │   gateway/  ──── WebSocket ──────────────────┼──► godot/  (la scène 3D)
                      │   │   (indicateurs)  ◄── commandes ──────────────┼─── (alerte, rumeur, pause…)
                      └──────────────────────────────────────────────────┘
 Après le run :  analyse/index.html, tools/*.py, spark/*.py, postgres/*.sql  lisent les fichiers JSONL.
```

Le principe : **la simulation (sim/) décide tout**. Elle écrit chaque chose qui se passe sous forme d'un
**événement** JSON (une ligne par événement, contrat dans [evenements.md](evenements.md)). Tout le reste (Godot,
passerelle, analyse, Spark, PostgreSQL) ne fait que **lire** ces événements.

---

## 1. `sim/` : la simulation (le cœur du projet)

C'est le seul endroit où les habitants pensent et agissent. Le code tourne dans le conteneur `sim`.

| fichier                      | rôle                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| ---------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **main.py**            | Le chef d'orchestre. Lit les réglages (`.env`), crée le monde et les habitants, fait avancer l'horloge simulée de 09:00 à 10:00, envoie les bulletins de la mairie, la rumeur, ferme le pont, fait monter l'eau, livre les messages, déplace les marcheurs, écrit chaque événement (fichier JSONL, Kafka, PostgreSQL) et reçoit les commandes venues de Godot.                                                                           |
| **agents.py**          | Un habitant (classe `Agent`). Ce qu'il croit (risque, pont, refuge, danger), comment il décide **par règles** (`rule_decide`) ou **avec un LLM** (`llm_decide`, qui construit le prompt et vérifie la réponse), comment il applique son action (`apply`), prépare son départ, choisit son refuge et son chemin, marche, fait demi-tour. Contient aussi l'enregistrement de scène (`rule_explain`, `scene_snapshot`). |
| **graphe.py**          | Le cycle de décision en **graphe LangGraph** : `observer → (regles) ou (se_souvenir → decider → croire) → agir`. Si le LLM répond mal, le graphe repasse par `regles` (secours).                                                                                                                                                                                                                                                    |
| **llm.py**             | Le client LLM. Envoie le prompt à Ollama (local) ou à une API compatible OpenAI (Groq…), reçoit un JSON, refuse les réponses hors rôle (« en tant qu'IA… »), compte les appels, tokens et latences. Choisit l'API la moins chargée et passe à la suivante si l'une tombe.                                                                                                                                                                |
| **profiles.py**        | Les 12 habitants de la fiche (A01 à A12) avec leur personnalité traduite en chiffres : seuil de risque pour partir, confirmations exigées, confiance dans la mairie et les voisins, temps de préparation, mobilité, contacts. Génère les voisins supplémentaires (N13…) et les foyers.                                                                                                                                                     |
| **world.py**           | La géographie : relief, rivière, rues (graphe de nœuds et d'arêtes, calcul du plus court chemin), Pont Central et Passage des Hauteurs, refuges et leurs places, et la crue (niveau d'eau selon l'heure, pour une crue lente, rapide ou éclair).                                                                                                                                                                                               |
| **corpus.py**          | Les 28 documents fictifs du quartier (mairie, plan, retours de la crue de 2019, messages anciens). Certains sont faux ou périmés exprès (`reliable=False`). C'est la base du RAG. Lisible dans [corpus.md](corpus.md).                                                                                                                                                                                                                          |
| **rag.py**             | La recherche dans les documents quand PostgreSQL n'est pas là : recherche par mots (TF-IDF), et par sens (embeddings Ollama) en mode hybride.                                                                                                                                                                                                                                                                                                      |
| **memoire_pg.py**      | La mémoire des habitants dans **PostgreSQL** : écrit souvenirs, messages, événements pendant le run, et fait la recherche RAG dans la base (souvenirs, documents, groupe du quartier). Si la base ne répond pas, on revient à `rag.py` en mémoire vive.                                                                                                                                                                              |
| **indicators.py**      | Calcule les indicateurs de la fiche à partir des événements : à l'abri, délai de départ, contexte commun, convergence, exactitude, rumeurs relayées… Le même fichier sert à la simulation et à la passerelle.                                                                                                                                                                                                                            |
| **eval_rag.py**        | Évalue la qualité du RAG : un banc de questions dont on connaît les bonnes réponses (recall@3, MRR), ce que les agents ont réellement retrouvé dans les runs, et le rappel des souvenirs par le sens.                                                                                                                                                                                                                                         |
| Dockerfile, requirements.txt | Construction du conteneur `sim` (Python 3.12 et ses bibliothèques).                                                                                                                                                                                                                                                                                                                                                                              |

**Ce qui se passe pendant un tour de réflexion d'un habitant :**

1. `main.py` décide qu'il est temps de réfléchir (nouveau message, eau vue, ou toutes les `THINK_EVERY` minutes).
2. `graphe.py` → **observer** : il lit les messages arrivés.
3. Habitant à règles → **regles** (`agents.py`, `rule_decide`) : calcule le risque, compare au seuil.
   Habitant LLM → **se_souvenir** (RAG dans PostgreSQL) → **decider** (`llm.py`) → **croire** (met à jour ses croyances).
4. **agir** : écrit l'événement `agent.think` (action + justification) et applique l'action.

## 2. `gateway/` : la passerelle

| fichier                      | rôle                                                                                                                                                                                                                                                                                                                    |
| ---------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **main.py**            | Lit Kafka et renvoie chaque événement à Godot par WebSocket (`ws://127.0.0.1:8765`). Dans l'autre sens, transmet les commandes de Godot (alerte, rumeur, pause…) à la simulation. Vérifie que chaque événement respecte le contrat (sinon il part dans `alerte.dlq`) et recalcule les indicateurs en direct. |
| Dockerfile, requirements.txt | Conteneur de la passerelle.                                                                                                                                                                                                                                                                                              |

## 3. `godot/` : la scène 3D

Godot **ne décide rien** : il montre ce que la simulation publie.

| fichier                                      | rôle                                                                                                                                                                                                                   |
| -------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **project.godot**, **main.tscn** | Le projet et la scène principale à ouvrir dans Godot (F5 pour lancer).                                                                                                                                                |
| **main.gd**                            | Le client : se connecte à la passerelle, reçoit les événements, fait bouger les habitants et l'eau, affiche les panneaux (indicateurs, journal, graphiques), la caméra, et les boutons qui envoient des commandes. |
| **world_builder.gd**                   | Construit le quartier à partir de `run.start` : relief, rivière, rues, ponts, maisons, école, gymnase, arbres. Tout est généré par le code, sans modèle 3D externe.                                            |
| **agent_view.gd**                      | Un habitant à l'écran : personnage en voxels, couleur selon son état (chez soi, se prépare, en route, au refuge…), bulle de pensée pour les agents LLM, éclaboussures dans l'eau.                                |
| shaders/**water**                      | L'eau de crue animée, qui monte avec le niveau envoyé par la simulation.                                                                                                                                              |
| shaders/**terrain**                    | Le sol (herbe, terre, vase), plus sombre quand il est mouillé.                                                                                                                                                         |
| shaders/**soil**                       | La tranche du diorama (couches de terre et de roche).                                                                                                                                                                   |
| shaders/**foliage**                    | Les feuillages qui bougent avec le vent.                                                                                                                                                                                |
| *.uid                                        | Identifiants internes créés par Godot (ne pas modifier).                                                                                                                                                              |

## 4. `admin/` et `analyse/` : les pages web

| fichier                      | rôle                                                                                                                                                                                                                                    |
| ---------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **admin/index.html**   | Page de gestion des villageois : modifier un habitant (seuil, confiance, moteur règles ou LLM…), en ajouter en lot, changer les réglages, puis relancer. Les choix sont enregistrés dans `data/villageois.json`.                   |
| **analyse/index.html** | Application d'analyse des runs, dans le navigateur : bilan d'un run, rejeu sur la carte, suivi complet de chaque habitant, comparaison des paramètres. On y charge les fichiers `data/runs/*.jsonl`. Rien n'est envoyé sur Internet. |

## 5. `tools/` : les scripts d'outillage (lancés à la main)

| fichier                                     | rôle                                                                                                                                                                                                                                                                                                                | commande                                                      |
| ------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------- |
| **expliquer_scene.py**                | Raconte les décisions d'un habitant suivi avec `SCENE` : ce qu'il savait, pourquoi cette action, pourquoi pas les autres, ce que les règles auraient fait à la place du LLM. Voir [scene.md](scene.md).                                                                                                          | `python tools/expliquer_scene.py data/runs/<run>.jsonl A04` |
| **verifier_causes.py**                | Teste les causes d'une décision en changeant une chose à la fois (prompt du LLM, ou profil d'un habitant à règles).                                                                                                                                                                                              | `python tools/verifier_causes.py llm`                       |
| **rejouer_3d.py**, **suivi.py** | Rejouent un run dans Godot : par les yeux d'un habitant (`--suivre`) ou en vue générale expliquée (`--explications`). `--film` enregistre une vidéo, et `--avance 09:14` accélère le film jusqu'à cette heure. `--lecture 3` laisse les explications du film trois fois plus longtemps à l'écran. | `scripts/scene.bat`                                         |
| **analyse_runs.py**                   | Tableau comparatif des runs (une ligne par run, puis moyenne par configuration).                                                                                                                                                                                                                                     | `python tools/analyse_runs.py data/runs`                    |
| **etude_parametres.py**               | Lance des lots de runs avec des paramètres différents (vitesse de crue, heure de l'alerte…) puis écrit le rapport.                                                                                                                                                                                               | `python tools/etude_parametres.py run` puis `rapport`     |
| **exporter_corpus.py**                | Écrit [corpus.md](corpus.md) à partir de `sim/corpus.py` et `sim/profiles.py` (à relancer si le corpus change).                                                                                                                                                                                                | `python tools/exporter_corpus.py`                           |
| **fake_ollama.py**                    | Un **faux** LLM qui imite Ollama avec des réponses simples (et parfois mauvaises exprès). Sert à tester la chaîne sans GPU. Ses résultats ne doivent jamais être présentés comme ceux d'un LLM.                                                                                                        | `lancer.bat faux`                                           |
| Dockerfile.fake                             | Conteneur du faux LLM.                                                                                                                                                                                                                                                                                               |                                                               |

## 6. `spark/` : le big data

| fichier                    | rôle                                                                                                                                                                                                        |
| -------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **analyse_spark.py** | Analyse **en lot** de tous les runs avec Spark : lit les JSONL (bronze), les range en Parquet (argent), produit les tables d'analyse et un rapport (or). Lancement : `scripts/spark.bat batch`.      |
| **flux_spark.py**    | Analyse **en direct** : lit le flux Kafka pendant la simulation et calcule des totaux par fenêtre de temps (départs, arrivées, victimes, décisions LLM…). Lancement : `scripts/spark.bat flux`. |
| **commun.py**        | Ce que les deux partagent : la session Spark et le format des événements.                                                                                                                                  |

## 7. `postgres/` : la mémoire dans la base de données

À exécuter dans l'ordre, avec psql ou pgAdmin (port 5440, mot de passe `alerte`).

| fichier                                               | rôle                                                                                                                                                                                                   |
| ----------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **01_schema.sql**                               | Crée les tables (souvenirs, messages, événements, documents…) et les fonctions du RAG. Trois niveaux de mémoire : individuelle (souvenirs), partagée (messages), collective (groupe du quartier). |
| **02_charger.sql**                              | Charge un run (fichier JSONL) dans la base.                                                                                                                                                             |
| **03_demo.sql** / **03_demo_pgadmin.sql** | Démo des trois mémoires (version psql et version pgAdmin).                                                                                                                                            |
| **04_demo_relation.sql**                        | Suit une seule information (« le pont est fermé ») d'une mémoire à l'autre.                                                                                                                        |
| **05_demo_optimisation.sql**                    | Optimiser la mémoire : fusionner, oublier, résumer, indexer.                                                                                                                                          |
| **06_demo_rag_langgraph.sql**                   | Le RAG et le graphe LangGraph vus depuis la base.                                                                                                                                                       |
| **07_demo_embeddings.sql**                      | Les embeddings (pgvector) : retrouver un souvenir par son sens.                                                                                                                                         |

## 8. `tests/` : les tests automatiques

Lancement : `python -m pytest` à la racine du projet.

| fichier                            | ce qu'il vérifie                                                                                                                                                            |
| ---------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **test_unitaires.py**        | Les briques une par une : crue, rues, indicateurs, profils, RAG, garde-fous du LLM, contrat d'événements.                                                                  |
| **test_reproductibilite.py** | Même graine → **exactement** les mêmes événements (comparés aux empreintes de `empreintes.json`). Si on change le comportement sans le vouloir, ce test casse. |
| **test_chaine_llm.py**       | Le chemin LLM complet avec le faux LLM : le graphe, le secours par les règles, le run jusqu'au bout.                                                                        |
| **test_spark.py**            | Les jobs Spark retrouvent le même bilan que la simulation. (Échoue sous Windows sans `winutils` Hadoop : problème d'installation, pas du code.)                         |
| conftest.py                        | Permet aux tests d'importer les fichiers de `sim/`.                                                                                                                        |

## 9. Les scripts de lancement

| fichier                        | rôle                                                                                                                                                                                                                                    |
| ------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **lancer.bat** (racine)  | Lance tout (Kafka, Ollama, PostgreSQL, simulation, passerelle). Options : `gpu` (carte NVIDIA), `demo` (temps accéléré ×5), `api` (API distantes, sans Ollama), `faux` (faux LLM de test).                                   |
| **lancer.sh** (racine)   | Équivalent de `lancer.bat` pour Mac et Linux, avec les mêmes options.                                                                                                                                                                |
| **scripts/scene.bat**    | Rejoue une scène enregistrée dans Godot, avec ses explications, sans Docker ni LLM : scène à 100 habitants (par défaut), `30` pour la scène à 30, `agent A06` pour suivre un habitant ([scènes](scenes/scene_rumeur_100.md)). |
| **scripts/analyse.bat**  | Ouvre `analyse/index.html` dans le navigateur.                                                                                                                                                                                         |
| **scripts/postgres.bat** | Démarre la base, charge les runs de démo, ouvre psql (`reset` pour tout recréer).                                                                                                                                                   |
| **scripts/spark.bat**    | `batch` ou `flux` : les deux jobs Spark.                                                                                                                                                                                             |

## 10. Configuration

| fichier                                                  | rôle                                                                                                                                                                            |
| -------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **.env.exemple**                                   | Tous les réglages par défaut (nombre d'habitants, modèles, scénario, vitesse, `SCENE`…), commentés. Versionné.                                                          |
| **.env**                                           | **Vos** réglages : remplace les valeurs de `.env.exemple`, contient les clés d'API. Jamais envoyé sur GitHub. Docker ne le relit qu'au (re)démarrage d'un conteneur. |
| **docker-compose.yml**                             | Décrit les conteneurs : kafka, ollama, postgres, sim, gateway (et `replay`, Spark en option).                                                                                 |
| docker/**gpu**.yml                                 | Variante : Ollama sur la carte NVIDIA.                                                                                                                                           |
| docker/**api**.yml                                 | Variante : sans Ollama, API distantes seulement.                                                                                                                                 |
| docker/**faux**.yml                                | Variante : faux LLM à la place d'Ollama.                                                                                                                                        |
| docker/**demo**.yml                                | Variante : temps accéléré ×5 pour la démo (avec `gpu.yml`).                                                                                                               |
| **pyproject.toml**, **requirements-dev.txt** | Réglages et outils de qualité (pytest, ruff, radon).                                                                                                                           |
| **.github/workflows/qualite.yml**                  | Intégration continue : à chaque push sur GitHub, analyse du code et tests.                                                                                                     |
| .gitignore, .gitattributes                               | Ce que git ignore (runs, `.env`…) et les fins de ligne.                                                                                                                       |

## 11. `data/` : ce que produisent les runs (pas du code)

| dossier               | contenu                                                                                                                                                                                                                                                                                                                                                                                               |
| --------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **data/runs/**  | Un fichier `<run_id>.jsonl` par run : tous les événements, un par ligne. C'est la donnée de base de toutes les analyses. Trois runs sont versionnés : `exemple_regles_pont_ferme.jsonl` (démos et tests), `scene_rumeur.jsonl` et `scene_rumeur_100.jsonl` (les scènes avec de vrais LLM, avec leurs fichiers d'explications `*_explications.json` et de tests `*_tests_A06.json`). |
| **data/etude/** | Les lots de runs de l'étude des paramètres, un sous-dossier par configuration (ex. `crue_eclair__alerte_09h10/`).                                                                                                                                                                                                                                                                                 |
| data/spark/           | Les sorties de Spark (Parquet, rapport).                                                                                                                                                                                                                                                                                                                                                              |
| data/villageois.json  | Les réglages enregistrés par la page de gestion (admin).                                                                                                                                                                                                                                                                                                                                            |

## 12. `docs/` : la documentation

| fichier               | sujet                                                                                              |
| --------------------- | -------------------------------------------------------------------------------------------------- |
| rapport_technique.md  | Le rapport : question, architecture, choix, agents, indicateurs, résultats, limites               |
| architecture.md       | Le schéma, les choix techniques justifiés (options, décision, mesures), les agents, le stockage |
| evenements.md         | Le contrat de tous les événements (topics, champs, sens)                                         |
| corpus.md             | Le monde fictif : documents, habitants, événements scénarisés (généré)                      |
| analyse_parametres.md | L'étude des paramètres, avec en annexe la première baseline à 12 habitants                     |
| scene.md, scenes/     | Enregistrer et expliquer une scène ; les scènes de la rumeur à 30 et à 100 habitants           |
| memoire_postgresql.md | La mémoire et le RAG dans PostgreSQL                                                              |
| spark.md              | Spark en lot et en direct                                                                          |
| genie_logiciel.md     | Tests, qualité, intégration continue                                                             |
| bilan_problemes.md    | Problèmes rencontrés, corrections et limites                                                     |
| guide_des_fichiers.md | Ce guide                                                                                           |
