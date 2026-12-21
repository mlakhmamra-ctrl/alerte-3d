# ALERTE 3D : architecture et choix techniques

Ce document explique le projet en français simple : ce que l'on simule, comment les morceaux s'assemblent,
pourquoi chaque technologie a été choisie (options envisagées, décision, mesures), et ce qui reste à faire.
Les commandes pour lancer sont dans le [README](../README.md), la synthèse dans le [rapport technique](rapport_technique.md).

## 1. La lecture choisie : ESSAIM appliqué à ALERTE

La thématique ESSAIM, c'est un groupe qui **prend une décision collective sans chef** (comme un essaim d'abeilles qui
choisit un nouveau nid). on a essayé de remplacer la logique « abeille » par une logique **humaine**.
La fiche ALERTE donne justement une décision collective humaine : pendant une crue, les voisins doivent choisir
**s'ils partent, quand, par où et vers quel refuge**, sans que personne ne commande.

| idée ESSAIM (abeilles)             | ce que ça devient dans ALERTE (humains)                                                                                                                                          |
| ----------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| sites de nid possibles              | deux refuges : l'**École des Tilleuls** (proche, 7 places, mais en zone basse : c'est le piège) et le **Gymnase des Hauteurs** (rive nord, 12 places, le bon choix) |
| éclaireuses qui visitent les sites | habitants qui observent l'eau devant chez eux, appellent le poste municipal, lisent les messages                                                                                  |
| danse pour recruter                 | messages entre voisins (relais, observation, correction), qui changent ce que l'autre croit                                                                                       |
| quorum, puis départ de l'essaim    | chacun part quand **son** seuil est atteint : une confirmation, deux, ou de l'eau vue de ses yeux                                                                           |
| décision irréversible             | partir (on ne revient pas chercher ses affaires) et arriver dans un refuge                                                                                                        |
| information trompeuse               | la rumeur « Pont Central fermé » (vraie ou fausse selon le scénario)                                                                                                          |

