# Guide des fichiers d'ALERTE 3D

Ce guide justifie **chaque fichier versionné** du dépôt : à quoi il sert, et ce qui ne marcherait plus sans lui. Il est
écrit pour quelqu'un qui découvre le projet. Les fichiers produits par les runs (`data/runs/<id>.jsonl`, `data/etude/`,
`data/spark/`…) ne sont pas versionnés : ils sont régénérables et listés dans `.gitignore`.

**Règle suivie pour le nettoyage :** un fichier n'est gardé que s'il est lancé, importé, lu par un autre fichier ou
cité par la documentation comme seule source d'une information. Les doublons ont été supprimés (par exemple
`postgres/03_demo_pgadmin.sql`, copie de `03_demo.sql` sans les commandes psql ; pgAdmin lance `03_demo.sql` avec son
outil PSQL). La vérification se refait ainsi : pour chaque fichier de `git ls-files`, chercher son nom dans le reste du dépôt.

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

| fichier              | rôle                                                                                                                                                                                                                                                         | sans lui                                                              |
| -------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | --------------------------------------------------------------------- |
| **main.py**          | Le chef d'orchestre : lit les réglages (`.env`), crée le monde et les habitants, fait avancer l'horloge de 09:00 à 10:00, envoie bulletins et rumeur, ferme le pont, fait monter l'eau, livre les messages, détecte les habitants en danger, écrit chaque événement (JSONL, Kafka, PostgreSQL), reçoit les commandes de Godot. | pas de simulation                                                     |
| **agents.py**        | Un habitant (classe `Agent`) : croyances (risque, pont, refuge, danger), décision **par règles** (`rule_decide`) ou **avec un LLM** (`llm_decide`, prompt et vérification ; `decider_llm` : supervision OpenJev, escalade vers le LLM ou secours), application de l'action, départ, refuge, chemin, marche, réflexes face à l'eau (`REGLES_EAU`), enregistrement de scène. | pas d'habitants                                                       |
| **graphe.py**        | Le cycle de décision en **graphe LangGraph** : `observer → (regles) ou (se_souvenir → decider → croire) → agir`, avec repli sur les règles si le LLM répond mal.                                                                                                | pas d'orchestration de l'agent LLM                                   |
| **llm.py**           | Le client LLM : Ollama local, API compatible OpenAI (Groq…) ou OpenJev (`/v1/systemone`, superviseur : une probabilité par action), partage des habitants entre API (`LLM_REPARTITION`), réponse JSON, refus des sorties hors rôle, compte des appels, tokens et latences, bascule vers une autre API si l'une tombe.                                                                   | aucun appel au LLM                                                    |
| **profiles.py**      | Les 12 habitants de la fiche (A01 à A12) traduits en chiffres (seuil, confiance, préparation, mobilité, contacts), et la génération des voisins (N13…) et des foyers.                                                                                         | pas de population                                                    |
| **world.py**         | La géographie (relief, rivière, rues en graphe, plus court chemin, ponts, refuges) et la crue (niveau d'eau selon l'heure : lente, rapide, éclair).                                                                                                            | pas de quartier ni de crue                                            |
| **corpus.py**        | Les 29 documents fictifs du quartier, dont certains faux ou périmés exprès (`reliable=False`) : la base du RAG. Lisible dans [corpus.md](corpus.md).                                                                                                          | le RAG n'a rien à retrouver                                           |
| **rag.py**           | La recherche dans les documents quand PostgreSQL n'est pas là : TF-IDF, et embeddings Ollama en mode hybride.                                                                                                                                                  | pas de repli si la base tombe (`MEMOIRE=ram`)                        |
| **memoire_pg.py**    | La mémoire des habitants dans **PostgreSQL** : écrit souvenirs, messages et événements pendant le run, fait la recherche RAG dans la base.                                                                                                                    | pas de mémoire partagée ni collective                                 |
| **indicators.py**    | Les indicateurs de la fiche (à l'abri, délai de départ, contexte commun, convergence, exactitude, rumeurs relayées, exposés à l'eau). Le même fichier sert à la simulation et à la passerelle (copié dans son image).                                        | pas d'indicateurs d'émergence                                        |
| **narrateur.py**     | Le narrateur IA : suit les événements du run et, après un moment fort, fait redire le fait le plus important en une phrase par le LLM (garde-fou : aucun chiffre ni mot clé inventé, sinon phrase écrite sans LLM). Publie l'événement `narration`, rejoué sans LLM. Sans lui : pas de commentaire parlé dans Godot. |
| **eval_rag.py**      | Mesure la qualité du RAG (recall@3, MRR sur des questions étiquetées, rappel des souvenirs par le sens). Les chiffres de l'[architecture](architecture.md#3-les-choix-techniques--options-décision-mesures) en viennent.                                     | le choix du RAG hybride ne serait plus mesuré                         |
| **Dockerfile**, **requirements.txt** | Construction du conteneur `sim` (Python 3.12 et ses bibliothèques, versions figées).                                                                                                                                                          | le conteneur ne se construit pas                                      |

