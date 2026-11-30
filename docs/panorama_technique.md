# ALERTE 3D : panorama technique

Ce document présente le projet sous sept angles : architecture, analyse de données, visualisation, IA agentique,
déploiement de l'IA, pipelines et big data. Pour chaque angle, il dit ce qui est fait, où le trouver dans le code, et
quelles sont les limites. Les détails sont dans les autres documents de [docs/](.).

**Le projet en une phrase** : pendant une crue, un quartier d'habitants simulés (12 dans la fiche, jusqu'à plusieurs
centaines) doit décider sans chef s'il faut partir, quand, par où et vers quel refuge. Certains habitants raisonnent
avec un modèle de langage (LLM), les autres suivent des règles. Une rumeur fausse circule. On mesure si le groupe
converge vers la bonne décision.

---

## 1. Architecture

### Vue d'ensemble

```
 Ollama (LLM) ◄─HTTP─► sim (Python) ──► Kafka alerte.events ──┬──► gateway ──WebSocket──► Godot 3D
                        │    ▲                                 │      │   ▲                   │
                        │    └───────── alerte.commands ◄──────┼──────┼───┴───────────────────┘
                        ▼                                      │      ├──► alerte.indicators
                PostgreSQL + pgvector                          │      └──► alerte.dlq (messages invalides)
                (mémoire, RAG)                                 │
                        │                                      └──► Spark Streaming ──► alerte.spark
                        ▼
                data/runs/*.jsonl ──────────────────────────────────► Spark batch ──► data/spark/ (Parquet)
```

Chaque service tourne dans son conteneur Docker :

| service | rôle |
|---|---|
| `sim` | la simulation : crue, rues, habitants, horloge |
| `kafka` | le bus de messages entre les services (mode KRaft, sans Zookeeper) |
| `gateway` | vérifie chaque événement, calcule les indicateurs, relaie vers Godot |
| `ollama` | sert les modèles de langage et d'embeddings, en local |
| `postgres` | mémoire des habitants et recherche documentaire (pgvector) |
| `spark-batch`, `spark-flux` | analyse de tous les runs, et agrégats en direct sur le flux |
| Godot 4 | la vue 3D. Il tourne sur le PC, hors Docker, car il a besoin de la carte graphique |

### Les principes

- **Architecture orientée événements** : les services ne s'appellent pas directement. Ils publient et consomment des
  messages Kafka (patron *publish / subscribe*). On peut ajouter un consommateur, par exemple Spark, sans toucher à la
  simulation.

- **Contrat d'événements versionné** `alerte.event/1` ([evenements.md](evenements.md)) : une enveloppe commune
  (`schema`, `run_id`, `seq`, `type`, `t_sim`, `t_proc`, `data`) et les champs obligatoires de chaque type.
  La passerelle valide chaque message. Un message invalide part dans une **file de lettres mortes** (`alerte.dlq`)
  sans rien arrêter.

- **Passerelle (Gateway)** : Godot ne parle pas le protocole Kafka. La passerelle fait la traduction entre Kafka et
  WebSocket.

- **Séparation des responsabilités** : un module par sujet (`world.py`, `agents.py`, `profiles.py`, `llm.py`,
  `rag.py`, `indicators.py`). Le calcul des indicateurs est **le même code** dans la simulation et dans la passerelle.

- **Tolérance aux pannes** : si le LLM répond mal, l'habitant repasse sur ses règles. Si PostgreSQL ne répond pas, la
  mémoire bascule en RAM. Si une API LLM échoue, l'appel part vers la suivante.

---

## 2. Analyse de données

Toute l'analyse part du **journal d'événements** : chaque run est enregistré en entier dans `data/runs/<run_id>.jsonl`,
avec un événement par ligne. Ce journal sert aussi à **rejouer un run à l'identique**, sans appeler le LLM.

### Les indicateurs ([sim/indicators.py](../sim/indicators.py))

| indicateur | question à laquelle il répond |
|---|---|
| `common_context` | quelle part des habitants a juste sur les trois faits clés : l'état du pont, le bon refuge, la réalité du danger ? |
| `convergence_refuge` | le groupe vise-t-il le même refuge ? Un groupe peut être d'accord et se tromper : c'est suivi à part de l'exactitude |
| `safe`, `sheltered`, `victims` | combien d'habitants sont au refuge, à l'étage chez eux, ou victimes ? |
| `depart_delay_avg`, `wet_avg_min` | à quel moment part-on, et combien de temps passe-t-on dans l'eau ? |
| `rumor_relays_before_correction` | combien de fois la rumeur est-elle relayée avant d'être corrigée ? |

Ces indicateurs sont calculés **en flux**, à chaque événement. Chacun garde l'événement qui l'a produit (traçabilité).

### Les outils d'analyse