Pourquoi cette lecture : elle respecte la fiche (mêmes 12 habitants, mêmes contacts, mêmes hypothèses H1 à H4) et
garde l'esprit de l'essaim (pas de chef, information locale, convergence vers un choix commun). Les humains ne suivent
pas une danse : ils ont des **seuils de confiance différents**, des contraintes (enfant, parent âgé, pas d'escaliers)
et peuvent se tromper à cause d'une rumeur. C'est exactement ce que l'on modélise.

**« Contexte commun » (exigence B1)**, en termes observables : à un instant donné, un habitant a le contexte commun
s'il a juste sur les **trois faits** qui comptent : l'état du Pont Central, le bon refuge (celui qui est encore
accessible) et le fait que le danger est réel. L'indicateur `common_context` est la part des habitants qui ont les trois
faits justes ; `common_context_avg` est sa moyenne sur tout le run.

## 2. Schéma général

Le schéma montre les **composants** (cases simples), les **lieux de stockage** (cases en double trait) et les
**flux** : appels HTTP et SQL, événements Kafka et WebSocket, écritures sur disque.

```
 ┌─ dans Docker (docker compose) ──────────────────────────────────────────────────────────────────┐
 │                                                                                                 │
 │  ┌─────────────────┐  HTTP JSON   ┌───────────────────────────┐   SQL   ╔════════════════════╗  │
 │  │ ollama          │ ◄──────────► │ sim  (Python, asyncio)    │ ──────► ║ PostgreSQL         ║  │
 │  │ qwen2.5 7b, 0.5b│  ou API      │ monde : crue, rues        │ ◄────── ║ + pgvector         ║  │
 │  │ nomic-embed-text│  compatible  │ 100 habitants, 20 à 56 LLM│   RAG   ║ mémoire, messages, ║  │
 │  └─────────────────┘  OpenAI      │ graphe LangGraph          │         ║ corpus (port 5440) ║  │
 │  ╔═════════════════╗              └──┬───────────▲─────────┬──┘         ╚════════════════════╝  │
 │  ║ volume ollama   ║                 │           │         │ chaque événement                   │
 │  ║ (modèles)       ║   alerte.events │           │         ▼                                    │
 │  ╚═════════════════╝                 │           │     ╔══════════════════════════════╗         │
 │                                      ▼           │     ║ data/runs/<run_id>.jsonl     ║         │
 │                    ╔═════════════════════════════╧═╗   ║ historique complet, rejeu    ║         │
 │                    ║ Kafka (KRaft, 1 broker, 24 h) ║   ╚══════════════════════════════╝         │
 │                    ║ alerte.events                 ║                                            │
 │                    ║ alerte.commands               ║                                            │
 │                    ║ alerte.indicators             ║                                            │
 │                    ║ alerte.dlq   alerte.spark     ║                                            │
 │                    ╚══╤═══════════════▲════════╤═══╝                                            │
 │                       ▼               │        ▼                                                │
 │  ┌────────────────────────────────┐   │   ┌──────────────────────────────┐                      │
 │  │ gateway (Python)               ├───┘   │ spark-flux (optionnel)       │                      │
 │  │ valide le contrat, sinon → dlq │       │ fenêtres de 10 s             │                      │
 │  │ indicateurs → alerte.indicators│       │ → alerte.spark               │                      │
 │  └──────────┬───────────▲─────────┘       └──────────────────────────────┘                      │
 └─────────────┼───────────┼───────────────────────────────────────────────────────────────────────┘
   WebSocket   │           │  commandes : alerte, rumeur, pont, réseau, pause, mode, relance
   :8765       ▼           │
 ┌─────────────────────────┴──┐       Après le run, tout se relit depuis les JSONL :
 │ Godot 4 (sur le PC)        │       analyse/index.html, tools/*.py (rejeu, explications),
 │ scène 3D, inspecteur,      │       spark-batch ──► data/spark/ (Parquet, rapport),
 │ indicateurs, commandes     │       postgres/02_charger.sql ──► PostgreSQL
 └────────────────────────────┘
```

Hors de ce Docker, deux services optionnels, réglés dans `.env` (`LLM_BACKENDS`, `LLM_REPARTITION`, `LLM_SUPERVISEUR`) :

```
 ┌────────────────────────────────┐  POST /v1/systemone  ┌───────────────────────┐  HTTPS, API compatible OpenAI ┌───────────────────────┐
 │ OpenJev (autre docker compose, │ ◄─────────────────── │ sim : décision d'un   │ ────────────────────────────► │ Groq (cloud)          │
 │ sur le GPU), port 8080         │ ───────────────────► │ habitant LLM          │ ◄──────────────────────────── │ gpt-oss-120b, qwen3   │
 │ modèle Laya 1.0 : répond en    │  une probabilité     │ (sim/agents.py,       │  réponse JSON                 │ la moitié des LLM     │
 │ premier, superviseur           │  par action          │  sim/llm.py)          │                               │ (LLM_REPARTITION)     │
 └────────────────────────────────┘                      └───────────────────────┘                               └───────────────────────┘
```

- **Ollama** (local) et **Groq** (cloud) font raisonner les habitants LLM. Avec `LLM_REPARTITION=local,groq`, ils se les
  partagent : sur les runs des vidéos (`LLM_EXTRA=46`, 56 habitants LLM sur 100), 28 vont à Ollama et 28 à Groq. Si une
  API tombe, l'appel bascule sur l'autre (`api_fallbacks`).
- **OpenJev** (https://github.com/razorback16/openjev) ne rédige pas de texte : il donne une probabilité pour chaque
  action, en un seul passage. Il sert de **superviseur** (`LLM_SUPERVISEUR=openjev`, section 3.8). Il tourne dans son
  propre docker compose ; la simulation le joint par `host.docker.internal:8080`.
- Les valeurs par défaut du dépôt restent : 20 habitants LLM, Ollama seul, pas de superviseur.

Les topics et le schéma de chaque message sont dans le [contrat d'événements](evenements.md).

Le chemin d'une décision :

1. L'eau monte (`flood.update`). Karim (A04) voit 12 cm d'eau devant chez lui.
2. La simulation construit son « prompt » : sa situation, ses derniers messages, ses souvenirs, les documents retrouvés par le RAG.
3. Avec la supervision (`LLM_SUPERVISEUR=openjev`), OpenJev répond d'abord. Si son action est valide et assez sûre
   (probabilité ≥ `LLM_SUPERVISION_SEUIL`, 0,35), elle est appliquée sans appel au LLM (`openjev_seul`). Sinon, le LLM de
   l'habitant a `LLM_SUPERVISION_DELAI` secondes (20) : il répond (`escalade`) ou, en retard ou invalide, la réponse
   d'OpenJev est appliquée (`secours_openjev`, incident `llm_retard`).
   Le LLM (Ollama ou Groq) répond en JSON : croyances, risque, action (`partir`), itinéraire (`passage_hauteurs`), justification, message aux contacts.
4. Le code Python vérifie ce JSON, applique l'action (calcul du chemin, marche), publie `agent.think` puis `agent.depart` dans Kafka.
5. La passerelle lit Kafka, vérifie le schéma, met à jour les indicateurs et envoie tout à Godot.
6. Godot fait marcher le personnage, dessine l'impulsion du message vers Maya et Nora, et met à jour le panneau.

## 3. Les choix techniques : options, décision, mesures

Pour chaque choix : les options envisagées, la décision retenue, puis les mesures qui l'appuient. Les mesures viennent
des runs enregistrés, des tests ou des bancs du projet. La source est indiquée à chaque fois. Quand une mesure manque,
c'est dit.

### 3.1 Le transport des événements : Kafka et une passerelle

| option | pour | contre |
|---|---|---|
| WebSocket direct, de la simulation vers Godot | le plus simple, un seul saut | un seul lecteur ; pas de relecture ; un Godot lent ou fermé bloque ou perd des événements |
| Redis pub/sub | léger | pas de rétention : un abonné absent perd les messages |
| **Kafka (KRaft) + passerelle WebSocket** | plusieurs lecteurs indépendants, rétention, relecture, ordre garanti dans un topic | un conteneur de plus ; Godot ne parle pas Kafka, d'où la passerelle |

**Décision : Kafka**, avec une passerelle qui valide chaque événement et le relaie à Godot en WebSocket.

**Mesures :**
- **Volume.** Le run à 100 habitants (`data/runs/scene_rumeur_100.jsonl`) produit **8 967 événements** en 1 h 25
  (taille moyenne 1,9 Ko). Le pic est de **358 événements dans la même seconde**, vers 09:16 : des rues sont inondées
  et des dizaines d'habitants observent l'eau et recalculent leur trajet en même temps. Avec un WebSocket direct, Godot
  devrait absorber ce pic à son rythme. Kafka le garde en tampon.
- **Plusieurs lecteurs sans toucher à la simulation.** Le streaming Spark (`spark/flux_spark.py`) lit `alerte.events`
  comme un consommateur de plus : la simulation ignore qu'il existe (aucune mention de Spark dans `sim/`). Il s'arrête et reprend grâce à son checkpoint
  ([spark.md](spark.md)).
- **Robustesse.** Un événement non conforme part dans `alerte.dlq` sans arrêter la chaîne. Les tests unitaires vérifient
  que la validation rejette un type ou une version inconnus ([genie_logiciel.md](genie_logiciel.md)).
- **Pas mesuré :** la latence ajoutée par Kafka et la passerelle. Elle est faible devant celle d'un appel LLM (plusieurs
  secondes), mais nous ne l'avons pas chiffrée.

### 3.2 Le mode d'exécution : asynchrone par défaut, synchrone pour les expériences

| option | ce que ça veut dire |
|---|---|
| **async** | l'horloge simulée avance avec le temps réel (× `TIME_SCALE`). Pendant qu'un LLM réfléchit, l'eau monte |
| **sync** | pas fixes de 30 s simulées. L'horloge attend que tous les habitants aient décidé, même le plus lent |

**Décision : `MODE=async` par défaut**, parce que c'est le plus réaliste : la lenteur à décider a un coût. **`sync` pour
les expériences et les scènes analysées**, parce qu'il est reproductible et ne pénalise pas un modèle lent.

**Mesures** (runs locaux avec au moins une décision LLM, relevé du 12 décembre 2026, médianes par run) :

| mode | runs | décisions LLM par agent LLM et par run | latence moyenne d'un appel | latence p95 |
|---|---:|---:|---:|---:|
| async | 58 | **1,1** | 24 s | 41 s |
| sync | 12 | **5,9** | 31 s | 57 s |

- En async, un agent LLM décide **environ 5 fois moins souvent** : pendant un appel, le monde continue, et un habitant
  qui marche déjà ou qui est à l'abri ne rappelle plus le modèle. C'est l'effet de la latence que l'exigence C5 demande
  de montrer.
- Le prix du mode sync est le temps réel : la scène à 100 habitants, en sync, a duré **1 h 25 pour 1 h simulée**.
- **Reproductibilité :** en sync, un run 100 % règles donne **exactement** les mêmes événements pour la même graine. Quatre
  scénarios sont vérifiés à chaque push par empreinte SHA-256 (`tests/test_reproductibilite.py`).
- **Limite :** ces runs mélangent plusieurs modèles, réglages et versions du code. Ils montrent l'ordre de grandeur, pas
  une comparaison contrôlée. Une comparaison à graine, modèle et scénario fixes reste à faire.

### 3.3 Le moteur des habitants : règles pour la majorité, LLM pour ceux qui doivent juger

| option | pour | contre |
|---|---|---|
| tous les habitants avec un LLM | le plus « riche » | coût et latence multipliés par le nombre d'habitants ; impossible en temps réel sur un seul GPU |
| tous à règles | rapide, reproductible | ne modélise pas la crédulité, la reformulation, l'erreur |
| **hybride : règles + LLM** | le LLM là où il apporte quelque chose | deux moteurs à maintenir |

**Décision : hybride**, 20 habitants LLM sur 100 par défaut (les 4 de la fiche dont le rôle demande de juger, plus 16
voisins), les 80 autres à règles explicites. Un habitant LLM qui échoue repasse sur ses règles.

**Mesures :**
- **Capacité du GPU.** Sur une RTX 5070 Laptop 8 Go avec Godot ouvert, Ollama traite environ **45 appels par minute**.
  20 agents LLM en demandent au plus 33 en démo accélérée (`docker/demo.yml`). Avec 100 agents LLM, la demande serait
  environ 5 fois plus forte et dépasserait largement ce que le GPU peut traiter.
- **Coût.** La scène à 100 habitants a fait **334 appels LLM** pour les 20 agents LLM ; les 80 agents à règles n'en font
  aucun.
- **Baseline.** `LLM_AGENTS=none` donne une population 100 % règles. C'est la référence de l'étude des paramètres
  (105 runs, [analyse_parametres.md](analyse_parametres.md)).

### 3.4 Les modèles : qwen2.5 7b et 0.5b, en local avec Ollama

| option | pour | contre |
|---|---|---|
| API distante (Groq, OpenRouter…) | rien à installer, gros modèles | quotas, données envoyées dehors, dépend d'Internet le jour de la soutenance |
| **Ollama en local** | gratuit, hors ligne, sortie JSON forcée par un schéma | limité par la mémoire vidéo |
| deux familles différentes | | l'écart mesuré viendrait de la famille autant que de la taille |
| **deux tailles d'une même famille** | l'écart vient de la taille | |

**Décision : Ollama en local, `qwen2.5:7b` (grand) et `qwen2.5:0.5b` (petit).** Les API restent possibles
(`lancer.bat api`, `LLM_BACKENDS`) : elles ont servi pour une partie des runs.

**Mesures** (RTX 5070 Laptop, 8 Go de mémoire vidéo) :
- Avec `qwen2.5:1.5b` comme petit modèle à la place du 0.5b, la mémoire vidéo déborde : le 7b tombe de **41 à 3 tokens/s**.
- Le 0.5b produit plus de croyances sans source que le 7b : **13 sur 28 décisions contre 3 sur 36**, sur le même run.
  L'écart entre les deux tailles (exigence A5) est donc visible.
- Réglages GPU (`docker/gpu.yml`) : 3 appels en parallèle, Flash Attention et cache KV en q8 donnent **111 appels par
  minute contre 66** avec les réglages du processeur (2 en parallèle, cache f16).
- Démo accélérée : latence moyenne **5,7 s** (p95 11 s) par appel.

**Ajout (décembre 2026) : Ollama et Groq ensemble.** Avec 56 habitants LLM, Ollama seul ne suit pas : `LLM_REPARTITION=local,groq`
partage les habitants entre les deux API (28 / 28). Modèles Groq : `openai/gpt-oss-120b` (grand) et `qwen/qwen3.8-27b` (petit).
**Mesure** (run e817faf9) : 317 appels Ollama, mais **11 seulement** à Groq. Groq refuse souvent la sortie
(erreur http 400 « Failed to validate JSON ») et l'appel bascule sur Ollama (`api_fallbacks` de 15 à 28 par run). Voir les limites (section 11).

### 3.5 La mémoire et le RAG : PostgreSQL avec pgvector

| option | pour | contre |
|---|---|---|
| mémoire en RAM dans la simulation | simple, rapide | perdue en fin de run ; impossible à interroger de l'extérieur |
| base vectorielle dédiée (Chroma, FAISS) | recherche par le sens | une base de plus ; pas de SQL pour les jointures entre souvenirs, messages et runs |
| **PostgreSQL + pgvector** | une seule base pour les trois mémoires, le corpus et les vecteurs ; plein texte en français, index GIN, SQL | un conteneur de plus |

**Décision : PostgreSQL + pgvector** (`MEMOIRE=postgres` par défaut). Si la base ne répond pas, la simulation repasse
seule en mémoire RAM.

**Mesures** (`sim/eval_rag.py`, détails dans [memoire_postgresql.md](memoire_postgresql.md)) :
- **Rappel des souvenirs** sur des questions reformulées (8 questions, 69 cas) : un souvenir pertinent est dans les 3
  premiers dans **90 % des cas avec les mots et le sens, contre 17 % avec les mots seuls**.
- **Recherche dans le corpus** (13 questions) : recall@3 de 0,76 avec les mots seuls, 0,79 en hybride ; MRR de 0,92 à 0,96.
- **Coût des embeddings :** un message relayé n'est vectorisé qu'une fois, ce qui évite **60 à 65 %** des calculs.
- **Limite :** les bancs sont petits. Le poids du sens (0,5) est un premier réglage, pas une optimisation.

### 3.6 L'orchestration de l'agent : LangGraph pour l'ordre des étapes

| option | pour | contre |
|---|---|---|
| boucle écrite à la main | aucune dépendance | le chemin suivi n'est ni explicite ni tracé |
| framework multi-agents (CrewAI, AutoGen…) | beaucoup de fonctions | les agents s'y parlent par le LLM ; ici, les messages, l'heure de remise et les règles sont dans la simulation |
| **LangGraph** | graphe explicite, arêtes conditionnelles, repli simple | une dépendance de plus |

**Décision : LangGraph**, seulement pour l'ordre des étapes (`observer → se_souvenir → decider → croire / regles → agir`).
Les étapes restent notre code.

**Mesures :** après l'ajout du graphe, un run 100 % règles en sync donne **les mêmes événements** qu'avant (vérifié
événement par événement ; les empreintes de `tests/empreintes.json` le surveillent depuis). Chaque `agent.think` enregistre le chemin suivi dans le graphe.

### 3.7 L'historique : un journal JSONL par run

| option | pour | contre |
|---|---|---|
| seulement Kafka | déjà là | rétention de 24 h, pas fait pour l'archivage |
| seulement une base | requêtes faciles | le rejeu dépendrait de la base |
| **un fichier JSONL par run** (+ chargement possible dans PostgreSQL) | lisible, copiable, versionnable ; c'est la source de vérité | fichiers lourds pour les gros runs |

**Décision : un fichier `data/runs/<run_id>.jsonl` par run**, qui sert au rejeu sans LLM, à l'analyse et aux vidéos.

**Mesures :** le run à 100 habitants pèse 17 Mo. Spark relit **797 Mo, 1 074 348 événements et 220 runs en 95 s**
([spark.md](spark.md)). Le rejeu ne fait aucun appel LLM : il relit le fichier.

### 3.8 La supervision : OpenJev répond d'abord, le LLM seulement si besoin

| option | pour | contre |
|---|---|---|
| LLM seul (Ollama ou Groq) | texte riche, justification | lent : 20 à 35 s en moyenne par décision quand 56 habitants pensent, p95 jusqu'à 99 s |
| OpenJev seul | une réponse en moins d'une seconde | pas de texte, confiance faible (18 à 35 % sur l'action choisie) |
| **OpenJev d'abord, le LLM si OpenJev doute, OpenJev en secours si le LLM tarde** | toujours une décision à temps, le LLM garde les cas difficiles | deux services à faire tourner |

**Décision : supervision OpenJev** (`LLM_SUPERVISEUR=openjev`, seuil 0,35, délai 20 s). Chaque décision dit dans
`agent.think` comment elle a été prise (`supervision` : `openjev_seul`, `escalade` ou `secours_openjev`) : voir
[evenements.md](evenements.md). OpenJev tourne sur le GPU : sur le processeur, il était trop lent.

**Mesures** (runs enregistrés, 100 habitants dont 56 LLM) :

| run | appels OpenJev / Ollama / Groq | `seul` / `escalade` / `secours` | décision : moyenne, p95 | LLM seul : moyenne, p95 |
|---|---|---|---|---|
| 7c5ce863 (eau `realiste`) | 322 / 278 / 8 | 29 / 170 / 123 | 11,6 s, 20,5 s | 19,4 s, 50 s |
| 7721db0c (eau `strict` 10/20 cm) | 354 appels | 18 / 112 / 224 | 13,4 s, 21,1 s | 34,6 s, 99 s |
| e817faf9 (eau `strict` 5 cm) | 402 / 317 / 11 | 27 / 162 / 213 | 11,7 s, 21,0 s | 28,3 s |
| c254a3af (vidéo du rendu, ×20 puis ×60, GPU partagé avec Godot et l'enregistrement) | 186 / 24 / 0 | 18 / 5 / 162 | 24,8 s, 43,8 s | 52,3 s, 105 s |

- Une réponse de Laya (le modèle d'OpenJev) prend **496 ms** en médiane (run 7721db0c). Avec la supervision, le p95 d'une décision
  reste près du délai de 20 s, au lieu de 50 à 99 s.
- OpenJev décide seul dans **5 à 8 %** des cas seulement : sa confiance dépasse rarement le seuil.
- Chaque mesure vient d'un seul run.

### 3.9 La règle de l'eau : personne ne marche dans l'eau

| option | pour | contre |
|---|---|---|
| `prudent` / `realiste` (l'ancien défaut) | évacuation plus « réaliste » | on voyait des habitants marcher dans 30 à 40 cm d'eau |
| `strict` à 10 cm (rue) et 20 cm (abri) | | on voyait encore des gens marcher dans 20 cm d'eau |
| **`strict` à 5 cm** | personne ne marche dans l'eau ; traverser la rivière ailleurs qu'au pont est mortel | les habitants qui ne montent pas d'escaliers, renvoyés chez eux, peuvent devenir victimes |

**Décision : `REGLES_EAU=strict` par défaut** (`STRICT_DEPTH = STRICT_SHELTER = 0,05` dans `sim/agents.py`). Personne
n'entre dans une rue à 5 cm d'eau ; qui est dehors quand l'eau atteint 5 cm s'abrite dans le bâtiment le plus proche.
La consigne `securite-01` du corpus et le prompt des habitants LLM le disent aussi.

**Mesures :** run e817faf9 : hauteur d'eau maximale sous un habitant qui marche **5 cm** (20 cm avec le réglage 10/20) ;
personne ne traverse la rivière hors du Pont Central ; 22 au refuge, 76 à l'abri, 1 victime (A99, sans escaliers).
Sans LLM, graine 1 : 1 habitant pris dans l'eau au lieu de 23, 2 victimes au lieu de 5. Tests : `tests/test_unitaires.py`.

### 3.10 La robustesse pendant les longs runs

| problème vu | décision | mesure |
|---|---|---|
| La simulation se figeait quand Kafka ne répondait plus | envoi Kafka limité à `KAFKA_DELAI` (5 s), puis pause de 30 s ; l'événement reste dans le JSONL | plus de blocage sur les runs suivants |
| Ollama remplissait la mémoire (8 Go de cache par runner) | `LLAMA_ARG_CACHE_RAM: "512"` dans `docker-compose.yml` | mémoire stable sur un run complet |
| Godot ouvert en retard (ou page Villageois) ne recevait pas la liste des habitants | la passerelle garde `run.start` à part, hors de la mémoire des 4000 derniers événements | vérifié : le premier message reçu est `run.start` |

### La passerelle

Pourquoi une **passerelle** entre Kafka et Godot : Godot ne parle pas le protocole Kafka. La passerelle lit Kafka,
vérifie chaque événement, met les mauvais dans `alerte.dlq`, calcule les indicateurs (B2) et pousse le tout en
WebSocket, que Godot sait lire nativement. Elle garde aussi l'événement `run.start` (à part), les 4000 derniers
événements et le dernier état du monde : si vous ouvrez Godot ou la page Villageois en retard, ils rattrapent l'état.

## 4. Les agents : qui pense avec un LLM, qui suit des règles

La fiche donne 12 habitants. Quatre raisonnent avec un LLM, huit suivent des règles (exigence A6). Par défaut, la
simulation ajoute 88 voisins générés (`N_AGENTS=100`), dont 16 avec un LLM (`LLM_EXTRA=16`) : 20 habitants LLM sur 100.
Pour les vidéos, `LLM_EXTRA=46` : 56 habitants LLM sur 100 (28 sur Ollama, 28 sur Groq), supervisés par OpenJev.
Le tableau ci-dessous donne les 12 de la fiche ; le corpus complet est dans [corpus.md](corpus.md).

| id            | nom             | situation (fiche)                     | moteur              | règle ou raison du choix                                                |
| ------------- | --------------- | ------------------------------------- | ------------------- | ------------------------------------------------------------------------ |
| A01           | Lina            | accompagne un enfant, prépare un sac | règles             | part après une confirmation, avec un temps de préparation long         |
| A02           | Yassine         | commerçant, attend une confirmation  | règles             | il lui faut deux sources concordantes                                    |
| A03           | Nora            | marche lentement, pas d'escaliers     | règles             | évite le Passage des Hauteurs (escaliers)                               |
| **A04** | **Karim** | a déjà vécu une crue               | **grand LLM** | doit relier un souvenir (2019) à la situation : raisonnement plus riche |
| **A05** | **Salma** | vérifie l'émetteur et la date       | **grand LLM** | doit juger la fiabilité des messages, repérer les contradictions       |
| **A06** | **Adam**  | relie plusieurs groupes, partage vite | **petit LLM** | reformule et relaie : tâche simple, il faut aller vite                  |
| A07           | Maya            | aide un parent âgé                  | règles             | part seulement avec lui, plus lentement                                  |
| A08           | Rami            | doute des alertes                     | règles             | attend de voir l'eau lui-même                                           |
| A09           | Inès           | travaille au café                    | règles             | veut savoir si le pont est ouvert ; appelle pour vérifier               |
| A10           | Omar            | connaît le détour par les hauteurs  | règles             | prend le Passage si le pont est douteux                                  |
| **A11** | **Hiba**  | suit le groupe, recoupe les messages  | **petit LLM** | recoupe quand elle a le temps : tâche moyenne                           |
| A12           | Sami            | attend une seconde confirmation       | règles             | deux confirmations avant de partir                                       |

Pourquoi ce partage (exigences A5 et E5) : le **grand modèle** va aux habitants dont le rôle demande de **juger**
(mémoire, fiabilité). Le **petit modèle** va à ceux qui **transmettent**. Les habitants dont le comportement se résume
à un seuil clair restent en **règles** : un LLM coûterait des appels sans rien apporter. Cette répartition se change dans
`.env` (`LLM_AGENTS`) sans toucher au code (`none` = tout en règles, c'est la baseline E1).

### Ce que fait le LLM, et ce que fait le code

| le LLM décide                                                                                                     | le code Python garantit                                                                                                                                                                                              |
| ------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| ce que l'habitant **croit** (pont, refuge, danger)                                                           | ce que l'habitant **peut savoir** : il ne lit que les messages déjà arrivés à son heure simulée (C6)                                                                                                      |
| son **niveau de risque** et son **action** (rester, préparer, partir, vérifier, relayer, corriger…) | que l'action est possible (on ne traverse pas 50 cm d'eau, on ne prend pas d'escaliers si on ne peut pas)                                                                                                            |
| son **itinéraire** préféré                                                                               | le chemin réel (algorithme de Dijkstra sur le plan des rues) et la vitesse de marche                                                                                                                                |
| la **justification** et le **message** aux voisins, en langage naturel                                 | la remise du message aux bons contacts, avec un délai                                                                                                                                                               |
|                                                                                                                    | si la réponse est vide, hors schéma, ou si l'agent « sort de son rôle » (parle comme un assistant) : un incident `llm.incident` est publié et **l'habitant repasse sur ses règles** pour ce tour (A4) |

### Le cycle de décision : un graphe LangGraph

Chaque réflexion d'un habitant est un passage dans un graphe **LangGraph** (`sim/graphe.py`), le même pour tous :

```
START ──► observer ──┬── rien à décider (à l'abri, en marche...) ──────────────────────────► END
                     ├── agent à règles ──────────────────────────────► regles ──► agir ──► END
                     └── agent LLM ──► se_souvenir ──► decider ──┬── réponse invalide ──┘ ▲
                                       (RAG)                      └── réponse valide ──► croire
```

`observer` lit les messages déjà arrivés ; `se_souvenir` interroge le RAG ; `decider` appelle le LLM et valide sa réponse ;
`croire` met à jour les croyances ; `regles` décide par règles, et sert aussi de **secours** quand le LLM échoue ; `agir`
applique l'action et publie `agent.think` avec le **chemin suivi** (champ `chemin`). Le graphe orchestre, les étapes restent
les méthodes de l'agent (`sim/agents.py`). En mode `sync`, les agents à règles passent l'un après l'autre et dans l'ordre :
un run 100 % règles donne exactement le même déroulé qu'avant l'ajout du graphe (vérifié événement par événement).

### Mémoire (A1) et RAG (F1, F2)

- **Mémoire propre** : chaque habitant LLM garde un journal de ce qu'il a vu, lu, vérifié et décidé.
- **Mémoire et RAG dans PostgreSQL** (`MEMOIRE=postgres`, par défaut) : pendant le run, chaque souvenir, chaque message
  et sa réception (à l'heure où il est **lu**) partent dans PostgreSQL (`sim/memoire_pg.py`, schéma `postgres/01_schema.sql`).
  Avant de décider, l'agent LLM y retrouve ses **3 souvenirs** les plus utiles (`rag_souvenirs`, jamais un souvenir
  postérieur à l'heure de sa réflexion), les **2 documents** les plus pertinents (`rag_documents`, plein texte, ou
  `rag_documents_hybride` avec pgvector) et, s'il est inscrit au **groupe du quartier** et que le réseau passe, ce que dit
  le quartier (`rag_collectif` : chaque version du pont et du danger, avec ses sources indépendantes). Si PostgreSQL ne
  répond pas, la simulation revient seule à la mémoire en RAM ci-dessous (sans le groupe du quartier).
  Détails et démo : [memoire_postgresql.md](memoire_postgresql.md).
- **Base de connaissances** : 24 documents fictifs de Rive-Claire (plan, refuges, crue de 2019, consignes). Deux sont
  volontairement **peu fiables** ou périmés, pour voir si les agents s'y laissent prendre.
- **Recherche hybride** : mots-clés (TF-IDF) + embeddings (nomic-embed-text), combinés par RRF. Si les embeddings ne
  sont pas disponibles, la recherche reste lexicale.
- `sim/eval_rag.py` mesure la qualité sur 13 questions étiquetées à la main, avec le vrai modèle d'embeddings :
  mots seuls recall@3 = 0,76, MRR = 0,92 ; hybride recall@3 = 0,79, MRR = 0,96 (hit@3 = 1,00 dans les deux cas).
- **Embeddings des souvenirs** : chaque souvenir a son vecteur, calculé en arrière-plan (un par contenu : un message relayé
  n'est vectorisé qu'une fois, ce qui évite 60 à 65 % des calculs) et rangé dans `memoire.vecteur`. Le rappel ajoute
  0,5 × la proximité de sens au score des mots (`rag_souvenirs_hybride`, réglable avec `SOUVENIR_SENS`).
  `python eval_rag.py souvenirs` : sur 8 questions **reformulées** (69 cas), un souvenir pertinent est dans les 3 premiers
  dans 90 % des cas (MRR 0,80), contre 17 % avec les mots seuls ; au-delà d'un poids de 1, la qualité baisse (0,78 avec 4).

## 5. Quel LLM choisir

Choix par défaut : **qwen2.5:7b** (grand) et **qwen2.5:0.5b** (petit), avec **nomic-embed-text** pour les embeddings
(calculés sur le processeur pour laisser la mémoire vidéo aux LLM).

Pourquoi : ces modèles parlent correctement français et suivent bien une consigne « réponds en JSON ». Le 7b raisonne
mieux que le 3b, mais il est plus lourd : environ 5 Go de mémoire vidéo pour le 7b et 0,6 Go pour le 0.5b (version
quantifiée par défaut d'Ollama). Sur une carte de 8 Go, Godot et le bureau Windows prennent déjà 1 à 1,5 Go : avec le 1.5b
à la place du 0.5b, la mémoire vidéo déborde et Windows en déplace une partie en mémoire centrale. Mesuré sur une
RTX 5070 Laptop : le 7b tombe alors de 41 à 3 tokens/s. Le 0.5b produit en revanche nettement plus de croyances sans
source que le 7b (13 sur 28 décisions contre 3 sur 36 sur le même run) : l'écart grand / petit modèle (A5) est plus marqué.

| votre machine                                 | réglage conseillé dans `.env`                                                                                               |
| --------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| PC portable sans carte graphique, 8 Go de RAM | `LLM_BIG=qwen2.5:1.5b`, `LLM_SMALL=qwen2.5:0.5b`, `LLM_PARALLEL=1`                                                        |
| PC 16 Go de RAM, sans carte graphique         | `LLM_BIG=qwen2.5:3b` (le 7b est lent sur processeur)                                                                          |
| carte NVIDIA, 8 Go de mémoire vidéo         | réglages par défaut (7b et 0.5b), lancés avec `lancer.bat gpu` ; vérifier avec `ollama ps` que tout est en `100% GPU` |
| carte NVIDIA, 12 Go ou plus                   | `LLM_SMALL=qwen2.5:1.5b` possible                                                                                             |

Les modèles qwen2.5 datent de 2024 et des familles plus récentes existent. Nous avons gardé qwen2.5 parce que toutes
les mesures du projet ont été faites avec lui. Le critère qui compte : **deux tailles d'une même famille**, pour que la
différence mesurée vienne de la taille et pas d'autre chose. Changer de modèle = changer deux lignes dans `.env`
(`LLM_BIG`, `LLM_SMALL`).

## 6. API ou « vrai » agent IA ?

Ce n'est pas l'un ou l'autre. Il faut séparer deux choses :

- **Le modèle** (le LLM) : c'est seulement une fonction « texte en entrée, texte en sortie ». Il peut tourner en local
  (Ollama) ou chez un fournisseur (API).
- **L'agent** : c'est **notre code Python** qui entoure le modèle. Il a une mémoire, il observe le monde, il récupère des
  documents, il appelle le modèle, il vérifie la réponse, il agit, et il recommence. La boucle
  « observer → se souvenir → chercher → décider → agir » est dans `sim/agents.py` (méthodes `think`, `llm_decide`, `apply`).

Donc **on développe un vrai agent**, et Ollama ne sert que de « cerveau » interchangeable, appelé par HTTP. **LangGraph**
organise seulement l'ordre des étapes (`sim/graphe.py`). Les étapes elles-mêmes, les règles, les garde-fous et l'appel au
modèle restent notre code : c'est plus lisible et plus facile à défendre à l'oral.

Ollama en local est le choix par défaut : pas de coût, pas de quota, fonctionne sans Internet le jour de la
soutenance, et les mesures de coût (E4) sont les vôtres. Une API gratuite compatible OpenAI reste possible
(`LLM_PROVIDER=openai`, `LLM_API_URL`, `LLM_API_KEY`), utile si votre PC est trop lent. Deux précautions : les quotas
gratuits changent souvent, et certains fournisseurs peuvent réutiliser les données envoyées. Vérifiez leurs conditions
actuelles.

## 7. Le modèle de temps (C3, C4)

- Horloge simulée : le run va de **09:00 à 10:00** (heure simulée). `t_sim` est en minutes depuis minuit.
- Physique (eau, marche) : un pas toutes les **5 secondes simulées**.
- **Mode async** : horloge = temps réel × `TIME_SCALE` (1 par défaut : la simulation tourne en temps réel, Godot reçoit une position par seconde). Chaque habitant pense à son rythme ; si le LLM met 20 s à
  répondre, l'eau a monté pendant ce temps. C'est le mode le plus réaliste.
- **Mode sync** : pas de 30 s simulées. À chaque pas, tous les habitants qui doivent penser pensent, et l'horloge attend
  le plus lent. Résultat : le temps de réponse du LLM ne pénalise plus personne.
- Comparer les deux modes sur le même scénario mesure l'effet de la latence sur la décision (C5).
- Un habitant pense quand il reçoit une nouvelle information, ou toutes les `THINK_EVERY` minutes sinon. Un habitant
  LLM qui marche déjà ne rappelle pas le modèle (sobriété).

La crue : le niveau monte de 0 m à 09:10 jusqu'au pic à 10:00 (0,32 m au-dessus des quais en `pont_ouvert`, 0,75 m en
`pont_ferme`). À partir de 50 cm d'eau, une rue est infranchissable. Dans `pont_ferme`, le pont ferme à 09:20.

## 8. Où vivent les données (F3)

| donnée                      | où                                                                           | pourquoi                                                                 |
| ---------------------------- | ----------------------------------------------------------------------------- | ------------------------------------------------------------------------ |
| flux d'événements          | Kafka, topic `alerte.events` (rétention 24 h)                              | transport en direct, plusieurs lecteurs                                  |
| commandes de Godot           | Kafka, topic `alerte.commands`                                              | même chemin que le reste, tracé                                        |
| événements non conformes   | Kafka, topic `alerte.dlq`                                                   | on les garde pour diagnostiquer (F4)                                     |
| agrégats Spark par fenêtre | Kafka, topic `alerte.spark`                                                 | calculés en direct par Spark Structured Streaming ([spark.md](spark.md)) |
| analyses de tous les runs    | `data/spark/` (Parquet + `rapport_spark.md`)                              | produites par le job Spark batch, régénérables                        |
| état courant du monde       | en mémoire dans `sim` (et dernier `world.tick` gardé par la passerelle) | change toutes les 5 s, pas besoin de base                                |
| historique des runs          | `data/runs/<run_id>.jsonl`, un événement par ligne                        | simple, lisible, sert au rejeu (E3) et aux analyses (F5)                 |
| mémoire des agents (individuelle, partagée, collective) | PostgreSQL + pgvector, schéma `memoire` (`postgres/01_schema.sql`), écrite en direct pendant le run ; repli en RAM dans `sim` | interrogeable en SQL, RAG hybride (mots + sens) ; chaque souvenir est aussi dans les événements, donc visible dans l'inspecteur Godot (D2) |
| vecteurs des souvenirs | PostgreSQL, table `memoire.vecteur` (pgvector, 768 dimensions) | calculés une fois par contenu, en arrière-plan |
| base de connaissances (corpus fictif) | `sim/corpus.py`, copiée dans PostgreSQL au démarrage ; lisible dans [corpus.md](corpus.md) | petite, fixe, versionnée avec le code |
| modèles                     | volume Docker `ollama`                                                      | téléchargés une seule fois                                            |

Le contrat de chaque événement est dans [evenements.md](evenements.md).

## 9. L'intégration Godot

- `godot/main.gd` : connexion WebSocket, réception des événements, interface (panneaux, boutons, inspecteur), caméra.
- `godot/world_builder.gd` : construit tout le décor à partir de `run.start` (terrain, rivière, rues, pont, Passage des
  Hauteurs avec escaliers, maisons, école, gymnase, arbres, lampadaires) et met l'eau à jour.
- `godot/agent_view.gd` : un habitant (silhouette, gilet coloré selon l'état, orbe pour les agents LLM, bulle de parole).
- `godot/shaders/` : eau boueuse avec vagues et écume, feuillage qui bouge au vent, terrain.

Godot ne calcule rien de la simulation : il **affiche** ce que dit Kafka et **envoie** des commandes (D3 : alerte,
rumeur, fermeture du pont, pause, mode, scénario, relance). Ainsi, ce qu'on voit est exactement ce qui est enregistré,
et le rejeu donne la même scène.

## 10. Correspondance avec les exigences du sujet

| exigence                                                  | où c'est fait                                                                                                                                                     |
| --------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| A1 mémoire propre                                        | `Agent.mem` (journal daté, 60 entrées max), souvenirs injectés dans le prompt ; visibles dans l'inspecteur                                                    |
| A2 échanges en langage naturel                           | champ `message` du LLM → `agent.say` → boîte de réception des contacts                                                                                     |
| A3 deux profils, même situation, décisions différentes | à montrer avec de vrais runs LLM : par exemple envoyer la rumeur à Karim et Salma (`RUMOR_TO=A04,A05`) et comparer leurs justifications                        |
| A4 robustesse                                             | schéma JSON, détection de sortie de rôle / posture d'assistant, retour aux règles, `llm.incident`                                                            |
| A5 deux tailles de modèles                               | `LLM_BIG` / `LLM_SMALL`                                                                                                                                        |
| A6 agents à règles                                      | 80 habitants sur 100 par défaut (8 de la fiche), à seuils explicites (`sim/agents.py`, `rule_decide`)                                                          |
| B1 définition du contexte commun                         | section 1 ci-dessus                                                                                                                                                |
| B2 indicateur en direct                                   | passerelle → panneau de droite dans Godot                                                                                                                         |
| B3 l'indicateur distingue deux runs                       | baseline : `common_context_avg` 0,19 (pont fermé, mairie à 09:10) contre 0,56 (pont ouvert), voir l'annexe de [analyse_parametres.md](analyse_parametres.md)                             |
| B4 expliquer une variation                                | à faire avec de vrais runs : le JSONL garde les messages qui précèdent chaque variation                                                                         |
| C1 Kafka                                                  | `alerte.events`, `alerte.commands`, `alerte.indicators`, `alerte.dlq`                                                                                      |
| C2 nombre d'agents au lancement                           | `N_AGENTS` (100 par défaut, jusqu'à 400) ; `LLM_AGENTS` et `LLM_EXTRA` pour la part de LLM                                                                  |
| C3 horloge simulée                                       | `t_sim` dans chaque événement, `Clock` dans `sim/main.py`                                                                                                  |
| C4 sync / async                                           | `MODE`                                                                                                                                                           |
| C5 comparer les modes                                     | première mesure en section 3.2 (1,1 décision LLM par agent en async contre 5,9 en sync) ; comparaison contrôlée à faire |
| C6 pas d'information du futur                             | chaque message a une heure de remise ; un habitant ne lit que ce qui est déjà arrivé ; les violations sont comptées (`temporal_violations` dans `run.end`) |
| D1, D2, D3                                                | Godot : scène, clic sur un habitant, boutons de commande                                                                                                          |
| E1 baseline à règles                                    | `LLM_AGENTS=none` ; 105 runs dans l'étude des paramètres ([analyse_parametres.md](analyse_parametres.md))                                                     |
| E2 au moins 5 runs × 2 configurations                    | `BATCH=5` ; `tools/analyse_runs.py` avertit s'il manque des runs                                                                                               |
| E3 rejeu                                                  | service `replay`, sans appel LLM                                                                                                                                 |
| E4 coût                                                  | appels, tokens, latence moyenne et p95 dans `run.end` ; l'énergie n'est pas mesurée                                                                            |
| E5 répartition des modèles comme levier                 | changer `LLM_AGENTS`, `LLM_BIG`, `LLM_SMALL` et comparer avec `analyse_runs.py`                                                                            |
| F1, F2 RAG                                                | `sim/rag.py`, `sim/eval_rag.py`                                                                                                                                |
| F3 données                                               | section 8                                                                                                                                                          |
| F4 schémas                                               | [evenements.md](evenements.md), validation dans la passerelle, `alerte.dlq`                                                                                       |
| F5 requêtes reproductibles                               | `tools/analyse_runs.py` (lit seulement les JSONL)                                                                                                                |
| F6 traçabilité des indicateurs                          | le panneau montre l'événement source ; le même calcul (`sim/indicators.py`) tourne dans la passerelle et en fin de run                                        |

## 11. Écarts avec la fiche, limites, et suite

**Écarts assumés avec la fiche**

- Les positions de Lina (A01) et Yassine (A02) données par la fiche tombent dans l'emprise de l'école. Elles ont été déplacées juste à côté (A01 en (-44, 36), A02 en (-32, 14)). Les positions d'origine restent dans `pos_fiche`.
- La fiche parle d'un axe Z ; dans Godot, l'axe vertical est Y. Les coordonnées (x, z) de la fiche sont donc posées au sol, la hauteur venant du terrain. À signaler dans le rapport.
- Le réseau de contacts de la fiche est orienté (Lina écrit à Salma, mais Salma n'écrit pas à Lina) : il est gardé tel quel.

**Limites honnêtes**

- **De vrais modèles ont été utilisés** : Ollama en local et des API distantes. 97 runs contiennent des décisions d'un LLM. Ils ont montré des réponses lentes ou invalides et des actions sans effet : voir
  [bilan_problemes.md](bilan_problemes.md). Le faux LLM ne sert qu'aux tests.
- Le rendu 3D fonctionne avec une carte graphique (Vulkan, vidéos enregistrées en 1600 × 900). La fluidité en direct n'a pas été mesurée : pendant un enregistrement, Godot ne tourne pas en temps réel.
- L'étude des paramètres ne porte que sur des runs à règles. La comparaison LLM / règles est trop petite pour conclure --(3 runs LLM et 5 runs à règles par condition). Les comparaisons grand / petit modèle et sync / async restent à faire.
- L'énergie n'est pas mesurée (E4 la demande « quand elle est mesurable »).
- **OpenJev doute souvent** : sa confiance sur l'action choisie est de 18 à 35 %. Il ne décide seul que dans 5 à 8 % des
  cas ; le reste passe par le LLM ou par le secours.
- **Groq sert peu** : il refuse souvent la sortie JSON (http 400 « Failed to validate JSON ») et l'appel bascule sur Ollama.
- **Les LLM ralentissent quand le GPU est partagé** avec le rendu 3D et l'enregistrement, et en accéléré (×20, ×60) :
  sur le run de la vidéo (c254a3af), la plupart des décisions sont des secours d'OpenJev (162 sur 186).
- **La règle stricte a un coût** : les habitants qui ne montent pas d'escaliers, renvoyés chez eux à 5 cm, peuvent devenir victimes.
- **Certains domiciles du plan tombent dans un bâtiment** (école, maison voisine). Godot les pousse dehors à l'affichage
  (`world_builder.gd`, `push_out`) ; la simulation, elle, n'est pas corrigée.
- Les mesures de la supervision viennent d'un seul run par réglage.

**Suite conseillée**

1. Mieux décrire les actions dans le prompt, puis comparer plusieurs graines avec et sans rumeur (nouvelle expérience).
2. Faire les lots : 5 runs × (règles seules / LLM) × (09:10 / 09:30) × (sync / async), puis `analyse_runs.py`.
3. Pour B4, choisir une forte variation de `common_context` et raconter les messages qui l'ont précédée (le JSONL les contient).
4. Lancer `eval_rag.py` avec Ollama pour avoir le score du mode hybride.
