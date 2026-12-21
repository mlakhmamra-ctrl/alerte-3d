# ALERTE 3D : décision collective pendant une crue

> **Vidéo du scénario (4 min 43) : https://youtu.be/mCdYZzUxyM4**
> _Filmée pendant un run réel, pas un rejeu, en une seule prise (run 06b9d9b6, enregistré dans [data/runs/](data/runs/) et rejouable sans LLM) : 100 habitants dont 56 agents LLM (Ollama en local : qwen2.5:7b / 0.5b ; Groq : gpt-oss-120b, qwen3), supervisés par OpenJev (Laya), mode asynchrone ; accélération indiquée à l'écran (×1, ×20, ×60). Voix off décrivant ce qui est à l'écran._

**Auteurs : Manal LAKHMAMRA et Fatima Ezzahra AIT BOUCHOAR**

Projet « Mondes Vivants » (5A IABD, thématique ESSAIM). Pendant une crue, les habitants d'un quartier fictif, Rive-Claire, reçoivent des alertes de la mairie, des rumeurs et des messages de leurs voisins. Sans chef, chacun doit décider **quand partir, par où, et vers quel refuge**. Une partie d'entre eux raisonne avec un **LLM**, les autres suivent des **règles explicites**. Chaque décision suit un graphe **LangGraph**, la mémoire et le RAG des habitants sont dans **PostgreSQL**, tout passe par **Kafka**, et la scène 3D est dans **Godot**.

## Livrables du rendu

