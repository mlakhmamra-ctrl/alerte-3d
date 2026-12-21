# ALERTE 3D : rapport technique

Projet « Mondes Vivants » (5A IABD, thématique ESSAIM). Version rendue : tag `rendu-final`.
Auteurs : Manal LAKHMAMRA et Fatima Ezzahra AIT BOUCHOAR.

Ce rapport donne une vue d'ensemble du projet : la question posée, l'architecture, les choix techniques et leurs mesures, les agents, les indicateurs, les résultats et les limites. Chaque partie renvoie au document qui la détaille.

## Résumé

Pendant une crue, les habitants d'un quartier fictif, Rive-Claire, doivent décider **sans chef** s'ils partent, quand, par où et vers quel refuge. Ils reçoivent les bulletins de la mairie, une rumeur (« le Pont Central est fermé ») et les messages de leurs voisins. Par défaut, 100 habitants sont simulés : 20 raisonnent avec un LLM (`qwen2.5` 7b ou 0.5b,
en local avec Ollama), les 80 autres suivent des règles explicites. Pour les vidéos, 56 habitants ont un LLM, partagés
entre Ollama (local) et Groq (cloud), et **OpenJev** supervise leurs décisions (section 3 et 6.8). Chaque décision passe par un graphe LangGraph. La mémoire et le RAG des habitants sont dans PostgreSQL avec pgvector. Tous les événements passent par Kafka et sont affichés dans une scène 3D Godot. Chaque run est enregistré et peut être rejoué sans appel à un LLM.

Principaux résultats :

- **le temps est la ressource rare** : en crue lente, 98 % des habitants atteignent un refuge si l'alerte tombe à 09:01, 25 % si elle tombe à 09:20 (105 runs à règles) ;
- **les victimes sont toujours des personnes qui ne peuvent pas monter à l'étage** ;
- **les agents LLM font partir le quartier plus tôt, mais une règle simple fait aussi bien** : dans une comparaison contrôlée (10 graines appariées, les 20 mêmes habitants en LLM ou en règles), 42 habitants sur 100 atteignent un refuge contre 9, dans les 10 graines sur 10 (p Holm = 0,029), et l'effet passe aux 80 habitants restés en règles. Le contrôle montre que cet avantage vient de la vitesse de décision : avec un seuil de risque abaissé, les mêmes règles font 42,5 contre 42,4 (section 6.9) ;
- **les agents LLM sont lents et se trompent de façon instructive** : dans la scène à 100 habitants, 266 des 334 décisions LLM sont un « changement d'itinéraire » sans effet, et 3 habitants LLM restent chez eux jusqu'à 10:00 ;
- **en mode asynchrone, la latence coûte des décisions** : un agent LLM décide environ 5 fois moins souvent qu'en sync.

## 1. La question et sa lecture

La thématique ESSAIM est celle d'un groupe qui prend une **décision collective sans chef**, comme un essaim d'abeilles qui choisit un nouveau nid. La fiche ALERTE en donne une version humaine : des voisins qui doivent évacuer pendant une crue.

| idée ESSAIM           | dans ALERTE                                                                                                                       |
| ---------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| sites de nid possibles | les refuges (École des Tilleuls, proche mais en zone basse ; Gymnase des Hauteurs ; trois refuges de plus dans le monde étendu) |
| éclaireuses           | habitants qui observent l'eau, appellent le poste municipal, lisent les messages                                                  |
| danse de recrutement   | messages entre voisins : relais, observation, correction                                                                          |
| quorum                 | chacun part quand **son** seuil est atteint : une confirmation, deux, ou l'eau vue de ses yeux                              |
| information trompeuse  | la rumeur « Pont Central fermé », vraie ou fausse selon le scénario                                                           |

**Contexte commun (exigence B1).** Un habitant a le contexte commun s'il a juste sur **trois faits** : l'état du Pont Central, le bon refuge (encore accessible) et la réalité du danger. L'indicateur `common_context` est la part des habitants qui ont les trois faits justes.

Détails : [architecture.md, section 1](architecture.md). Le monde fictif (documents, habitants, événements scénarisés)
est décrit dans [corpus.md](corpus.md).

## 2. Architecture

```
 OpenJev (superviseur, Laya 1.0, GPU) ◄─HTTP─┐        Groq (cloud, option) ◄─HTTPS─┐
                                             ▼                                     ▼
 Ollama (LLM) ◄─HTTP─► sim (Python) ──► Kafka alerte.events ──┬──► gateway ──WebSocket──► Godot 3D
                        │    ▲                                 │      │   ▲                   │
                        │    └───────── alerte.commands ◄──────┼──────┼───┴───────────────────┘
                        ▼                                      │      ├──► alerte.indicators
                PostgreSQL + pgvector                          │      └──► alerte.dlq (messages invalides)
                (mémoire, RAG, corpus)                         │
                        │                                      └──► Spark Streaming ──► alerte.spark
                        ▼
                data/runs/*.jsonl ──────────────────────────────────► Spark batch ──► data/spark/ (Parquet)
```

Le schéma complet, avec les lieux de stockage, est dans [architecture.md, section 2](architecture.md).

| service                         | rôle                                                                 |
| ------------------------------- | --------------------------------------------------------------------- |
| `sim`                         | la simulation : crue, rues, habitants, horloge, mémoire              |
| `kafka`                       | le bus d'événements (mode KRaft, sans Zookeeper)                    |
| `gateway`                     | valide chaque événement, calcule les indicateurs, relaie vers Godot |
| `ollama`                      | modèles de langage et d'embeddings, en local                         |
| OpenJev (option, autre compose) | superviseur des décisions : une probabilité par action, en un passage (port 8080, sur le GPU) |
| Groq (option, cloud)            | deuxième API de LLM ; `LLM_REPARTITION=local,groq` partage les habitants LLM entre Ollama et Groq |
| `postgres`                    | mémoire des habitants et recherche documentaire (pgvector)           |
| `spark-batch`, `spark-flux` | analyse de tous les runs, et agrégats en direct sur le flux          |
| Godot 4                         | la vue 3D, sur le PC, hors Docker (il a besoin de la carte graphique) |

**Principes :**

- **architecture orientée événements** : les services ne s'appellent pas directement, ils publient et consomment des messages Kafka. On peut ajouter un consommateur, comme Spark, sans toucher à la simulation ;
- **contrat d'événements versionné** `alerte.event/1` ([evenements.md](evenements.md)) : enveloppe commune, champs
  obligatoires par type, validation dans la passerelle, file de lettres mortes `alerte.dlq` ;
- **un même code pour les indicateurs** dans la simulation et dans la passerelle : les deux calculs ne peuvent pas diverger ;
- **tolérance aux pannes** : LLM en échec → règles ; PostgreSQL absent → mémoire en RAM ; API en échec → API suivante ; LLM en retard → décision d'OpenJev ; Kafka bloqué → envoi abandonné après 5 s (le JSONL garde tout).

## 3. Les choix techniques et leurs mesures

Chaque choix est détaillé dans [architecture.md, section 3](architecture.md) : options envisagées, décision, mesures.

| choix                      | options envisagées                                         | décision                                               | mesure principale                                                                                                                                                 |
| -------------------------- | ----------------------------------------------------------- | ------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| transport des événements | WebSocket direct, Redis pub/sub, Kafka                      | **Kafka + passerelle WebSocket**                  | 8 967 événements pour le run à 100 habitants, pic de 358 dans la même seconde ; Spark branché sans modifier la simulation                                    |
| mode d'exécution          | async, sync                                                 | **async par défaut, sync pour les expériences** | décisions LLM par agent et par run : 1,1 en async contre 5,9 en sync (médianes, 58 et 12 runs) ; runs à règles identiques événement par événement en sync |
| moteur des habitants       | tout LLM, tout règles, hybride                             | **hybride, 20 LLM sur 100**                       | le GPU traite environ 45 appels/min ; 20 agents LLM en demandent jusqu'à 33                                                                                      |
| modèles                   | API distantes, Ollama local ; deux familles ou deux tailles | **Ollama, qwen2.5 7b et 0.5b**                    | 41 → 3 tokens/s si la mémoire vidéo déborde ; croyances sans source : 13/28 décisions (0.5b) contre 3/36 (7b)                                                |
| mémoire et RAG            | RAM, base vectorielle dédiée, PostgreSQL + pgvector       | **PostgreSQL + pgvector**                         | rappel d'un souvenir pertinent dans les 3 premiers : 90 % (mots + sens) contre 17 % (mots seuls)                                                                  |
| orchestration de l'agent   | boucle maison, framework multi-agents, LangGraph            | **LangGraph** pour l'ordre des étapes            | runs à règles inchangés après l'ajout du graphe ; chemin tracé dans chaque `agent.think`                                                                   |
| historique                 | Kafka seul, base seule, JSONL                               | **un JSONL par run**                              | Spark relit 797 Mo et 1 074 348 événements en 95 s ; rejeu sans LLM                                                                                             |
| supervision des décisions  | LLM seul, OpenJev seul, OpenJev d'abord puis LLM            | **OpenJev d'abord, LLM si doute, OpenJev en secours** | p95 d'une décision 21 s au lieu de 50 à 99 s avec le LLM seul ; OpenJev décide seul dans 5 à 8 % des cas (runs 7c5ce863, 7721db0c, e817faf9) |
| API des LLM                | Ollama seul, Ollama + Groq                                  | **Ollama + Groq** pour 56 habitants LLM           | Groq ne sert que 8 à 11 appels par run : il refuse souvent la sortie JSON (http 400) et l'appel bascule sur Ollama                                        |
| règle de l'eau             | `prudent`, `realiste`, `strict` 10/20 cm, `strict` 5 cm     | **`strict` 5 cm par défaut**                      | hauteur d'eau maximale sous un habitant qui marche : 5 cm (20 cm avant) ; personne ne traverse la rivière hors du pont (run e817faf9)                 |