**Ce qui se passe pendant un tour de réflexion d'un habitant :**

1. `main.py` décide qu'il est temps de réfléchir (nouveau message, eau vue, ou toutes les `THINK_EVERY` minutes).
2. `graphe.py` → **observer** : il lit les messages arrivés.
3. Habitant à règles → **regles** (`agents.py`, `rule_decide`) : calcule le risque, compare au seuil.
   Habitant LLM → **se_souvenir** (RAG dans PostgreSQL) → **decider** (`llm.py`) → **croire** (met à jour ses croyances).
4. **agir** : écrit l'événement `agent.think` (action + justification) et applique l'action.

## 2. `gateway/` : la passerelle

| fichier                      | rôle                                                                                                                                                                                                                     | sans lui                                  |
| ---------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ----------------------------------------- |
| **main.py**                  | Lit Kafka et renvoie chaque événement à Godot par WebSocket (`ws://127.0.0.1:8765`) ; transmet les commandes de Godot à la simulation ; rejette dans `alerte.dlq` ce qui ne respecte pas le contrat ; recalcule les indicateurs en direct ; donne sa voix au narrateur (Piper, voix « siwis », téléchargée à la construction de l'image) ; garde `run.start` à part pour qu'un client arrivé en retard (Godot, page Villageois) reçoive la liste des habitants. | Godot ne reçoit rien et ne commande rien |
| **Dockerfile**, **requirements.txt** | Conteneur de la passerelle.                                                                                                                                                                                       | le conteneur ne se construit pas          |

## 3. `godot/` : la scène 3D

Godot **ne décide rien** : il montre ce que la simulation publie.

| fichier                              | rôle                                                                                                                                                                         | sans lui                                     |
| ------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------- |
| **project.godot**, **main.tscn**     | Le projet et la scène principale (F5 pour lancer).                                                                                                                            | Godot n'ouvre pas le projet                  |
| **main.gd**                          | Le client : connexion à la passerelle, habitants et eau qui bougent, panneaux (indicateurs, journal, graphiques), caméra (suivi, première personne, ciné), touches de commande (dont H villageois, L résultats, Y comparer) ; un habitant qui s'abrite marche d'abord jusqu'à la porte la plus proche. | rien ne s'affiche                            |
| **world_builder.gd**                 | Construit le quartier à partir de `run.start` (relief, rivière, rues, ponts, maisons avec allée et porte, refuges, arbres), sans modèle 3D externe ; connaît les murs (`push_out`, `nearest_door`) pour que personne ne les traverse.                                               | pas de décor                                 |
| **agent_view.gd**                    | Un habitant à l'écran : personnage, couleur selon son état, bulle de pensée des agents LLM, éclaboussures.                                                                    | pas d'habitants visibles                     |
| shaders/**water**.gdshader           | L'eau de crue animée, qui monte avec le niveau envoyé.                                                                                                                         | pas d'eau visible                            |
| shaders/**terrain**.gdshader         | Le sol (herbe, terre, vase), plus sombre quand il est mouillé.                                                                                                                 | sol uni, on ne voit pas où l'eau est passée |
| shaders/**soil**.gdshader            | La tranche du diorama (couches de terre et de roche).                                                                                                                          | bords de la maquette vides                   |
| shaders/**foliage**.gdshader         | Les feuillages qui bougent avec le vent.                                                                                                                                       | arbres figés                                 |
| *.gd.uid, *.gdshader.uid             | Identifiants créés par Godot 4.4+ ; `main.tscn` et les scripts retrouvent leurs fichiers par ces identifiants.                                                                | Godot recrée d'autres identifiants et casse les liens |

## 4. `admin/` et `analyse/` : les pages web

| fichier                | rôle                                                                                                                                                                                  | sans lui                                       |
| ---------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------- |
| **admin/index.html**   | Gestion des villageois (touche **H** dans Godot) : modifier un habitant, en ajouter en lot, changer les réglages, puis relancer. Choix enregistrés dans `data/villageois.json`.        | il faut éditer `.env` à la main               |
| **analyse/index.html** | Analyse des runs dans le navigateur (`scripts/analyse.bat`) : bilan, rejeu sur la carte, suivi de chaque habitant, comparaison des paramètres. Rien n'est envoyé sur Internet.        | pas d'analyse visuelle sans installer Python |

## 5. `tools/` : les scripts d'outillage (lancés à la main)

| fichier                  | rôle                                                                                                                                                                                              | commande                                                      |
| ------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------- |
| **rejouer_3d.py**        | Rejoue un run enregistré dans Godot à la place de la passerelle, sans Docker ni LLM, avec explications (`--explications`) ou par les yeux d'un habitant (`--suivre`), et peut filmer (`--film`). | `scripts/scene.bat`                                           |
| **resultats.py**         | Page HTML des résultats d'un run : sort final de chaque habitant et pourquoi, décisions et justifications, souvenirs du RAG, messages, indicateurs, statistiques des LLM. Se met à jour pendant le run (bouton Résultats, touche L de Godot). Modèle de page : `resultats_modele.html`. | `python tools/resultats.py <run_id>` |
| **comparer.py**          | Page HTML qui compare les runs de `data/runs` : on coche ceux à comparer, côte à côte (refuge, victimes, dégâts, contexte commun, tokens, latence). Bouton Comparer, touche Y de Godot. Modèle de page : `comparer_modele.html`. | `python tools/comparer.py` |
| **suivi.py**             | Utilisé par `rejouer_3d.py --suivre` : écrit l'explication de chaque décision de l'habitant suivi et interpole ses positions pour la vue à la première personne.                                 | (importé)                                                     |
| **expliquer_scene.py**   | Raconte les décisions d'un habitant suivi avec `SCENE` : ce qu'il savait, pourquoi cette action, pourquoi pas les autres. Ses libellés sont réutilisés par `suivi.py`. Voir [scene.md](scene.md). | `python tools/expliquer_scene.py data/runs/<run>.jsonl A04`   |
| **verifier_causes.py**   | Teste les causes d'une décision en changeant une seule chose à la fois (prompt du LLM ou profil). A produit `data/runs/scene_rumeur_tests_A06.json`.                                              | `python tools/verifier_causes.py llm`                         |
| **analyse_runs.py**      | Tableau comparatif des runs (une ligne par run, puis moyenne par configuration).                                                                                                                   | `python tools/analyse_runs.py data/runs`                      |
| **etude_parametres.py**  | Lance les lots de runs de l'étude des paramètres, puis écrit [analyse_parametres.md](analyse_parametres.md) ; `presque` et `presque_llm` : situations presque identiques, avec règles puis avec LLM (rapport, 6.6 et 6.7).                                                         | `python tools/etude_parametres.py run` puis `rapport`         |
| **documenter_code.py**   | Vérifie, à chaque push (CI), que chaque fonction du code a son explication (docstring Python, commentaire `##` Godot, `--` SQL). Peut aussi écrire une explication complète du code en local, non versionnée. | `python tools/documenter_code.py --verifier` |
| **exporter_corpus.py**   | Écrit [corpus.md](corpus.md) à partir de `sim/corpus.py` et `sim/profiles.py`.                                                                                                                     | `python tools/exporter_corpus.py`                             |
| **fake_ollama.py**       | Un **faux** LLM qui imite Ollama (réponses simples, parfois mauvaises exprès) : teste la chaîne sans GPU, en CI et avec `lancer.bat faux`. Jamais présenté comme un résultat de LLM.            | `lancer.bat faux`                                             |
| **Dockerfile.fake**      | Conteneur du faux LLM (utilisé par `docker/faux.yml`).                                                                                                                                             |                                                               |

## 6. `spark/` : le big data

| fichier              | rôle                                                                                                                                                                         | sans lui                       |
| -------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------ |
| **analyse_spark.py** | Analyse **en lot** de tous les runs : JSONL (bronze) → Parquet (argent) → tables d'analyse et rapport (or). `scripts/spark.bat batch`.                                     | pas d'analyse de masse         |
| **flux_spark.py**    | Analyse **en direct** du flux Kafka : totaux par fenêtre de temps (départs, arrivées, victimes, décisions LLM…). `scripts/spark.bat flux`.                                   | pas d'agrégats en streaming    |
| **commun.py**        | Ce que les deux jobs partagent : la session Spark et le schéma des événements (évite de le dupliquer).                                                                        | code dupliqué dans deux jobs   |

## 7. `postgres/` : la mémoire dans la base de données

À exécuter dans l'ordre avec psql (`scripts/postgres.bat`), ou avec l'outil PSQL de pgAdmin (port 5440, mot de passe `alerte`).

| fichier                       | rôle                                                                                                                                                                       |
| ----------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **01_schema.sql**             | Crée les tables (souvenirs, messages, événements, documents…), les déclencheurs et les fonctions du RAG. Trois niveaux de mémoire : individuelle, partagée, collective. Aussi utilisé par la simulation pour créer la base. |
| **02_charger.sql**            | Charge un run (fichier JSONL) dans la base, en SQL pur.                                                                                                                     |
| **03_demo.sql**               | Démo des trois mémoires en 11 étapes, paramétrable (`run`, `agent`, `msg`) : run d'exemple à 12 habitants par défaut, ou scène à 100 (`1d362120`).                         |
| **04_demo_relation.sql**      | Suit une seule information (« le pont est fermé ») d'une mémoire à l'autre.                                                                                                |
| **05_demo_optimisation.sql**  | Optimiser la mémoire : fusionner, oublier, résumer, indexer.                                                                                                               |
| **06_demo_rag_langgraph.sql** | Le RAG et le graphe LangGraph vus depuis la base.                                                                                                                           |
| **07_demo_embeddings.sql**    | Les embeddings (pgvector) : retrouver un souvenir par son sens.                                                                                                             |

Chaque démo montre un point différent de la mémoire ; détails dans [memoire_postgresql.md](memoire_postgresql.md).

## 8. `tests/` : les tests automatiques

Lancement : `python -m pytest` à la racine du projet (aussi à chaque push, par la CI).

| fichier                      | ce qu'il vérifie                                                                                                                                                  |
| ---------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **test_unitaires.py**        | Les briques une par une : crue, rues, indicateurs, profils, RAG, garde-fous du LLM, réflexes face à l'eau, contrat d'événements.                                   |
| **test_reproductibilite.py** | Même graine → **exactement** les mêmes événements, comparés aux empreintes. Si on change le comportement sans le vouloir, ce test casse.                          |
| **empreintes.json**          | Les empreintes de référence de ce test (à régénérer avec `MAJ_EMPREINTES=1` après un changement **voulu**).                                                         |
| **test_narrateur.py**        | Le narrateur : phrase sans LLM fidèle aux faits, rythme (au plus une fois toutes les 2 min simulées et 20 s réelles), et refus d'une phrase du LLM qui invente un chiffre. |
| **test_chaine_llm.py**       | Le chemin LLM complet avec le faux LLM : le graphe, le secours par les règles, le run jusqu'au bout.                                                               |
| **test_spark.py**            | Les jobs Spark retrouvent le même bilan que la simulation. (Échoue sous Windows sans `winutils` Hadoop : problème d'installation, pas du code ; passe en CI.)    |
| **conftest.py**              | Permet aux tests d'importer les fichiers de `sim/`.                                                                                                               |

## 9. Les scripts de lancement

| fichier                  | rôle                                                                                                                                                                                       |
| ------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **lancer.bat**           | Lance tout sous Windows (Kafka, Ollama, PostgreSQL, simulation, passerelle). Options : `gpu`, `demo` (×5), `api` (API distantes), `faux` (faux LLM).                                       |
| **lancer.sh**            | Le même pour Mac et Linux (le projet doit tourner sur une autre machine).                                                                                                                  |
| **scripts/scene.bat**    | Rejoue une scène enregistrée dans Godot, avec ses explications, sans Docker ni LLM : 100 habitants (défaut), `30`, ou `agent A06` ([scènes](scenes/scene_rumeur_100.md)).               |
| **scripts/analyse.bat**  | Ouvre `analyse/index.html` dans le navigateur.                                                                                                                                              |
| **scripts/postgres.bat** | Démarre la base, charge les deux runs de démo versionnés (12 et 100 habitants), ouvre psql (`reset` pour tout recréer).                                                                    |
| **scripts/spark.bat**    | `batch` ou `flux` : les deux jobs Spark, dans Docker (évite l'installation de Hadoop sous Windows).                                                                                       |

## 10. Configuration

| fichier                                  | rôle                                                                                                                                                       |
| ---------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **.env.exemple**                         | Tous les réglages par défaut (habitants, modèles, mode, scénario, crue, `REGLES_EAU`…), commentés. Versionné.                                              |
| **.env** (non versionné)                 | **Vos** réglages : remplace les valeurs de `.env.exemple`, contient les clés d'API. Jamais envoyé sur GitHub.                                            |
| **docker-compose.yml**                   | Les conteneurs : kafka, ollama, postgres, sim, gateway (et `replay`, Spark en option).                                                                     |
| docker/**gpu**.yml                       | Variante : Ollama sur la carte NVIDIA (`lancer.bat gpu`).                                                                                                  |
| docker/**api**.yml                       | Variante : sans Ollama, API distantes seulement (`lancer.bat api`).                                                                                        |
| docker/**faux**.yml                      | Variante : faux LLM à la place d'Ollama (`lancer.bat faux`).                                                                                               |
| docker/**demo**.yml                      | Variante : temps accéléré ×5 pour la démo (`lancer.bat demo`, avec `gpu.yml`).                                                                             |
| **pyproject.toml**                       | Réglages de pytest et de ruff (règles d'analyse, complexité maximale).                                                                                     |
| **requirements-dev.txt**                 | Ce qu'il faut installer pour les tests et les outils hors Docker.                                                                                          |
| **.github/workflows/qualite.yml**        | Intégration continue : à chaque push, ruff puis tous les tests.                                                                                            |
| **.gitignore**                           | Ce que git ignore : secrets (`.env`), runs lourds régénérables, caches.                                                                                    |
| **.gitattributes**                       | Fins de ligne imposées (`.bat` en CRLF, `.sh` en LF) : sans lui, les scripts cassent sur l'autre système.                                                   |

## 11. `data/runs/` : les runs versionnés

Chaque run écrit `data/runs/<run_id>.jsonl` (un événement par ligne). Seuls les fichiers nécessaires à une démo, un test
ou un résultat du rapport sont versionnés ; les autres runs restent en local (trop lourds, régénérables).

| fichier                                  | pourquoi il est versionné                                                                                                    |
| ---------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------- |
| **exemple_regles_pont_ferme.jsonl**      | Run à 12 habitants, 100 % règles (`7086a147`) : démo PostgreSQL par défaut et données des tests.                             |
| **scene_rumeur.jsonl**                   | Scène à 30 habitants avec de vrais LLM ([scene_rumeur.md](scenes/scene_rumeur.md)) : rejeu `scripts/scene.bat 30` et `agent`. |
| **scene_rumeur_explications.json**       | Les textes de la vue générale expliquée de cette scène (lus par `rejouer_3d.py --explications`).                             |
| **scene_rumeur_tests_A06.json**          | Les résultats des tests de causes sur Adam (`verifier_causes.py`), affichés pendant `scripts/scene.bat agent A06`.          |
| **scene_rumeur_100.jsonl**               | Scène à 100 habitants dont 20 LLM (`1d362120`, [scene_rumeur_100.md](scenes/scene_rumeur_100.md)) : rejeu par défaut et démo PostgreSQL à 100. |
| **scene_rumeur_100_explications.json**   | Les textes de la vue générale expliquée de la scène à 100.                                                                   |

Non versionnés, mais produits en local : `data/etude/` (lots de l'étude des paramètres), `data/spark/` (sorties Spark),
`data/villageois.json` (réglages de la page admin), `data/rag_eval*.md` (sorties de `eval_rag.py`).

## 12. La documentation

| fichier                                 | sujet                                                                                                           |
| --------------------------------------- | --------------------------------------------------------------------------------------------------------------- |
| **README.md**                           | Point d'entrée : lien de la vidéo, livrables, installation, lancement, réglages, rejeu.                       |
| docs/**rapport_technique.md**           | Le rapport : question, architecture, choix, agents, indicateurs, résultats, limites.                           |
| docs/**architecture.md**                | Le schéma et les choix techniques justifiés (options, décision, mesures), correspondance avec les exigences. |
| docs/**uml.md**                         | Les diagrammes UML, un ou deux par technologie (déploiement, composants, classes, états, séquences, activités). |
| docs/**evenements.md**                  | Le contrat de tous les événements (topics, champs, sens).                                                      |
| docs/**corpus.md**                      | Le monde fictif : documents, habitants, événements scénarisés (généré par `exporter_corpus.py`).              |
| docs/**analyse_parametres.md**          | L'étude des paramètres (105 runs à règles), avec la baseline à 12 habitants en annexe.                         |
| docs/**scene.md**                       | La méthode : enregistrer une scène et expliquer chaque décision d'un habitant.                                 |
| docs/scenes/**scene_rumeur.md**         | Résultats de la scène à 30 habitants (Adam, Inès, Maya ; tests de causes).                                     |
| docs/scenes/**scene_rumeur_100.md**     | Protocole et résultats de la scène à 100 habitants.                                                            |
| docs/**bilan_problemes.md**             | Problèmes rencontrés sur l'ensemble des runs, corrections et ce qui reste ouvert.                              |
| docs/**memoire_postgresql.md**          | La mémoire et le RAG dans PostgreSQL, et la démo SQL.                                                          |
| docs/**spark.md**                       | Spark en lot et en direct.                                                                                      |
| docs/**genie_logiciel.md**              | Démarche de génie logiciel : patrons, tests, CI, reproductibilité.                                              |
| docs/**guide_des_fichiers.md**          | Ce guide.                                                                                                       |