| livrable                                                         | où                                                                                                                                               |
| ---------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------- |
| lancer la simulation sur une autre machine                       | ce README : [Prérequis](#prérequis), [Lancer](#lancer), [Choisir les agents, le mode et les modèles](#choisir-les-agents-le-mode-et-les-modèles) |
| schéma de l'architecture (composants, flux, stockage)           | [docs/architecture.md, section 2](docs/architecture.md#2-schéma-général)                                                                        |
| justification des choix techniques (options, décision, mesures) | [docs/architecture.md, section 3](docs/architecture.md#3-les-choix-techniques--options-décision-mesures)                                          |
| contrat d'événements (topics et schémas des messages)         | [docs/evenements.md](docs/evenements.md)                                                                                                           |
| diagrammes UML, un par technologie                               | [docs/uml.md](docs/uml.md)                                                                                                                         |
| corpus fictif du monde                                           | [docs/corpus.md](docs/corpus.md) (généré depuis [sim/corpus.py](sim/corpus.py) et [sim/profiles.py](sim/profiles.py))                             |
| runs enregistrés, rejouables sans LLM                           | [data/runs/](data/runs/) : voir [Rejouer un run sans LLM](#rejouer-un-run-sans-llm)                                                                 |
| rapport technique                                                | [docs/rapport_technique.md](docs/rapport_technique.md)                                                                                             |

## Le projet en chiffres

|                                  |                                                                                                                                                                                                |
| -------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Population**             | 100 habitants par défaut : les 12 de la fiche et des voisins générés, en foyers de 2 à 3 personnes (jusqu'à 400)                                                                         |
| **Qui pense avec un LLM**  | 20 habitants par défaut (4 de la fiche et 16 voisins), les 80 autres suivent des règles ; 56 sur les runs des vidéos (`LLM_EXTRA=46`)                                                                                                      |
| **LLM**                    | Ollama en local (`qwen2.5:7b` et `qwen2.5:0.5b`) et Groq (`gpt-oss-120b`, `qwen3`) ; **OpenJev** (modèle Laya) supervise les décisions en option ; embeddings `nomic-embed-text`                                                                               |
| **Décision des agents**   | graphe LangGraph : observer → se souvenir (RAG) → décider (LLM) → valider → agir, avec repli sur les règles                                                                              |
| **Mémoire et RAG**        | PostgreSQL + pgvector pendant le run : souvenirs, messages, tableau commun du quartier, corpus                                                                                                 |
| **Quartier**               | plan de la fiche au centre, quartiers Ouest et Est, 5 refuges (99 places) ; crue lente, rapide ou éclair                                                                                      |
| **Runs**                   | 5 runs versionnés dans `data/runs/`, dont 4 avec de vrais LLM (dont les runs des deux vidéos, a290f4e7 et 06b9d9b6). En local : 257 runs, dont 97 avec des décisions de vrais LLM (relevé du 30 novembre 2026, non versionnés car trop lourds) |
| **Étude des paramètres** | 105 runs à règles (21 configurations × 5 graines) : [docs/analyse_parametres.md](docs/analyse_parametres.md)                                                                                 |
| **Règles ou LLM** | comparaison contrôlée, 10 graines appariées (50 runs) : avec 20 habitants LLM, **42 habitants sur 100 au refuge contre 9** en règles (10 graines sur 10, p Holm = 0,029), et l'effet gagne les voisins restés en règles. Contrôle : des règles à seuil de risque bas font aussi bien (42,5) : **l'avantage du LLM vient de sa vitesse de décision** ([rapport, section 6.9](docs/rapport_technique.md#69-règles-ou-llm--la-comparaison-contrôlée-21-décembre-2026)) |

## Prérequis

- **Docker Desktop** (Docker Compose 2.24 ou plus récent), avec environ 10 Go libres : les modèles font environ 6 Go.
- **Godot 4.7** (version utilisée et testée), version standard (pas .NET), pour la scène 3D.
- **Python 3.12** seulement pour les outils lancés hors Docker (rejeu expliqué dans Godot, analyses, tests) :
  `pip install -r requirements-dev.txt`.
- Facultatif : une **carte NVIDIA** (8 Go de mémoire vidéo conseillés) pour des LLM rapides. Sans elle, tout tourne sur le processeur, plus lentement, ou avec des API distantes.

## Lancer

```
git clone https://github.com/mlakhmamra-ctrl/alerte-3d.git
cd alerte-3d
lancer.bat            (Windows)        ./lancer.sh       (Mac, Linux)
```

Puis dans Godot : **Importer** → `godot/project.godot` → **F5**. La scène se connecte seule à la simulation.
Arrêt : Ctrl+C, puis `docker compose down`.

| commande            | ce qu'elle fait                                                                                                    |
| ------------------- | ------------------------------------------------------------------------------------------------------------------ |
| `lancer.bat`      | Kafka, Ollama, PostgreSQL, simulation, passerelle. Premier lancement : téléchargement des modèles               |
| `lancer.bat gpu`  | la même chose, avec Ollama sur la carte NVIDIA                                                                    |
| `lancer.bat demo` | démo en direct sur la carte NVIDIA, temps accéléré **×5** (09:00 → 10:00 en 12 minutes)                |
| `lancer.bat api`  | sans Ollama : les agents LLM utilisent les API de `LLM_BACKENDS` (clés dans `.env`)                           |
| `lancer.bat faux` | sans aucun modèle : un faux LLM, pour tester la chaîne (**ne jamais présenter comme des résultats LLM**) |

Les mêmes options existent pour `./lancer.sh`. Sans script : `docker compose up --build`, ou
`docker compose -f docker-compose.yml -f docker/gpu.yml up --build`.

**Configuration des vidéos** (56 habitants LLM, Ollama + Groq, supervisés par OpenJev). OpenJev se lance à part, dans son
propre dossier ([github.com/razorback16/openjev](https://github.com/razorback16/openjev), sur la carte NVIDIA, port 8080).
Puis, dans `.env` (la clé Groq va dans `LLM_GROQ_KEY`, jamais dans le dépôt) :

```
LLM_EXTRA=46
LLM_BACKENDS=local,groq,openjev
LLM_GROQ_URL=https://api.groq.com/openai/v1   LLM_GROQ_BIG=openai/gpt-oss-120b   LLM_GROQ_SMALL=qwen/qwen3.8-27b
LLM_REPARTITION=local,groq
LLM_OPENJEV_PROVIDER=openjev   LLM_OPENJEV_URL=http://host.docker.internal:8080   LLM_OPENJEV_BIG=laya-1.0   LLM_OPENJEV_SMALL=laya-1.0
LLM_SUPERVISEUR=openjev   LLM_SUPERVISION_SEUIL=0.35   LLM_SUPERVISION_DELAI=20
```

(une variable par ligne dans le vrai fichier), puis `lancer.bat gpu`.

## Choisir les agents, le mode et les modèles

Les valeurs par défaut sont dans [.env.exemple](.env.exemple). Pour en changer, créez un fichier `.env` à la racine avec
seulement les lignes modifiées, puis relancez. `.env` n'est jamais versionné : c'est aussi là que vont les clés d'API.

```
# exemple de .env : 50 habitants, dont 10 avec un LLM, en mode synchrone, avec un grand modèle plus léger
N_AGENTS=50
LLM_EXTRA=6
MODE=sync
LLM_BIG=qwen2.5:3b
```

| variable                    | rôle                                                                                                                                               | défaut                          |
| --------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------- |
| `N_AGENTS`                | **nombre d'habitants** (12 à 400)                                                                                                            | `100`                          |
| `LLM_AGENTS`              | habitants de la fiche qui pensent avec un LLM (`none` = 100 % règles, la baseline)                                                               | `A04,A05,A06,A11`              |
| `LLM_EXTRA`               | nombre d'habitants générés qui pensent aussi avec un LLM (46 + les 4 de la fiche = 50 LLM sur 100)                                               | `46`                           |
| `MODE`                    | **mode d'exécution** : `async` (chacun à son rythme, la latence du LLM coûte du temps) ou `sync` (pas de 30 s, on attend le plus lent) | `async`                        |
| `LLM_BIG`, `LLM_SMALL`  | **les deux modèles** (grand et petit), noms Ollama ou de l'API                                                                               | `qwen2.5:7b`, `qwen2.5:0.5b` |
| `LLM_BACKENDS`            | où envoyer les appels LLM (`local`, `groq`, `openjev`…, plusieurs possibles ; une API `openjev` a `LLM_OPENJEV_PROVIDER=openjev`)               | `local`                        |
| `LLM_SUPERVISEUR`         | API OpenJev qui **supervise toutes les décisions LLM** : répond en premier (~0,5 s) ; suffit si elle est sûre (`LLM_SUPERVISION_SEUIL`, 0.35) ; sinon le LLM a `LLM_SUPERVISION_DELAI` s (20), et s'il est en retard ou se trompe de format, la réponse d'OpenJev est appliquée | vide (pas de supervision) |
| `LLM_REPARTITION`         | API attitrée de chaque habitant LLM, à tour de rôle (`local,groq` = moitié Ollama, moitié Groq) ; bascule sur une autre si la sienne tombe ; vide = toutes | vide                           |
| `OLLAMA_COUCHES_GPU`      | couches du grand modèle mises sur la carte graphique (le reste sur le processeur), pour laisser de la mémoire à Godot sur une carte de 8 Go ; vide : Ollama décide | vide                           |
| `EMBED_MODEL`             | modèle d'embeddings du RAG                                                                                                                         | `nomic-embed-text`             |
| `TIME_SCALE`              | vitesse du temps (1 = temps réel, un run dure 1 h)                                                                                                 | `1`                            |
| `SCENARIO`                | `pont_ferme` (le pont ferme à 09:20) ou `pont_ouvert` (la rumeur est fausse)                                                                   | `pont_ferme`                   |
| `CRUE`                    | vitesse de montée de l'eau : `lente`, `rapide`, `eclair`                                                                                     | `rapide`                       |
| `UPDATE_AT`, `RUMOR_AT` | heure du bulletin d'évacuation de la mairie et de la rumeur                                                                                        | `09:30`, `09:20`             |
| `PANNE_RESEAU`            | heure de coupure du réseau mobile, ou `none`                                                                                                     | `none`                         |
| `MONDE`                   | `etendu` (3 quartiers, 5 refuges) ou `fiche` (plan exact de la fiche, 2 refuges)                                                                | `etendu`                       |
| `MEMOIRE`                 | `postgres` (repli automatique en RAM) ou `ram`                                                                                                  | `postgres`                     |
| `REGLES_EAU`              | réflexes face à l'eau : `strict` (marcher dans l'eau est dangereux : personne n'entre dans une rue à 5 cm d'eau, abri dès 5 cm), `realiste` (une croyance fausse expose au danger, abris parfois de plain-pied) ou `prudent` (ancien comportement) | `strict`                       |
| `NARRATEUR`               | narrateur IA en direct : une phrase dite à voix haute et sous-titrée après chaque moment fort (`1`) ou rien (`0`) | `1` |
| `SEED`                    | graine du hasard                                                                                                                                    | `1`                            |

Quel modèle selon la machine : [docs/architecture.md, section 5](docs/architecture.md#5-quel-llm-choisir). Le mode et la vitesse se changent aussi en direct depuis Godot.

## Rejouer un run sans LLM

Chaque run est enregistré en entier dans `data/runs/<run_id>.jsonl`. Cinq runs sont versionnés :

| fichier                             | contenu                                                                                                                   |
| ----------------------------------- | ------------------------------------------------------------------------------------------------------------------------- |
| `06b9d9b6.jsonl`                  | run de la vidéo du rendu : 100 habitants, dont 56 LLM (Ollama + Groq) supervisés par OpenJev, mode async, règle de l'eau `strict` |
| `a290f4e7.jsonl`                  | run de la première vidéo (ancienne version) : 100 habitants, dont 20 LLM (`qwen2.5` 7b / 0.5b), mode async |
| `scene_rumeur_100.jsonl`          | 100 habitants, dont 20 avec `qwen2.5:7b`, mode sync ([docs/scenes/scene_rumeur_100.md](docs/scenes/scene_rumeur_100.md)) |
| `scene_rumeur.jsonl`              | 30 habitants, dont 2 avec `qwen2.5:7b`, mode sync ([docs/scenes/scene_rumeur.md](docs/scenes/scene_rumeur.md))           |
| `exemple_regles_pont_ferme.jsonl` | 12 habitants, 100 % règles (sert aux démos PostgreSQL et aux tests)                                                     |

Deux façons de rejouer, sans aucun appel à un LLM :

- **par toute la chaîne** (Kafka, passerelle, Godot) : `docker compose --profile replay run --rm -e REPLAY_FILE=/data/runs/scene_rumeur_100.jsonl replay`,
  puis Godot → F5. Ajouter `-e TIME_SCALE=5` pour accélérer.
- **avec les explications** (Godot piloté directement, sans Docker) : `scripts/scene.bat` (scène à 100),
  `scripts/scene.bat 30`, ou `scripts/scene.bat agent A06` pour suivre un habitant. Indiquer d'abord où est Godot :
  `set GODOT=C:\chemin\Godot.exe`.

## Dans Godot

Le quartier est une maquette suspendue ; les textes sont dans les panneaux autour de la scène (touche **I** pour les masquer).
Gilet = état de l'habitant (gris chez soi, orange prépare son départ, blanc en route, rouge bloqué, vert à l'abri),
orbe au-dessus de la tête = agent LLM, impulsions entre habitants = messages. **Clic sur un habitant** : profil, croyances, dernière décision et sa justification, documents retrouvés, journal de mémoire.

**Injecter un événement en direct** : **A** alerte · **U** rumeur · **B** fermer le pont · **K** couper le réseau.
Autres touches : **Espace** pause · **R** relancer · **+ / −** vitesse du temps · **V** vue à la première personne ·
**H** gestion des villageois · **O** couper ou remettre les voix · **J** sous-titre du narrateur ·
**L** résultats du run affiché · **Y** comparer les runs (tous les runs de `data/runs`, d'hier, d'aujourd'hui… : on coche ceux à comparer,
la page les met côte à côte avec l'écart au run de référence ; aussi `python tools/comparer.py`).

**Son** : un narrateur IA raconte à voix haute les moments forts (voix « siwis » ; sous-titre en option, touche **J**) ; il présente le run au départ (paramètres, run réel), annonce par les yeux de qui on voit (touche **V**), commente la fiche d'un habitant gardée ouverte (sa mémoire, sa justification), les paliers des indicateurs et, à la fin, ce que le run montre ; un badge **EN DIRECT ×N** ou **REJEU ×N** reste affiché ; chaque bulletin de la mairie déclenche une sirène ; la pluie et l'eau montent avec la crue. La voix est fabriquée par Piper dans la passerelle, sans Internet ; c'est la seule voix. Le narrateur ne raconte que des événements publiés par la simulation : sa phrase est écartée si elle contient un chiffre absent du fait, et la phrase écrite sans LLM est dite à la place.

## Analyser

- **Application d'analyse** (`scripts/analyse.bat`) : bilan d'un run, rejeu sur la carte, suivi de chaque habitant, comparaison de plusieurs runs et effet des paramètres. Tout reste dans le navigateur.
- **Expliquer une scène** : `SCENE=A04,A06` dans `.env`, puis `python tools/expliquer_scene.py data/runs/<run>.jsonl A04`
  ([docs/scene.md](docs/scene.md)).
- **Étude des paramètres** : `python tools/etude_parametres.py run`, puis `rapport`.
- **Spark** : `scripts/spark.bat batch` (analyse de tous les runs, Parquet et rapport) ou `scripts/spark.bat flux`(agrégats en direct sur Kafka) ([docs/spark.md](docs/spark.md)).
- **PostgreSQL** : `scripts/postgres.bat` ouvre psql sur la mémoire des habitants, avec les démos
  ([docs/memoire_postgresql.md](docs/memoire_postgresql.md)).
- **Tests** : `pip install -r requirements-dev.txt`, puis `python -m pytest`.

## Organisation du dépôt

```
lancer.bat, lancer.sh     lancer la simulation (options gpu, demo, api, faux)
docker-compose.yml        les services : kafka, ollama, postgres, sim, gateway (+ replay, spark en option)
docker/                   variantes à superposer : gpu, demo, api, faux
scripts/                  rejeu expliqué (scene.bat), analyse, PostgreSQL, Spark
sim/                      la simulation : monde, crue, habitants, graphe LangGraph, LLM, RAG, indicateurs, corpus
gateway/                  passerelle Kafka → WebSocket, validation du contrat, indicateurs en flux
godot/                    la scène 3D
admin/, analyse/          pages web : gestion des villageois, analyse des runs
postgres/                 schéma de la mémoire, fonctions du RAG, démos SQL
spark/                    analyse en lot et en flux
tools/                    rejeu dans Godot, explications, étude des paramètres, faux LLM, export du corpus
tests/                    tests unitaires, non-régression, chaîne LLM, Spark
data/runs/                runs enregistrés
docs/                     architecture, rapport, contrat d'événements, corpus, résultats
```

Le rôle de chaque fichier : [docs/guide_des_fichiers.md](docs/guide_des_fichiers.md).

## Limites

- L'étude des paramètres ne porte que sur des agents à règles. Les runs avec LLM analysés en détail sont des runs uniques :
  la comparaison contrôlée règles / LLM, grand / petit modèle et sync / async reste à faire.
- Plusieurs écarts à la fiche sont assumés et réglables : quartier étendu, population de 100, vitesse de crue.
- Les seuils de danger et de dégâts, et les réflexes face à l'eau (`REGLES_EAU`), sont des paramètres de maquette, pas des données réelles.
- La qualité des réponses des LLM reste inégale : voir [docs/bilan_problemes.md](docs/bilan_problemes.md).
- OpenJev doute souvent (18 à 35 % sur l'action choisie) : il ne décide seul que dans 5 à 8 % des cas.
- Groq sert peu : il refuse souvent la sortie JSON (http 400) et l'appel bascule sur Ollama.
- Les LLM ralentissent quand la carte graphique est partagée avec Godot et l'enregistrement, et en accéléré (×20, ×60).
- La règle stricte de l'eau (5 cm) vide les rues, mais les habitants qui ne montent pas d'escaliers, renvoyés chez eux, peuvent devenir victimes.
- Quelques domiciles du plan tombent dans un bâtiment : Godot corrige l'affichage, pas la simulation.
- Toutes les limites, avec ce que nous avons fait : [rapport, section 11](docs/rapport_technique.md#11-limites-rencontrées-et-ce-que-nous-avons-fait).

## Documentation

| document                                                                                                           | sujet                                                                                              |
| ------------------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------- |
| [rapport_technique.md](docs/rapport_technique.md)                                                                   | **le rapport** : question, architecture, choix, agents, indicateurs, résultats, limites     |
| [architecture.md](docs/architecture.md)                                                                             | schéma, choix techniques justifiés, agents, modèle de temps, stockage, exigences couvertes      |
| [evenements.md](docs/evenements.md)                                                                                 | contrat des événements Kafka                                                                     |
| [uml.md](docs/uml.md)                                                                                               | diagrammes UML par technologie : déploiement, composants, classes, états, séquences, activités |
| [corpus.md](docs/corpus.md)                                                                                         | le monde fictif : documents, habitants, événements scénarisés                                  |
| [analyse_parametres.md](docs/analyse_parametres.md)                                                                 | étude des paramètres et des comportements (105 runs)                                             |
| [scenes/scene_rumeur.md](docs/scenes/scene_rumeur.md), [scenes/scene_rumeur_100.md](docs/scenes/scene_rumeur_100.md) | les scènes de la rumeur, à 30 et à 100 habitants                                                |
| [scene.md](docs/scene.md)                                                                                           | enregistrer une scène et expliquer chaque décision d'un habitant                                 |
| [bilan_problemes.md](docs/bilan_problemes.md)                                                                       | problèmes rencontrés, corrections et limites                                                     |
| [memoire_postgresql.md](docs/memoire_postgresql.md)                                                                 | la mémoire des habitants dans PostgreSQL, et la démo                                             |
| [spark.md](docs/spark.md)                                                                                           | Spark en lot et en flux                                                                            |
| [genie_logiciel.md](docs/genie_logiciel.md)                                                                         | tests, intégration continue, qualité                                                             |
| [guide_des_fichiers.md](docs/guide_des_fichiers.md)                                                                 | le rôle de chaque dossier et fichier                                                              |