## 4. Les agents

### Le LLM n'est pas l'agent

Le **modèle** est une fonction : du texte en entrée, du texte en sortie. L'**agent** est le code Python qui l'entoure :
il observe le monde, se souvient, cherche des documents, appelle le modèle, vérifie la réponse, agit, puis recommence.

### La boucle de décision ([sim/graphe.py](../sim/graphe.py))

```
START ──► observer ──┬── rien à décider ──────────────────────────────────────► END
                     ├── agent à règles ──────────────────► regles ──► agir ──► END
                     └── agent LLM ──► se_souvenir ──► decider ──┬── réponse invalide ──► regles
                                       (RAG)                     └── réponse valide ──► croire ──► agir
```

Chaque décision publie le chemin suivi dans le graphe, ce que le RAG a retrouvé et la justification du LLM. On peut donc expliquer après coup comment un habitant a décidé : c'est ce que montre l'inspecteur d'agent dans Godot.

### Qui pense avec un LLM

Le **grand modèle** (7b) va aux habitants dont le rôle demande de **juger** : Karim se souvient de la crue de 2019 (une crue fictive du passé du quartier, décrite dans le [corpus](corpus.md)), Salma vérifie l'émetteur et la date. Le **petit modèle** (0.5b) va à ceux qui **relaient** : Adam, Hiba. Les habitants dont le comportement se résume à un seuil clair restent à **règles**. Au-delà des 12 de la fiche, 16 voisins générés ont un LLM. Tout se règle dans `.env` (`LLM_AGENTS`, `LLM_EXTRA`, `LLM_BIG`, `LLM_SMALL`).
Pour les vidéos, `LLM_EXTRA=46` : 56 habitants LLM, 28 sur Ollama (`qwen2.5` 7b / 0.5b) et 28 sur Groq (`gpt-oss-120b` / `qwen3`).

**Supervision par OpenJev** (`LLM_SUPERVISEUR=openjev`). OpenJev répond d'abord, avec une probabilité par action. Si son
action est valide et que sa probabilité atteint 0,35, elle est appliquée sans appel au LLM. Sinon le LLM de l'habitant a
20 s ; s'il tarde ou répond mal, la décision d'OpenJev est appliquée et un incident `llm_retard` est publié. Le champ
`supervision` de `agent.think` dit quel chemin a été suivi ([evenements.md](evenements.md)).

### Mémoire

Trois niveaux, dans PostgreSQL ([memoire_postgresql.md](memoire_postgresql.md)) :

- **individuelle** : le journal de chaque habitant, jamais un souvenir postérieur à l'heure de sa réflexion ;
- **partagée** : les messages reçus, entrés dans le journal à l'heure où ils sont lus ;
- **collective** : ce que dit le groupe du quartier, avec ses sources, si l'habitant y est inscrit et que le réseau passe.

Le RAG mêle les **mots** (plein texte en français) et le **sens** (embeddings `nomic-embed-text` dans pgvector).

### Les garde-fous

| le LLM décide                                 | le code garantit                                                                                                |
| ---------------------------------------------- | --------------------------------------------------------------------------------------------------------------- |
| ce que l'habitant croit (pont, refuge, danger) | ce qu'il **peut** savoir : seulement les messages déjà arrivés à son heure simulée (C6)              |
| son niveau de risque et son action             | que l'action est possible : pas de traversée dans 50 cm d'eau, pas d'escaliers pour qui ne peut pas en prendre |
| son itinéraire préféré                     | le chemin réel (Dijkstra sur le plan des rues)                                                                 |
| sa justification et son message                | la remise du message aux bons contacts, avec un délai                                                          |

Autres garde-fous : réponse en **JSON suivant un schéma imposé**, détection des **sorties de rôle** (« en tant qu'IA… »), signalement des **croyances sans source** et des **dangers ignorés** (« pas de danger » avec 30 cm d'eau ou plus, voir section 6.4). En cas d'échec, un incident `llm.incident` est tracé et l'habitant repasse sur
ses règles pour ce tour.

## 5. Les indicateurs d'émergence

Calculés en flux, à chaque événement, par [sim/indicators.py](../sim/indicators.py). Chacun garde l'événement qui l'a
produit (traçabilité, F6).