- **Plan d'expériences** ([tools/etude_parametres.py](../tools/etude_parametres.py)) : une grille de paramètres
  (vitesse de crue × heure de l'alerte, rumeur, panne réseau, taille de la population…), avec 5 graines par
  configuration, en moyenne ± écart-type. Les résultats sont dans [analyse_parametres.md](analyse_parametres.md).

- **Analyse Spark de tous les runs** ([spark.md](spark.md)) : indicateurs par configuration, comportements par profil
  d'habitant (seuil de risque, temps de préparation, mobilité, moteur de décision…) et diffusion des messages minute par
  minute.

- **Évaluation du RAG** ([sim/eval_rag.py](../sim/eval_rag.py)) : un banc de questions étiquetées et les mesures
  classiques de recherche d'information (**recall@3**, **MRR**), en recherche lexicale puis hybride.

- **Mesure du coût des LLM** : appels, tokens, latence moyenne et 95e centile, incidents (classe `Stats`, [sim/llm.py](../sim/llm.py)).

### Principaux résultats (agents à règles)

1. **Le temps est la ressource rare.** En crue lente, 98 % des habitants atteignent un refuge si l'alerte tombe à 09:01, et 25 % seulement si elle tombe à 09:20.
2. **Les victimes sont toujours des personnes qui ne peuvent pas monter à l'étage.**
3. **Le temps de préparation et la taille du foyer ralentissent l'évacuation** : on part ensemble, au rythme du plus lent.
4. **L'information compte surtout pour la cohérence du groupe** (contexte commun), moins pour le bilan humain.

---

## 3. Visualisation des données

| interface | ce qu'elle montre |
|---|---|
| **Godot 3D** ([godot/](../godot/)) | la scène en direct : terrain, eau qui monte (shaders), habitants qui se déplacent ; un inspecteur d'agent (croyances, mémoire, raisonnement) ; un panneau d'indicateurs en temps réel ; des commandes (alerte, rumeur, pause) |
| **Application d'analyse** ([analyse/index.html](../analyse/index.html)) | on charge des fichiers `.jsonl` dans le navigateur, et rien n'est envoyé ailleurs. Elle montre : courbes du niveau d'eau, des départs cumulés et des états des habitants ; carte avec les trajets rejoués ; chronologie des événements clés ; fiche de chaque habitant ; effet d'un paramètre ; comportements par profil |
| **Gestion des villageois** ([admin/index.html](../admin/index.html)) | réglage des profils, connecté par WebSocket |
| **Rapports Markdown** | `rapport_spark.md` et les tableaux de l'étude des paramètres |

Les graphiques de l'application d'analyse sont dessinés **à la main en SVG et canvas**, sans bibliothèque externe.

---

## 4. IA agentique

### Le LLM n'est pas l'agent

Le **modèle** (LLM) est une fonction : du texte en entrée, du texte en sortie. L'**agent**, c'est le code Python qui
l'entoure. Il a une mémoire, il observe le monde, il cherche des informations, il appelle le modèle, il vérifie la
réponse, il agit, puis il recommence.

### La boucle de décision, en graphe LangGraph ([sim/graphe.py](../sim/graphe.py))

```
START ──► observer ──┬── rien à décider ──────────────────────────────────────► END
                     ├── agent à règles ──────────────────► regles ──► agir ──► END
                     └── agent LLM ──► se_souvenir ──► decider ──┬── réponse invalide ──► regles
                                       (RAG)                     └── réponse valide ──► croire ──► agir
```

Chaque décision publie le chemin qu'elle a suivi dans le graphe. On peut donc expliquer après coup comment un habitant
a décidé.

### Les composants

- **Mémoire** ([sim/memoire_pg.py](../sim/memoire_pg.py)) sur trois niveaux : souvenirs personnels, documents du
  quartier, et ce que dit le groupe. Le tout est dans PostgreSQL.

- **RAG hybride** : recherche par mots-clés combinée à une recherche par le sens (embeddings `nomic-embed-text` dans
  **pgvector**).

- **Système multi-agents** : les habitants s'envoient des messages (relais, observation, correction) par plusieurs
  canaux (téléphone, groupe, radio, face à face). La décision collective **émerge** de ces échanges, sans chef.

- **Système hybride et choix du modèle selon le rôle** : le **grand modèle** (qwen2.5 7B) va aux habitants qui doivent
  **juger** (se souvenir d'une crue passée, vérifier une source). Le **petit modèle** (0.5B) va à ceux qui
  **relaient**. Les autres suivent des **règles**, ce qui économise des appels coûteux.

### Les garde-fous

| le LLM décide | le code garantit |
|---|---|
| ce que l'habitant croit (pont, refuge, danger) | ce qu'il **peut** savoir : seulement les messages déjà arrivés à son heure simulée |
| son niveau de risque et son action | que l'action est possible : pas de traversée dans 50 cm d'eau, pas d'escaliers si l'habitant ne peut pas en prendre |
| son itinéraire préféré | le chemin réel, calculé avec l'algorithme de Dijkstra sur le plan des rues |
| sa justification et son message aux voisins | la remise du message aux bons contacts, avec un délai |

Autres garde-fous :

- la réponse doit être un **JSON qui suit un schéma imposé** ;
- une **sortie de rôle** (« en tant qu'IA… ») est détectée ;
- une **croyance sans source** est signalée ;
- en cas d'échec, un incident `llm.incident` est tracé et l'habitant **repasse sur ses règles**.

---

## 5. Déploiement de l'IA

- **Modèles en local avec Ollama**, dans Docker : gratuit, sans Internet, et les données ne quittent pas le PC. Les
  modèles (environ 6 Go) sont téléchargés au premier lancement, puis gardés dans un volume Docker.

- **Variantes de déploiement**, par superposition de fichiers compose :

| fichier | usage |
|---|---|
| `docker-compose.yml` | chaîne complète, LLM sur le processeur |
| `docker-compose.gpu.yml` | accélération avec une carte NVIDIA |
| `docker-compose.api.yml` | aucun modèle local : les décisions passent par des API distantes compatibles OpenAI (Groq, OpenRouter…) |
| `docker-compose.fake.yml` | **faux LLM** ([tools/fake_ollama.py](../tools/fake_ollama.py)), pour tester toute la chaîne sans GPU. Il produit volontairement des réponses cassées |

- **Plusieurs fournisseurs à la fois** ([sim/llm.py](../sim/llm.py)) : chaque appel part vers l'API la moins chargée.
  Une API en échec (quota, erreur) est mise de côté pendant `LLM_COOLDOWN` secondes, et l'appel bascule vers la suivante.

- **Préchauffage** : les modèles sont chargés avant le run, pour que la première requête ne fausse pas les mesures.
- **Configuration sans toucher au code** : le choix des habitants LLM, des modèles, des API et des quotas se fait dans
  `.env`. Les clés d'API restent dans `.env`, qui n'est jamais versionné.

---

## 6. Pipelines

### a) Pipeline de données en temps réel

```
simulation ──► événement JSON ──► Kafka alerte.events
                                      ├──► passerelle : validation du contrat
                                      │       ├── valide   ──► indicateurs ──► WebSocket ──► Godot
                                      │       └── invalide ──► alerte.dlq
                                      └──► Spark Streaming : fenêtres de 10 s ──► alerte.spark
simulation ──► journal JSONL (data/runs/)  et  PostgreSQL (mémoire, RAG)
```

### b) Pipeline d'analyse (après les runs)

```
etude_parametres.py run ──► runs JSONL ──► Spark batch ──► Parquet + rapport_spark.md
                                       └─► etude_parametres.py rapport / analyse_runs.py ──► tableaux Markdown, CSV
                                       └─► analyse/index.html (graphiques)
```

### c) Pipeline RAG

```
document ou souvenir ──► embedding (Ollama) ──► pgvector ──► recherche hybride (mots + sens) ──► contexte du prompt
```

### d) Pipeline CI (qualité du code) ([.github/workflows/qualite.yml](../.github/workflows/qualite.yml))

```
push / pull request ──► installation (Python 3.12, Java 17) ──► ruff (analyse statique)
                    ──► pytest : tests unitaires, non-régression par empreinte SHA-256,
                                 chaîne LLM avec le faux Ollama, jobs Spark
```

---

## 7. Big data

### Ce qui est en place

| outil ou concept | dans le projet |
|---|---|
| **Streaming d'événements** | Kafka : 5 topics, rétention de 24 h, plusieurs consommateurs indépendants (passerelle, Spark) |
| **Traitement distribué en batch** | Spark lit tous les journaux en parallèle : **797 Mo, 1 074 348 événements, 220 runs, en 95 s** sur 24 cœurs |
| **Stockage en colonnes** | Parquet, partitionné par type d'événement : une requête ne lit que les types qui l'intéressent |
| **Architecture en couches** | bronze (JSONL brut), argent (événements typés en Parquet), or (tables d'analyse) |
| **Streaming fenêtré** | Spark Structured Streaming : fenêtres de 10 s, filigrane de 30 s pour les retards, checkpoint pour reprendre après un arrêt |
| **Event sourcing** | le journal d'événements est la source de vérité : rejeu à l'identique, analyses refaites à tout moment |
| **Recherche vectorielle** | pgvector pour le RAG |
| **Montée en charge** | population réglable (50, 100, 200 habitants…). Les gros événements répétitifs restent hors de la base |

### Les limites, à dire honnêtement

- Spark tourne sur **une seule machine** (mode `local[*]`, tous les cœurs). Le même code tournerait sur un cluster sans
  modification, mais ce n'est pas démontré.

- Kafka a **un seul broker**, sans réplication.
- Le volume reste **modeste**, moins d'un gigaoctet. La bonne formulation : **l'architecture est prête à passer à
  l'échelle**, avec les outils et les patrons du big data. Elle ne traite pas aujourd'hui de très gros volumes.

---

## Pour aller plus loin

| sujet | document |
|---|---|
| choix techniques, agents, modèle de temps | [architecture.md](architecture.md) |
| contrat des événements | [evenements.md](evenements.md) |
| mémoire et RAG dans PostgreSQL | [memoire_postgresql.md](memoire_postgresql.md) |
| Spark | [spark.md](spark.md) |
| résultats de l'étude des paramètres | [analyse_parametres.md](analyse_parametres.md) |
| démarche de génie logiciel | [genie_logiciel.md](genie_logiciel.md) |