| indicateur                            | question                                                                            |
| ------------------------------------- | ----------------------------------------------------------------------------------- |
| `common_context`                    | quelle part des habitants a juste sur les trois faits clés ?                       |
| `convergence_refuge`                | le groupe vise-t-il le même refuge ? (un groupe peut être d'accord et se tromper) |
| `exact_bridge`                      | quelle part a juste sur l'état du pont ?                                           |
| `safe`, `sheltered`, `victims`  | combien sont au refuge, à l'abri ailleurs, victimes ?                              |
| `depart_delay_avg`, `wet_avg_min` | quand part-on, combien de temps passe-t-on dans l'eau ?                             |
| `rumor_relays_before_correction`    | combien de fois la rumeur est-elle relayée avant d'être corrigée ?               |

Ils s'affichent en direct dans Godot, sont publiés dans `alerte.indicators` et sont écrits dans `run.end`.

## 6. Résultats

### 6.1 Étude des paramètres (105 runs à règles)

21 configurations × 5 graines, 100 habitants, mode sync ([analyse_parametres.md](analyse_parametres.md)).

1. **L'heure de l'alerte est le premier facteur.** En crue lente : 98 % au refuge avec une alerte à 09:01, 96 % à 09:05, 25 % à 09:20. En crue éclair, personne n'atteint un refuge, quelle que soit l'heure.
2. **Les habitants partent 7 à 8 minutes après l'alerte**, quelle que soit la crue : préparation, confirmation, famille.
3. **Toutes les victimes sont des personnes qui ne peuvent pas monter à l'étage.**
4. **La rumeur n'a aucun effet sur les agents à règles** : ils font peu confiance à un message anonyme. Son effet est à chercher du côté des agents LLM.
5. **Une information juste peut devenir fausse** : les habitants partis tôt n'apprennent jamais que le pont a fermé.

### 6.2 La scène de la rumeur (runs avec de vrais LLM)

Deux runs analysés en détail, avec un protocole écrit avant de lancer la simulation :

|                                             | scène à 30 ([scene_rumeur.md](scenes/scene_rumeur.md)) | scène à 100 ([scene_rumeur_100.md](scenes/scene_rumeur_100.md)) |
| ------------------------------------------- | ------------------------------------------------------: | ---------------------------------------------------------------: |
| habitants (dont LLM, `qwen2.5:7b`)        |                                                  30 (2) |                                                         100 (20) |
| au refuge à 10:00                          |                                                      12 |                                                               18 |
| à l'abri hors refuge                       |                                                      18 |                                                               76 |
| restés chez eux                            |                                                       0 |                                             3 (tous avec un LLM) |
| victimes                                    |                                                       0 |                                                                3 |
| décisions LLM                              |                                                      25 |                                                              334 |
| dont « changer d'itinéraire » sans effet |                                                      20 |                                                              266 |

Ce qu'on observe :

- **le RAG fait ressortir la rumeur** : à 09:10, elle n'est plus dans les derniers messages d'Adam, mais le RAG la retrouve dans ses souvenirs, et Adam croit le pont fermé ;
- **les sources de confiance comptent** : Inès (règles) ignore le message anonyme ; Maya croit Adam, en qui elle a confiance ;
- **une justification convaincante ne prouve pas la cause** : à 09:10, Adam cite Inès et croit le pont fermé, alors que le message d'Inès disait « ouvert ». Des tests contrefactuels ([scene_rumeur.md](scenes/scene_rumeur.md)) le montrent : la formulation des actions dans le prompt change la décision (de 8 ou 9 essais sur 10 à 0 ou 1).

### 6.3 Les LLM en conditions réelles

Sur 97 runs contenant des décisions de vrais LLM ([bilan_problemes.md](bilan_problemes.md)) : 600 croyances sans source,
181 réponses illisibles, 118 réponses invalides, 50 délais dépassés. La médiane des latences moyennes est d'environ 28 s. Grâce au repli sur les règles, aucun de ces incidents n'arrête la simulation.

### 6.4 L'eau monte, mais l'agent ne croit pas au danger

**Observation.** En regardant les vidéos filmées par les yeux d'un habitant, nous avons remarqué que l'eau monte devant lui, mais qu'il déclare parfois qu'il n'y a pas de danger imminent, alors qu'il est en danger ou sur le point de l'être.

**Vérification dans les enregistrements.** À chaque décision, la simulation enregistre l'eau que l'habitant voit devant lui (`eau_vue_cm`) et la réponse complète du LLM, dont sa croyance `danger_imminent`. Nous les avons comparées.

*Adam (A06), l'habitant suivi dans la vidéo de la scène à 30* (`data/runs/scene_rumeur.jsonl`) :

| heure          | eau devant chez lui |    montée | « danger imminent » selon le LLM | risque déclaré | action choisie                 |
| -------------- | ------------------: | ---------: | ---------------------------------- | ---------------: | ------------------------------ |
| 09:09          |                6 cm | 6,4 cm/min | non                                |               75 | changer d'itinéraire          |
| 09:10          |               12 cm | 6,0 cm/min | **non**                      |               75 | changer d'itinéraire          |
| 09:11          |               18 cm | 5,6 cm/min | **non**                      |               60 | changer d'itinéraire          |
| 09:12          |               23 cm | 5,2 cm/min | oui (« danger immédiat »)       |               80 | changer d'itinéraire          |
| 09:13 à 09:24 |         28 à 59 cm |            | oui                                |         85 à 90 | changer d'itinéraire (6 fois) |
| 09:28          |               60 cm |            | oui                                |               85 | partir                         |

Deux incohérences apparaissent :

- **la croyance contredit l'observation et le risque** : à 09:10, Adam voit 12 cm d'eau qui monte de 6 cm par minute, déclare un risque de 75 sur 100, et répond pourtant « pas de danger imminent » ;
- **la croyance contredit l'action** : à partir de 09:12, il croit au danger immédiat, mais choisit 7 fois de suite « changer d'itinéraire » alors qu'il est encore chez lui, ce qui n'a aucun effet. Il ne part qu'à 09:28, avec 60 cm d'eau devant sa porte, et doit s'abriter dans le bâtiment le plus proche une minute plus tard.

*La scène à 100 habitants* (`data/runs/scene_rumeur_100.jsonl`) montre que ce n'est pas un cas isolé :

- **73 des 334 décisions LLM** sont prises avec au moins 20 cm d'eau devant l'habitant, et une croyance « pas de danger imminent ». Dans **65** d'entre elles, l'eau atteint ou dépasse **30 cm**, le seuil à partir duquel la simulation considère qu'une personne dehors est en danger. Elles concernent 7 des 20 habitants LLM, tous chez eux ou en train de se préparer.
- **Le cas le plus grave est Voisin 79** (LLM). De 09:10 à 09:12, il voit 19 puis 30 cm d'eau, croit qu'il n'y a pas de danger imminent, et hésite entre « partir » et « changer d'itinéraire ». À 09:14, il s'abrite dans le bâtiment le plus proche. À 09:19, il est en détresse : 50 cm d'eau au rez-de-chaussée, et il ne peut pas monter à l'étage. Il est **victime à 09:34**.

**Ce que cela montre.** La croyance du LLM sur le danger n'est pas reliée de façon fiable à ce qu'il observe, ni au risque qu'il déclare lui-même, ni à l'action qu'il choisit. Le code vérifie que l'action est possible, mais il **ne
vérifie pas que la croyance est cohérente avec l'eau observée** : il l'enregistre telle quelle.

**Limites.** Ce sont des constats sur deux runs, pas une mesure de cause : nous n'avons pas rejoué ces décisions en changeant l'eau observée. Pour Adam, la simulation ne le compte pas en détresse, car il peut monter à l'étage. Le seuil de 30 cm est une valeur de maquette (section 11).

**Correction : un garde-fou ajouté après ces constats.** Quand un habitant voit 30 cm d'eau ou plus (`DANGER_DEPTH`) et que le LLM répond « pas de danger imminent », la simulation publie maintenant un incident `llm.incident` de sorte
`danger_ignored` (`sim/agents.py`, fonction `danger_ignore`, testée dans `tests/test_unitaires.py`). C'est le même principe que pour les croyances sans source.

- **Il signale, il ne corrige pas** : la décision du LLM est gardée telle quelle. Les nouveaux runs restent donc
  comparables aux anciens, et le problème est compté automatiquement, avec les autres incidents, dans `run.end`.
- **Les scènes déjà enregistrées ne changent pas** : elles ont été faites avant ce garde-fou, et n'ont donc pas ces incidents.
- **Variante non faite** : forcer la croyance à « danger » dans ce cas. Les habitants partiraient sans doute plus tôt, mais
  le comportement changerait, et il faudrait refaire les expériences comme une nouvelle série.

### 6.5 Une croyance fausse doit avoir des conséquences : réflexes face à l'eau (17 décembre 2026)

**Constat dans la vidéo de rendu** (run `dabca3d3`, crue rapide, 100 habitants, 20 LLM) : 39 au refuge, 58 à l'abri hors refuge, **0 victime**,
et **un seul habitant en danger** pendant tout le run, alors que le LLM a répondu 20 fois « pas de danger » avec 30 cm d'eau ou plus
(`danger_ignored`). La cause est dans le code, pas dans les LLM : tous les habitants avaient les **mêmes réflexes parfaits**, quoi qu'ils croient.
Au sec, ils refusaient toute rue où ils voyaient 20 cm d'eau (`SAFE_DEPTH`) ; à 30 cm sous les pieds (`DANGER_DEPTH`), ils entraient dans
le bâtiment le plus proche, toujours sûr. Une croyance fausse sur le danger n'avait donc **aucune conséquence**, ce qui empêche de mesurer
ce que la question du projet demande : l'effet des croyances sur les comportements.

**Changement** (`REGLES_EAU=realiste`, la valeur par défaut jusqu'au 20/12/2026, remplacée depuis par `strict`, section 6.8 ; `prudent` redonne exactement l'ancien comportement) :

| règle | avant (`prudent`) | maintenant (`realiste`) |
| --- | --- | --- |
| A. demi-tour devant une rue inondée | 20 cm, pour tous | 20 cm si l'habitant croit au danger ; **40 cm** s'il n'y croit pas |
| A. quitter la rue pour un bâtiment | 30 cm, pour tous | 30 cm s'il croit au danger ; **45 cm** s'il n'y croit pas |
| B. bâtiment le plus proche | toujours sûr | **de plain-pied dans 30 % des cas** : en danger à partir de 70 cm d'eau (`FLAT_DANGER`), victime après 15 min |
| C. téméraires | aucun | **10 % des habitants** gardent les seuils de 40 / 45 cm même en croyant au danger |

Les tirages de B et C sont fixes (calculés à partir de l'identifiant de l'habitant, `agents.trait`) : ils ne touchent pas au générateur
aléatoire du run, et le même habitant est téméraire à chaque run. Un nouvel indicateur `exposed` compte les habitants qui ont été en danger
au moins une fois (l'indicateur `distress` ne donnait que ceux qui l'étaient encore). Le seuil de 70 cm pour un adulte valide dans un
bâtiment de plain-pied a été choisi après un premier essai à 50 cm (le seuil des personnes qui ne peuvent pas monter l'escalier) :
à 50 cm, des adultes valides devenaient victimes dans 50 à 60 cm d'eau à l'intérieur, ce qui n'est pas crédible.

**Effet sur les agents à règles** (pas de LLM, mode sync, 100 habitants, alerte à 09:30, graines 1 à 3) :

| crue | règles | au refuge | ont été en danger | victimes |
| --- | --- | ---: | ---: | ---: |
| lente | prudent | 23 à 26 | 5 à 7 | 1 |
| lente | realiste | 24 à 28 | 15 à 18 | 2 |
| rapide | prudent | 0 | 15 à 20 | 3 |
| rapide | realiste | 7 | 24 à 28 | 4 à 5 |
| eclair | prudent | 0 | 5 à 10 | 5 |
| eclair | realiste | 0 | 20 à 25 | 14 |

Le nombre de victimes suit maintenant la vitesse de la crue. Chez les agents à règles, la règle A change peu de chose : un agent à règles qui
marche est parti parce qu'il croyait au danger. Les nouvelles victimes viennent surtout du bâtiment de plain-pied (B).

**Effet sur les agents LLM** (run `efdcf45c`, mêmes réglages que la vidéo, `realiste`) : **7 des 20 habitants LLM** se sont retrouvés dehors
dans 30 cm d'eau ou plus **alors qu'ils croyaient qu'il n'y avait pas de danger** (A05, A06, A13, A18, A79, A84, A95), contre 2 habitants LLM
qui y croyaient. 28 habitants ont été en danger au moins une fois (1 dans `dabca3d3`), 2 sont victimes (deux personnes qui ne peuvent
pas monter à l'étage), 11 sont au refuge et 86 à l'abri hors refuge. Les incidents `danger_ignored` (37) ont maintenant une conséquence visible.

**Limites.** Un seul run LLM de chaque côté : la baisse des arrivées au refuge (39 → 11) n'est pas attribuable à la règle seule, les
décisions des LLM changeant d'un run à l'autre. Les seuils de 40, 45 et 70 cm et les pourcentages de 10 et 30 % sont des valeurs de maquette.
L'étude des paramètres (section 6.1) a été faite avec les anciens réflexes (`prudent`) ; elle reste juste pour ces règles-là.

### 6.6 Situations presque identiques, résultats différents

**D'où vient cette analyse.** L'enseignant a conseillé la vidéo *L'étrange science de la mode des prénoms* (chaîne
Fouloscopie) pour analyser les résultats, avec cette consigne : imaginer des situations où les comportements sont presque
identiques, et regarder ce qui change dans le résultat collectif. Nous l'avons appliquée à nos simulations.

**Protocole.** 100 habitants, tous à règles (sans LLM, pour isoler l'effet du hasard), pont fermé à 09:20, crue rapide,
rumeur à 09:20, réflexes `REGLES_EAU=realiste`.

- **Série A :** la même situation, avec l'alerte à 09:05, rejouée avec 20 graines. Les règles, le quartier et les 12 habitants de la fiche sont identiques. Seuls changent les tirages au hasard : voisins générés, délais de lecture des messages, téléphone en silencieux.
- **Série B :** les mêmes 20 graines, avec l'alerte **une minute plus tard** (09:06).

Commande : `python tools/etude_parametres.py presque` (runs dans `data/etude_presque/`, non versionnés, régénérables).

| mesure (20 runs) | série A : alerte 09:05 | série B : alerte 09:06 |
| --- | --- | --- |
| au refuge | 18,9 ± 3,3 (13 à 23) | 11,8 ± 1,4 (9 à 15) |
| à l'abri ailleurs (étage, bâtiment proche) | 81,0 ± 3,3 (77 à 87) | 88,2 ± 1,4 (85 à 91) |
| victimes | 4,7 ± 0,9 (3 à 6) | 6,0 ± 1,4 (4 à 8) |
| exposés à l'eau (en danger au moins une fois) | 25,2 ± 4,2 (19 à 32) | 28,3 ± 2,9 (23 à 34) |
| départ moyen (min après 09:00) | 11,6 ± 0,1 (11,3 à 11,9) | 12,4 ± 0,1 (12,2 à 12,7) |

**Observation 1 : le même comportement moyen, des bilans différents.** Dans la série A, le départ moyen ne varie
presque pas d'un run à l'autre (11,3 à 11,9 min). Pourtant, le nombre d'habitants au refuge va de 13 à 23, et celui des
exposés de 19 à 32. Le résultat collectif dépend de l'ordre des rencontres : qui reçoit le message en premier, qui
remplit l'école, qui passe dans une rue juste avant que l'eau la coupe. **Un run unique ne suffit donc pas à conclure**,
d'où les 5 à 20 graines par configuration dans nos études.

**Observation 2 : le même habitant n'a pas toujours le même sort.** Sur les 20 runs de la série A, avec exactement le même
profil, Karim (A04) arrive au refuge 15 fois, Rami (A08) 12 fois, Salma (A05) 8 fois et Nora (A03) 5 fois. D'autres ont
un sort presque fixé par leur profil : Omar (A10) arrive 20 fois sur 20, tandis que Yassine (A02) et Maya (A07)
n'arrivent jamais. Le profil donne une tendance. Ce qui arrive à chacun dépend aussi des autres.

**Observation 3 : une minute de retard, un bilan nettement moins bon.** Avec la même graine, l'alerte une minute plus
tard réduit les arrivées au refuge dans **19 runs sur 20**, de 18,9 à 11,8 en moyenne (−37 %). Il y a 1,3 victime de
plus en moyenne, et 12 habitants sur 100 (de 6 à 23) changent de sort, alors que le départ moyen ne recule que de
0,8 min. Les changements les plus fréquents :
- un habitant qui arrivait au refuge doit s'abriter en route ;
- un habitant abrité devient victime.

La réponse n'est donc pas proportionnelle au changement : un petit retard fait passer de nombreux départs après le moment où les rues
deviennent impraticables. Cette explication est **une hypothèse** : nous n'avons pas mesuré, habitant par habitant,
l'heure à laquelle son chemin a été coupé.

**Observation 4 : croire la même chose n'amène pas au même endroit.** Comme un prénom qui devient à la mode, un refuge
attire d'autant plus qu'on en parle. Mais ici, ce choix commun se heurte à une limite physique. Évolution des croyances dans la série A (habitants sur 100 qui visent chaque refuge, moyenne des 20 runs) :

| heure | Collège | Église | École (7 places) | Gymnase | aucun refuge |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 09:05 | 45 | 43 | 0 | 12 | 0 |
| 09:15 | 44 | 40 | 5 | 12 | 0 |
| 09:25 | 35 | 24 | 20 | 8 | 12 |
| 10:00 | 31 | 22 | 19 | 8 | 20 |

- **Le Collège** est le refuge le plus cité dans 19 runs sur 20. Pourtant, il reçoit 0 à 5 habitants : il est sur l'autre rive, et le pont ferme à 09:20.
- **L'École** est le seul refuge de la rive sud. Les croyances basculent vers elle après 09:15, jusqu'à 20 habitants, alors qu'elle n'a que 7 places : elle est pleine dans 19 runs sur 20, entre 09:21 et 09:37.
- **Ensuite, un habitant sur cinq** ne croit plus à aucun refuge.

Le contexte commun mesure ce que les habitants croient. Cette expérience montre qu'il faut le lire avec la capacité réelle des refuges.

**Limites.** Ce sont des agents à règles, dans une seule situation. Avancer l'alerte d'une minute change aussi l'ordre des
tirages au hasard : les paires « même graine » ne sont pas parfaitement contrôlées. L'effet moyen est en revanche
constant (19 runs sur 20). La même expérience avec des agents LLM est dans la section 6.7.

### 6.7 La même expérience avec des agents LLM

**Protocole.** La même situation que la section 6.6, avec la configuration par défaut : 20 habitants pensent avec un LLM (A04, A05, A06, A11 et 16 voisins ; `qwen2.5:7b` et `qwen2.5:0.5b` sur la carte graphique, température 0,7), et les 80 autres suivent leurs règles. La mémoire est en RAM, sans PostgreSQL. Un run dure 6 à 12 minutes, d'où moins de runs qu'avec les règles :

- **même graine rejouée 4 fois** : tout est identique, y compris les tirages au hasard de la simulation ; seules les réponses du LLM peuvent changer ;
- **graines 1 à 5**, alerte à 09:05 ;
- **les mêmes graines**, alerte à **09:06**.

Commande : `python tools/etude_parametres.py presque_llm` (runs dans `data/etude_presque_llm/`, non versionnés).

| mesure | même graine, 4 fois (09:05) | graines 1 à 5 (09:05) | graines 1 à 5 (09:06) |
| --- | --- | --- | --- |
| au refuge | 40,8 ± 3,3 (37 à 44) | 41,4 ± 1,8 (39 à 43) | 34,8 ± 5,6 (28 à 43) |
| à l'abri ailleurs | 58,8 ± 3,1 (56 à 63) | 58,0 ± 2,0 (56 à 61) | 64,2 ± 4,8 (57 à 70) |
| victimes | 3,8 ± 1,3 (2 à 5) | 3,2 ± 0,8 (2 à 4) | 4,4 ± 1,1 (3 à 6) |
| exposés à l'eau | 19,2 ± 1,3 (18 à 21) | 18,4 ± 2,6 (15 à 22) | 20,4 ± 2,5 (17 à 24) |
| départ moyen (min après 09:00) | 9,8 ± 0,3 (9,5 à 10,1) | 9,7 ± 0,3 (9,4 à 10,1) | 10,2 ± 0,2 (10,0 à 10,4) |

**Observation 1 : sans rien changer, le LLM suffit à changer le bilan.** Avec les règles seules, la même graine redonne
exactement le même run : c'est ce que vérifie le test de reproductibilité. Avec les LLM, la même graine rejouée 4 fois
donne 37 à 44 habitants au refuge et 2 à 5 victimes. Entre deux répétitions, **21 habitants sur 100 en moyenne** (14 à
26) n'ont pas le même sort. Cette variation est aussi grande que celle obtenue en changeant de graine (39 à 43 au
refuge) : le hasard des réponses du LLM pèse autant que tout le hasard de la simulation.

**Observation 2 : le hasard du LLM se propage aux habitants à règles.** Sur les 4 répétitions, 36 habitants n'ont
pas toujours le même sort. **Seuls 11 sont des agents LLM ; les 25 autres suivent des règles fixes.** Leurs règles
n'ont pas changé : ce sont les messages reçus des agents LLM, et les places déjà prises dans les refuges, qui changent
leur parcours. C'est l'émergence au sens de la fiche : une variation individuelle devient un résultat collectif différent.

**Observation 3 : une minute de retard, un effet moins net qu'avec les règles.** Avec l'alerte à 09:06, il y a moins
d'arrivées au refuge dans 4 runs sur 5, de 41,4 à 34,8 en moyenne. Il y a aussi un peu plus de victimes (4,4 contre 3,2).
Mais 22 habitants changent de sort d'une paire à l'autre, presque autant qu'entre deux répétitions identiques (21). À
l'échelle d'un run, on ne peut donc pas séparer l'effet de la minute de celui du LLM. Avec les règles, la même minute
changeait le sort de 12 habitants, sans aucun bruit de fond (section 6.6). Avec 5 paires, la tendance va dans le même
sens, mais elle ne suffit pas à la démontrer.

**Observation 4 : avec 20 agents LLM, deux fois plus d'habitants arrivent au refuge.** La population est la même que
dans la section 6.6, et seul le moteur de 20 habitants change. On compte pourtant environ 41 arrivées au refuge contre 19,
et des départs plus précoces (9,7 contre 11,6 min après 09:00). L'École est pleine dans tous les runs, mais plus tôt
(entre 09:11 et 09:27, contre 09:21 à 09:37). Les agents LLM partent plus tôt et prennent les places : la course aux
refuges commence plus vite. Il s'agit d'**une seule situation** ; ce n'est pas une comparaison contrôlée règles / LLM
(section 11.2).

**Coût et incidents.** Il y a eu environ 145 appels au LLM par run. Sur les 13 runs, on compte 147 croyances sans
source, 79 réponses illisibles (rattrapées par les règles) et **84 incidents `danger_ignored`** : un agent LLM voit
30 cm d'eau ou plus et répond « pas de danger » (section 6.4).

**Limites.** Il n'y a que 4 et 5 runs par série, un seul modèle (qwen2.5) avec une seule température, et une seule
situation. La mémoire était en RAM : les runs avec PostgreSQL, plus lents, n'ont pas été refaits. Ces résultats
décrivent ce qui s'est passé ; il faudrait plus de runs pour mesurer précisément l'effet de la minute avec des LLM.

### 6.8 Supervision OpenJev et règle stricte de l'eau (20-21 décembre 2026)

Runs à 100 habitants, dont 56 LLM (Ollama + Groq), supervisés par OpenJev :

| run | règle de l'eau | `seul` / `escalade` / `secours` | décision : moyenne, p95 | refuge / abri / victimes |
|---|---|---|---|---|
| 7c5ce863 | `realiste` | 29 / 170 / 123 | 11,6 s, 20,5 s | 60 / 39 / 1 |
| 7721db0c | `strict` 10/20 cm | 18 / 112 / 224 | 13,4 s, 21,1 s | 22 / 76 / 0 |
| e817faf9 | `strict` 5 cm | 27 / 162 / 213 | 11,7 s, 21,0 s | 22 / 76 / 1 |
| 06b9d9b6 (vidéo du rendu) | `strict` 5 cm | 18 / 7 / 160 | 25,4 s, 51,3 s | 22 / 77 / 1 |

- Avec la supervision, une décision arrive presque toujours avant le délai de 20 s ; le LLM seul met 19 à 35 s en moyenne
  (p95 de 50 à 99 s).
- OpenJev doute souvent (18 à 35 % sur l'action choisie) : il décide seul dans 5 à 8 % des cas.
- La règle stricte vide les rues : moins d'habitants atteignent un refuge (22 au lieu de 60), presque tous les autres
  s'abritent dans le bâtiment le plus proche. La victime du run e817faf9 (A99) ne pouvait pas monter d'escaliers.
- Le run 06b9d9b6 est celui de la vidéo : Godot, l'enregistrement et les LLM partageaient la carte graphique, et le run
  passait en ×20 puis ×60. Les LLM ont donc presque toujours tardé : 160 décisions sur 185 sont des secours d'OpenJev.
- Ces chiffres viennent d'un seul run par réglage : ils décrivent, ils ne prouvent pas.

### 6.9 Règles ou LLM : la comparaison contrôlée (21 décembre 2026)

Les sections 6.2 à 6.8 décrivent des runs uniques. Ici, on **mesure** ce que le LLM change, toutes choses égales par ailleurs,
puis on cherche **pourquoi**.

**Méthode.** 10 graines (1 à 10), et pour chaque graine un run par bras : même quartier, même population, même crue (lente),
alerte à 09:10, rumeur « pont fermé » à 09:03, pont réellement fermé à 09:20, règle de l'eau `strict`, mode sync, mémoire en RAM.
Seul change le « cerveau » de **20 habitants** (A04, A05, A06, A11 et 16 voisins répartis dans la population) : `qwen2.5`
7b (un sur deux) ou 0.5b, en local avec Ollama et sans supervision, dans le bras « LLM » ; leurs règles dans le bras « règles ».
Les 80 autres suivent toujours leurs règles. Le choix des 20 et la population ne dépendent que de la graine : les runs sont **appariés**.
Statistiques : écart moyen par graine avec son intervalle de confiance à 95 % (Student, apparié) ; p du test exact des signes
apparié (les 2^10 permutations) ; p corrigé de Holm pour les 15 tests du tableau. Ces calculs sont testés dans `tests/test_unitaires.py`.
Commande : `python tools/etude_parametres.py controle run` (environ 5 min par run LLM sur la RTX 5070, 30 s par run à règles).
Les 50 runs sont publiés en archive avec la release `rendu-final` du dépôt GitHub.

| mesure (moyenne par run) | règles | LLM | écart [IC 95 %] | graines LLM > / < règles | p Holm |
|---|---|---|---|---|---|
| **toute la population** : au refuge (/100) | 8,9 | 42,4 | +33,5 [+28,8 ; +38,3] | 10 / 0 | 0,029 |
| victimes | 2,0 | 1,5 | −0,5 [−1,0 ; +0,0] | 1 / 6 | 0,63 |
| départ moyen (min après 09:00) | 16,6 | 12,7 | −3,9 [−4,3 ; −3,4] | 0 / 10 | 0,029 |
| contexte commun moyen | 0,190 | 0,200 | +0,01 [−0,01 ; +0,03] | 6 / 4 | 0,63 |
| **les 20 habitants concernés** : au refuge | 2,1 | 15,2 | +13,1 [+11,7 ; +14,5] | 10 / 0 | 0,029 |
| départ moyen (min après 09:00) | 16,2 | 9,2 | −6,9 [−7,9 ; −5,9] | 0 / 10 | 0,029 |
| ont cru le pont fermé à un moment | 3,4 | 12,8 | +9,4 [+7,3 ; +11,5] | 10 / 0 | 0,029 |
| victimes | 1,0 | 0,2 | −0,8 [−1,1 ; −0,5] | 0 / 8 | 0,047 |
| **les 80 autres** (toujours en règles) : au refuge | 6,8 | 27,2 | +20,4 [+16,2 ; +24,7] | 10 / 0 | 0,029 |
| dont les 11 qui vivent avec un agent LLM | 0,9 | 8,5 | +7,6 [+6,8 ; +8,4] | 10 / 0 | 0,029 |
| dont les 69 sans lien de foyer | 5,9 | 18,7 | +12,8 [+8,9 ; +16,7] | 10 / 0 | 0,029 |

Avec 10 graines, le plus petit p possible du test des signes est 0,002 ; après la correction de Holm pour 15 tests, 0,029.
Tableau complet (15 mesures) : `python tools/etude_parametres.py controle`.

**Le contrôle : des règles aussi rapides que le LLM.** Le LLM fait partir plus tôt. Est-ce son raisonnement qui compte, ou
seulement sa vitesse ? Trois bras de plus gardent les 20 mêmes habitants en règles, mais en règles plus réactives (dose croissante) :

| bras (les 20 habitants concernés) | au refuge (/100) | départ des 20 (min) | les 20 : au refuge | les 80 autres : au refuge | LLM − bras, au refuge [IC 95 %] | p | LLM − bras, les 80 autres [IC 95 %] | p |
|---|---|---|---|---|---|---|---|---|
| règles du profil | 8,9 | 16,2 | 2,1 | 6,8 | +33,5 [+28,8 ; +38,3] | 0,002 | +20,4 [+16,2 ; +24,7] | 0,002 |
| sans confirmation ni observation locale | 9,1 | 16,0 | 2,3 | 6,8 | +33,3 [+28,4 ; +38,2] | 0,002 | +20,4 [+16,0 ; +24,8] | 0,002 |
| **et seuil de risque à 20** | **42,5** | 7,4 | 19,4 | 23,1 | **−0,1 [−4,8 ; +4,6]** | 1,00 | +4,1 [−0,3 ; +8,5] | 0,07 |
| seuil 0 (départ immédiat) | 45,7 | 5,5 | 20,0 | 25,7 | −3,3 [−7,7 ; +1,1] | 0,13 | +1,5 [−2,8 ; +5,8] | 0,51 |
| **LLM** | 42,4 | 9,2 | 15,2 | 27,2 | | | | |

**Ce qu'on lit**

- **Le LLM fait partir plus tôt, et c'est ce qui compte.** Les 20 habitants LLM partent 7 minutes plus tôt que les mêmes
  habitants en règles. Avec une crue et la règle stricte de l'eau, ces minutes décident de tout : en règles, presque tout
  le monde finit abrité dans le bâtiment le plus proche (91 sur 100).
- **Une règle simple fait aussi bien.** Ce ne sont pas les confirmations qui retiennent les règles (les supprimer ne change
  rien), c'est le **seuil de risque**. Avec un seuil à 20, les mêmes 20 habitants atteignent le même bilan que le LLM
  (42,5 contre 42,4 au refuge, écart −0,1 [−4,8 ; +4,6]). **Dans ce modèle, l'avantage du LLM s'explique entièrement par
  sa vitesse de décision**, pas par la qualité de son raisonnement. C'est le résultat le plus utile de l'étude : pour
  ce critère, un seuil bien réglé suffit, sans le coût d'un LLM (135 appels et 7,4 s par décision).
- **L'effet se propage au-delà des 20.** Les 80 habitants qui n'ont jamais de LLM arrivent 4 fois plus souvent au refuge.
  Ce n'est pas seulement la famille qui part ensemble : les 69 habitants sans lien de foyer gagnent eux aussi 12,8
  arrivées. Les départs précoces de quelques-uns font partir leurs voisins : c'est l'émergence que cherche la thématique ESSAIM.
- **Une piste, pas un résultat : le LLM entraîne un peu plus ses voisins.** À bilan total égal, les règles rapides mettent
  plus des 20 à l'abri (19,4 contre 15,2) et le LLM plus des 80 autres (27,2 contre 23,1, p = 0,07, non significatif).
  Les 20 agents LLM envoient 3 fois plus de messages que les règles rapides (132 contre 41 par run, 407 destinataires contre
  104). Il faudrait plus de graines pour savoir si cet effet existe.
- **Le LLM croit plus vite au pont fermé** (12,8 habitants sur 20, contre 3,4). La rumeur à 09:03 était fausse à ce
  moment-là, mais le pont ferme vraiment à 09:20 : cette mesure ne dit pas, à elle seule, si la croyance est arrivée trop tôt.
- **Les victimes et le contexte commun** ne changent pas de façon significative sur toute la population.
- **Coût** : 135 appels au LLM par run, 7,4 s de latence moyenne. Incidents sur les 10 runs LLM : 170 réponses illisibles et
  128 croyances sans source (rattrapées par le graphe), 20 `danger_ignored`. Aucun n'arrête la simulation.

**Limites.** Une seule situation (crue lente, alerte 09:10), un seul modèle (`qwen2.5`), une seule température, sans
supervision OpenJev ni Groq, et un seul run LLM par graine (la variabilité propre du LLM n'est pas mesurée séparément).
Le seuil à 20 a été choisi après coup parmi trois doses ; c'est un contrôle, pas une règle optimisée. La comparaison
confirme, en contrôlé, la tendance vue en 6.7 (41 au refuge contre 19 sur une seule situation non appariée).

## 7. Visualisation

| interface                                                                    | ce qu'elle montre                                                                                                                                                                                                                                                                                         |
| ---------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Godot 3D** ([godot/](../godot/))                                      | la scène en direct : terrain, eau qui monte, habitants (couleur du gilet = état, orbe = agent LLM), impulsions des messages ; inspecteur d'agent (profil, croyances, mémoire, justification, documents retrouvés) ; indicateurs en direct ; commandes (alerte, rumeur, pont, réseau, pause, vitesse) |
| **Application d'analyse** ([analyse/index.html](../analyse/index.html)) | dans le navigateur, sans rien envoyer : courbes, carte avec les trajets rejoués, chronologie, fiche de chaque habitant, effet d'un paramètre                                                                                                                                                            |
| **Gestion des villageois** ([admin/index.html](../admin/index.html))    | réglage des profils, connecté par WebSocket (touche H dans Godot) ; un nouveau run ne perd plus les réglages pas encore appliqués                                                                                                                                                                         |
| **Résultats d'un run** ([tools/resultats.py](../tools/resultats.py))   | page mise à jour pendant le run (touche L dans Godot) : sort final de chaque habitant et pourquoi, décisions et justifications, souvenirs retrouvés par le RAG, messages, indicateurs, statistiques des LLM                                                                                                                                                                                                |
| **Comparer les runs** ([tools/comparer.py](../tools/comparer.py))      | tous les runs enregistrés, avec leurs réglages ; on coche ceux à comparer, côte à côte (refuge, victimes, contexte commun, tokens, latence…) (touche Y dans Godot)                                                                                                                                                                                                                                  |
| **Rejeu expliqué** ([tools/rejouer_3d.py](../tools/rejouer_3d.py))     | un run enregistré, rejoué dans Godot avec des explications à chaque moment clé, sans LLM                                                                                                                                                                                                              |

**Narrateur IA et son** ([sim/narrateur.py](../sim/narrateur.py)). Pendant un run en direct, un narrateur raconte les
moments forts : bulletin, rumeur, pont fermé, réseau coupé, refuge plein, premier habitant en danger, victimes. Il parle au
plus une fois toutes les 2 minutes simulées (et 20 secondes réelles, pour ne pas parler sans arrêt en accéléré), et toutes les 10 minutes sinon. Il ne lit que les événements publiés par la
simulation. Le LLM (`qwen2.5:7b`, avec son propre client : les mesures des habitants ne changent pas) redit le fait le plus
important en une phrase. La passerelle la fait lire par Piper, une voix française locale, et Godot la fait entendre (sous-titre en option, touche J).
Chaque bulletin de la mairie déclenche une sirène ; le narrateur est la seule voix. Un fond de pluie et d'eau suit la crue.
La narration est un événement du run (`narration`) : elle est rejouée telle quelle, sans LLM.

Les premiers essais (17 décembre 2026, run à 100 habitants) ont montré que le modèle 7b, quand on lui donnait plusieurs
faits à la fois, **mélangeait les chiffres** (« 4 personnes sont victimes dans Voisin 79 », alors que Voisin 79 est un
habitant), changeait « victime » en « blessé », et présentait **la rumeur comme un fait** (« le pont est fermé »).
Nous avons donc :
- donné au LLM un seul fait à la fois ;
- écarté toute phrase qui contient un chiffre absent de ce fait, ou qui perd ou ajoute un mot clé (« rumeur », « victime », « danger », « fausse »…).

La phrase écartée est remplacée par celle écrite sans LLM, et l'événement garde la raison du rejet (`rejet`).
Sur un run complet en direct (`62d96e90`, 100 habitants), 7 phrases sur 9 viennent du LLM. Les 2 autres sont des phrases sans LLM : la rumeur et la première victime, que le LLM avait mal redites.

Pour la vidéo, le narrateur dit aussi, **sans LLM** (des chiffres ne doivent pas être redits de travers) : après 30 s simulées,
les paramètres du run (habitants, agents LLM et modèles, mode) et qu'il s'agit d'un run réel ; le contenu d'une fiche gardée
ouverte (dernier souvenir et justification, cités mot pour mot) ; les paliers des indicateurs d'émergence (contexte commun à
50 % puis 75 %, 40 % des habitants vers le même refuge) ; et à la fin, ce que le run montre (au refuge, victimes, contexte commun
moyen, part des habitants LLM et à règles au refuge, part des habitants qui connaissent l'état réel du pont). La vitesse (×1 à ×60, touches + et −)
s'affiche à l'écran. Le badge « EN DIRECT ×4 » / « REJEU ×4 » / « PAUSE » s'affiche avec l'option `--badge=1`.

**Corrections de l'affichage (décembre 2026).** Des habitants entraient dans les maisons par le mur, et d'autres disparaissaient
au milieu de la rue quand ils s'abritaient. Godot (`world_builder.gd`, `main.gd`) construit maintenant chaque maison avec son
allée et sa porte libres, pousse hors des murs un point qui tombe dans un bâtiment, et fait marcher l'habitant abrité jusqu'à
la porte la plus proche qu'il peut atteindre sans traverser de mur, avant de le cacher.

## 8. Déploiement et pipelines

- **Modèles en local avec Ollama**, dans Docker. Ils sont téléchargés au premier lancement (environ 6 Go), puis gardés dans un volume.
- **Variantes de déploiement** par superposition de fichiers compose ([docker/](../docker/)) : `gpu.yml` (carte NVIDIA),
  `demo.yml` (temps accéléré ×5), `api.yml` (aucun modèle local, API compatibles OpenAI), `faux.yml` (faux LLM de test, à ne jamais présenter comme un résultat).
- **Plusieurs fournisseurs à la fois** ([sim/llm.py](../sim/llm.py)) : chaque appel part vers l'API la moins chargée ;
  une API en échec est mise de côté, et l'appel passe à la suivante.
- **Configuration sans toucher au code** : tout est dans `.env` (jamais versionné), avec les valeurs par défaut dans `.env.exemple`.

```
temps réel   simulation ──► Kafka alerte.events ──┬──► passerelle : contrat ──┬── valide   ──► indicateurs ──► Godot
                                                   │                           └── invalide ──► alerte.dlq
                                                   └──► Spark Streaming (fenêtres de 10 s) ──► alerte.spark
             simulation ──► data/runs/<run>.jsonl  et  PostgreSQL (mémoire, RAG)
après        runs JSONL ──► Spark batch ──► Parquet + rapport ; tools/*.py ──► tableaux ; analyse/index.html ──► graphiques
RAG          document ou souvenir ──► embedding ──► pgvector ──► recherche hybride ──► contexte du prompt
CI           push ──► ruff ──► pytest (unitaires, non-régression SHA-256, chaîne LLM avec le faux Ollama, Spark)
```

### Vérification de l'utilisation de la carte graphique (12 décembre 2026)

La simulation utilise bien la carte graphique, **à condition d'être lancée avec `lancer.bat gpu` ou `lancer.bat demo`**(fichier `docker/gpu.yml`). Avec `lancer.bat` sans option, ou `docker compose up`, les LLM tournent sur le processeur.

**Méthode :** toute la chaîne (Kafka, PostgreSQL, Ollama, simulation, passerelle) a été lancée avec `docker/gpu.yml` pendant 2 min 30, sur un run réel de 100 habitants dont 20 avec un LLM. Pendant le run, `ollama ps` et `nvidia-smi` ont été relevés toutes les 30 s, puis la chaîne a été arrêtée.

| vérification                     | résultat                                                                                                             |
| --------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| carte vue par Ollama              | oui, en CUDA : NVIDIA GeForce RTX 5070 Laptop, 8 Go de mémoire vidéo                                                |
| `qwen2.5:7b`                    | **100 % GPU**, 45 tokens/s en génération                                                                      |
| `qwen2.5:0.5b`                  | **100 % GPU**, 220 tokens/s en génération                                                                     |
| `nomic-embed-text` (embeddings) | **100 % processeur**, comme prévu (`num_gpu: 0` dans `sim/rag.py`) : la mémoire vidéo reste aux deux LLM |
| mémoire vidéo occupée          | 6,4 Go sur 8 Go                                                                                                       |
| charge de la carte                | 61 à 98 % selon les relevés                                                                                         |

**Ce qu'il faut savoir pour reproduire :**

- Godot n'était pas ouvert pendant ce test. Il prend en général 1 à 1,5 Go de mémoire vidéo : on est alors près de la limite de 8 Go. Pendant un run avec Godot, `docker compose exec ollama ollama ps` doit toujours indiquer `100% GPU` pour les deux modèles. Sinon, une partie du modèle passe en mémoire centrale, et le 7b tombe de 41 à 3 tokens/s
  (section 3).
- Avec plusieurs fournisseurs dans `LLM_BACKENDS`, une partie des appels part vers une API distante et non vers la carte.
  Pendant ce test, réglé avec `LLM_BACKENDS=local,groq`, 80 appels sont allés au GPU local et 6 à l'API Groq (`gpt-oss-120b`). Pour n'utiliser que la carte : `LLM_BACKENDS=local`.

## 9. Big data

| outil ou concept               | dans le projet                                                                                               |
| ------------------------------ | ------------------------------------------------------------------------------------------------------------ |
| streaming d'événements       | Kafka : 5 topics, rétention de 24 h, plusieurs consommateurs indépendants                                  |
| traitement distribué en batch | Spark lit tous les journaux en parallèle : 797 Mo, 1 074 348 événements, 220 runs, en 95 s sur 24 cœurs  |
| stockage en colonnes           | Parquet, partitionné par type d'événement                                                                 |
| architecture en couches        | bronze (JSONL brut), argent (événements typés en Parquet), or (tables d'analyse)                          |
| streaming fenêtré            | Spark Structured Streaming : fenêtres de 10 s, filigrane de 30 s, checkpoint                                |
| event sourcing                 | le journal d'événements est la source de vérité : rejeu à l'identique, analyses refaites à tout moment |
| recherche vectorielle          | pgvector                                                                                                     |

Limites : Spark tourne sur une seule machine (`local[*]`), Kafka a un seul broker, et le volume reste inférieur à 1 Go.
L'architecture utilise les outils et les patrons du big data ; elle ne traite pas aujourd'hui de très gros volumes.
Détails : [spark.md](spark.md).

## 10. Qualité logicielle

Tests à trois niveaux (unitaires, non-régression par empreinte SHA-256 de tous les événements, chaîne LLM complète avec le faux Ollama), plus les jobs Spark ; analyse statique avec ruff ; intégration continue à chaque push ([.github/workflows/qualite.yml](../.github/workflows/qualite.yml)). Détails : [genie_logiciel.md](genie_logiciel.md).

## 11. Limites rencontrées et ce que nous avons fait

Chaque limite ci-dessous a été **constatée** dans les runs, les vidéos ou les tests. Pour chacune : ce que nous avons
fait, et ce qui reste. Le détail chiffré est dans [bilan_problemes.md](bilan_problemes.md).

### 11.1 Les limites corrigées ou contenues

| limite rencontrée | constat | ce que nous avons fait | état |
| --- | --- | --- | --- |
| **Réponses du LLM inutilisables** | sur 97 runs avec de vrais LLM : 181 réponses illisibles, 118 invalides, 50 délais dépassés, 8 sorties de rôle (« en tant qu'IA… ») | réponse en JSON avec un schéma imposé ; détection des sorties de rôle ; chaque échec trace un `llm.incident` et l'habitant repasse sur ses règles pour ce tour (nœud `regles` du graphe LangGraph) ; bascule vers une autre API si l'une tombe | **contenu** : aucun incident n'arrête la simulation ; la qualité du LLM reste inégale |
| **Le LLM connaît ce qu'il ne devrait pas savoir** | risque qu'un habitant « sache » la fermeture du pont avant d'avoir reçu l'information | le prompt ne contient que les messages déjà arrivés à son heure simulée (C6) ; une croyance sans aucune source est signalée (`unsupported_belief`, 600 cas) | **contenu** : signalé et compté, la décision est gardée |
| **Actions sans effet** | « changer d'itinéraire » choisi par un habitant encore chez lui : environ une décision LLM sur trois | le code ignore l'action impossible sans erreur, et l'outil d'explication la marque « ⚠️ Action sans effet » ; une meilleure description des actions dans le prompt fait passer ce choix de 8-9 essais sur 10 à 0-1 ([scene_rumeur.md](scenes/scene_rumeur.md)) | **partiel** : la nouvelle formulation est testée, pas encore appliquée (ce serait une nouvelle expérience) |
| **L'eau monte, l'agent dit « pas de danger »** | 65 décisions LLM avec 30 cm d'eau ou plus et « pas de danger imminent » dans la scène à 100 (section 6.4) | garde-fou `danger_ignored` : un incident est publié et compté dans `run.end` ; testé dans `tests/test_unitaires.py` | **signalé**, la décision n'est pas forcée (pour garder les runs comparables) |
| **Une croyance fausse restait sans conséquence** | « 39 au refuge, 0 victime, personne en danger » : un habitant qui ne croyait pas au danger faisait demi-tour dès 20 cm et trouvait toujours un étage | `REGLES_EAU=realiste` (le défaut jusqu'au 20/12/2026, puis `strict`, voir plus bas) : qui ne croit pas au danger s'avance jusqu'à 40 cm, 30 % des abris de fortune sont de plain-pied, 10 % de téméraires ; nouvel indicateur `exposed` (section 6.5) | **corrigé** ; `REGLES_EAU=prudent` redonne l'ancien comportement |
| **Lenteur des LLM** | médiane des latences moyennes : environ 28 s par décision | mode asynchrone par défaut (la lenteur coûte du temps à l'habitant, pas à la simulation) ; LLM pour 20 habitants seulement, règles pour les 80 autres ; petit modèle `qwen2.5:0.5b` à côté du 7b | **atténué** |
| **Carte graphique pas toujours utilisée** | sans option, les LLM tournent sur le processeur | vérification avec `ollama ps` et `nvidia-smi` : 100 % GPU pour les deux modèles avec `lancer.bat gpu` (section 8) ; documenté dans le README | **corrigé** (à condition de lancer avec `gpu` ou `demo`) |
| **Godot : affichage trompeur** | « chez soi (étage) » affiché pour un habitant abrité ailleurs ; en sortant de la vue à la première personne, la caméra traversait les murs | libellé « à l'abri hors refuge » ; caméra replacée directement derrière l'habitant (`godot/main.gd`) ; caméra du rejeu qui sautait jusqu'au refuge corrigée (`tools/suivi.py`) | **corrigé** |
| **Spark** | saturation de la mémoire ; sous Windows, lecture impossible sans les outils Hadoop | traitement revu (797 Mo en 95 s) ; jobs lancés dans Docker (`scripts/spark.bat`) | **corrigé** / **contourné** sous Windows |
| **Ambiguïté sur la « crue de 2019 »** | le corpus cite une crue passée, qui pouvait passer pour un fait réel | le rapport précise qu'il s'agit d'une crue **fictive** du quartier, inventée pour le corpus | **corrigé** |
| **Démo non reproductible** | la démo PostgreSQL à 100 habitants chargeait un run absent du dépôt ; un fichier SQL en double | la démo utilise `scene_rumeur_100.jsonl`, versionné ; doublon supprimé ; chaque fichier est justifié dans [guide_des_fichiers.md](guide_des_fichiers.md) | **corrigé** |
| **Des habitants marchaient dans l'eau** | sur les vidéos, des habitants marchaient dans 20 à 40 cm d'eau | `REGLES_EAU=strict` par défaut, seuil à 5 cm : personne n'entre dans une rue inondée, qui est dehors s'abrite ; la consigne `securite-01` du corpus et le prompt le disent (section 6.8) | **corrigé** : 5 cm au plus sous un habitant qui marche, avec 10/20 cm on voyait encore 20 cm (run e817faf9) |
| **Traverser la rivière** | la règle voulue : traverser la rivière ailleurs qu'à un pont, c'est être victime | le plan des rues n'a pas d'autre passage que les ponts : la simulation ne peut pas faire traverser la rivière à pied ; vérifié sur le run e817faf9 (personne hors du Pont Central) | **impossible par construction** ; il n'y a donc pas de règle « victime » pour ce cas |
| **LLM trop lents pour 56 habitants** | LLM seul : 19 à 35 s en moyenne par décision, p95 jusqu'à 99 s | supervision OpenJev (section 4) ; OpenJev déplacé du processeur vers le GPU ; partage des habitants entre Ollama et Groq | **atténué** : p95 d'une décision vers 21 s |
| **Ollama saturait la mémoire** | 8 Go de cache par runner, la mémoire montait pendant le run | `LLAMA_ARG_CACHE_RAM: "512"` dans `docker-compose.yml` | **corrigé** |
| **La simulation se figeait** | quand Kafka ne répondait plus, l'envoi attendait sans fin | envoi limité à 5 s (`KAFKA_DELAI`), puis pause de 30 s ; l'événement reste dans le JSONL | **corrigé** |
| **Liste des habitants perdue** | Godot ou la page Villageois ouverts en retard ne recevaient plus `run.start` (la passerelle ne garde que 4000 événements) | la passerelle garde `run.start` à part et l'envoie en premier (`gateway/main.py`) | **corrigé** |
| **Habitants à travers les murs, ou qui disparaissent** | 84 maisons sur 100 n'étaient pas construites (trop près de la rue) ; les habitants abrités disparaissaient sur place | maisons et allées libres, points poussés hors des murs, marche jusqu'à la porte la plus proche (section 7) | **corrigé** à l'affichage |
| **OpenJev trop lent sur le processeur** | sur le processeur, une réponse d'OpenJev arrivait trop tard pour servir de superviseur | OpenJev déplacé sur la carte graphique | **corrigé** : 496 ms en médiane (run 7721db0c) |
| **Carte graphique partagée** | une deuxième fenêtre Godot restée ouverte prenait la carte graphique : OpenJev passait à 32 s en moyenne | une seule fenêtre Godot pendant un run ; le script d'enregistrement ferme la sienne à la fin | **contourné** ; le partage avec le rendu 3D reste une limite (11.2) |
| **Réglages des villageois perdus** | un nouveau run effaçait les réglages pas encore appliqués de la page Villageois (crue, scénario, mode, vitesse, habitants) | la page garde ce qui n'a pas encore été appliqué (`admin/index.html`) | **corrigé** |
| **Touche G (cellules de crue) sans effet visible** | avant le débordement, la touche ne montrait rien, ce qui laissait croire à une panne | un message explique ce que montrent les cellules, et qu'il n'y a rien à voir avant le débordement ; cellules plus visibles | **corrigé** |
| **Badge « EN DIRECT » gênant** | le badge restait affiché en permanence | badge seulement avec l'option `--badge=1` (utilisée pour la vidéo, pour montrer si le run est réel et accéléré) | **corrigé** |
| **Vidéo du rendu** | une première version disait des chiffres faux (nombre d'abrités, vitesse), coupait des moments, et la page Villageois était vide en fin de run | run réel filmé en une seule prise ; la voix ne décrit que ce qui est à l'écran ; chiffres repris de `run.end` ; passerelle corrigée (ligne « Liste des habitants perdue ») | **corrigé** : vidéo de 4 min 43 (run 06b9d9b6) |
| **Changement de comportement non voulu** | une modification du code pouvait changer les résultats sans qu'on le voie | test de reproductibilité bit à bit (empreintes des runs à règles) et intégration continue à chaque push | **en place** |

### 11.2 Les limites qui restent

- **Comparaisons LLM sur une seule situation.** La comparaison contrôlée règles / LLM est faite, avec son contrôle par des règles plus rapides (section 6.9 : 10 graines appariées, intervalles de confiance, correction de Holm), mais sur une seule situation et un seul modèle. Les comparaisons dans d'autres situations, grand / petit modèle et sync / async restent à faire avec la même méthode (`tools/etude_parametres.py controle`). L'effet possible du LLM sur ses voisins, à bilan égal (p = 0,07), demande plus de graines.
- **Contexte commun moyen.** Son calcul peut s'arrêter avant 10:00 (au dernier événement qui met à jour les indicateurs) ; certaines moyennes publiées sont donc à recalculer ([bilan_problemes.md](bilan_problemes.md), partie 5).
- **Information cachée dans les messages.** Un message transporte une donnée (« pont fermé ») que son texte ne dit pas toujours, et les agents à règles l'utilisent. À corriger dans une nouvelle version, puis refaire l'expérience.
- **Croyance sur le danger non corrigée.** Le garde-fou `danger_ignored` signale l'incohérence mais garde la décision du LLM ; la variante qui force la croyance « danger » n'a pas été testée.
- **Valeurs de maquette.** Les seuils de danger et de dégâts, et les réflexes face à l'eau, sont des ordres de grandeur, pas des données réelles. L'étude de sensibilité montre que l'évacuation n'en dépend pas, mais le nombre exact de victimes, si. Les chiffres de l'étude des paramètres datent d'avant `REGLES_EAU=realiste`.
- **Énergie** non mesurée ; **latence de Kafka** non mesurée.
- **OpenJev doute souvent.** Sa confiance sur l'action choisie est de 18 à 35 % : il ne décide seul que dans 5 à 8 % des cas.
- **Groq sert peu.** Il refuse souvent la sortie JSON (http 400 « Failed to validate JSON ») ; l'appel bascule sur Ollama.
- **Les LLM ralentissent quand la carte graphique est partagée** avec Godot et l'enregistrement, et en accéléré (×20, ×60) : sur le run de la vidéo, 160 décisions sur 185 sont des secours d'OpenJev.
- **La règle stricte a un coût.** Les habitants qui ne montent pas d'escaliers, renvoyés chez eux dès 5 cm, peuvent devenir victimes.
- **Domiciles dans un bâtiment.** Quelques domiciles du plan tombent dans l'école ou une maison voisine. Godot corrige l'affichage ; la simulation, non.
- **Mesures de la supervision sur un seul run** par réglage.
- **Traverser la rivière n'est pas modélisé.** Le plan l'empêche ; si un jour un chemin la traversait, aucune règle ne ferait de l'habitant une victime.
- **Enregistrement vidéo lent et fichiers lourds** (un run de 100 habitants pèse de 4 à 48 Mo ; un enregistrement brut de 5 minutes environ 700 Mo).
- **Anciennes simulations incomplètes.** Certains paramètres manquent dans les runs les plus anciens (« crue ? » dans le rapport Spark).

## 12. Reproduire

| quoi                                                | commande                                                                                                               |
| --------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------- |
| lancer une simulation en direct                     | `lancer.bat` (ou `./lancer.sh`), puis Godot → `godot/project.godot` → F5                                       |
| rejouer un run sans LLM, avec explications          | `scripts/scene.bat` (scène à 100 habitants, Godot piloté directement)                                             |
| rejouer un run sans LLM, par Kafka et la passerelle | `docker compose --profile replay run --rm -e REPLAY_FILE=/data/runs/scene_rumeur_100.jsonl replay`, puis Godot → F5 |
| refaire l'étude des paramètres                    | `python tools/etude_parametres.py run`, puis `rapport`                                                             |
| analyser tous les runs avec Spark                   | `scripts/spark.bat batch`                                                                                            |
| lancer les tests                                    | `python -m pytest`                                                                                                   |
