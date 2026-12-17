# Contrat d'événements `alerte.event/1` (exigence F4)

Tous les événements passent par le topic Kafka `alerte.events`, un message JSON par événement, et sont aussi écrits
ligne par ligne dans `data/runs/<run_id>.jsonl`. La passerelle (`gateway/main.py`) vérifie chaque événement :
s'il ne respecte pas ce contrat, il part dans le topic `alerte.dlq` et n'arrête rien.

**Version** : le champ `schema` vaut `alerte.event/1`. Si on change un champ obligatoire, on passe à `alerte.event/2`
et la passerelle accepte les deux pendant la transition (liste `SCHEMAS`).

## Topics Kafka

Les cinq topics sont créés au démarrage par le service `kafka-init` (`docker-compose.yml`). Rétention : 24 h.

| topic | producteur | consommateurs | clé | contenu |
|---|---|---|---|---|
| `alerte.events` | `sim` (et `replay`) | `gateway`, `spark-flux` | `run_id` | tous les événements du monde et des habitants, au format ci-dessous |
| `alerte.commands` | `gateway` (reçues de Godot ou de la page admin par WebSocket) | `sim` | aucune | commandes JSON (section « Commandes ») |
| `alerte.indicators` | `gateway` | lecteurs externes (analyse) ; Godot les reçoit aussi par WebSocket | `run_id` | événements `indicator` (section « Indicateurs ») |
| `alerte.dlq` | `gateway` | diagnostic | aucune | les messages de `alerte.events` qui ne respectent pas le contrat, tels quels |
| `alerte.spark` | `spark-flux` | lecteurs externes | `run_id` | agrégats par fenêtre de 10 s (section « Agrégats Spark ») |

## Enveloppe (commune à tous les événements)

| champ | type | sens |
|---|---|---|
| `schema` | texte | toujours `alerte.event/1` |
| `run_id` | texte | identifiant du run (8 caractères), ou `control` pour les accusés de commande |
| `seq` | entier | numéro d'ordre dans le run, sans trou : permet de détecter une perte |
| `type` | texte | un des types ci-dessous |
| `t_sim` | entier ou décimal | heure **simulée**, en minutes depuis minuit (540 = 09:00, 600 = 10:00) |
| `t_proc` | entier | heure **réelle** d'émission, en millisecondes (horloge du PC) |
| `agent` | texte ou `null` | l'habitant concerné (`A01`…`A12`, puis `N13`… pour les voisins générés), `null` pour le monde |
| `data` | objet | contenu propre au type |
| `replay` | booléen, optionnel | `true` quand l'événement est rejoué depuis un fichier (E3) |

Garder `t_sim` **et** `t_proc` permet de mesurer le décalage entre le monde simulé et le calcul réel (utile pour C5 et E4).

## Types d'événements

Les champs en **gras** sont obligatoires (vérifiés par la passerelle). Les autres sont présents mais facultatifs.

### Monde

| type | quand | data |
|---|---|---|
| `run.start` | début du run | **n_agents**, **agents** (profils, positions, contacts, moteur), **refuges**, **streets** (nœuds et arêtes), **heightmap**, **map** ; mode, scenario, seed, time_scale, t_start, t_end, update_at, rumor_at, bridge_close_at, models, llm_agents, apis (API LLM), crue (type, débordement, pic, montée max), crues, panne_reseau, canaux, families (foyers), custom (réglages de l'interface de gestion actifs), scene (habitants suivis, si `SCENE` est réglé). Chaque agent porte aussi famille, family, dependants, canaux et ses paramètres de règle |
| `world.truth` | au début et à chaque changement | **bridge** (`ouvert`/`ferme`), **danger** (vrai à partir de 09:10), **refuges** (encore accessibles et non pleins). C'est la vérité qui sert à calculer les indicateurs, jamais montrée aux agents |
| `world.tick` | toutes les 5 s simulées | **level** (niveau d'eau), **agents** (position, état, refuge de chacun) ; bridge |
| `flood.update` | quand l'eau change | **level**, **cells** (profondeur par cellule de 5 m) ; rate (montée en cm/min), crue (type) |
| `network.down` | `PANNE_RESEAU`, ou commande | **at** ; canaux (coupés) |
| `official.bulletin` | 09:00 (vigilance) et `UPDATE_AT` (évacuation), ou commande | **level**, **text** ; claims, msg_id, to (qui l'a reçu), canaux (par habitant : `officiel`, `radio`, `sirene`), missed (qui ne l'a pas reçu) |
| `rumor` | `RUMOR_AT`, ou commande | **text**, **claim** (`ferme`/`ouvert`), **targets** ; msg_ids, true (la rumeur est-elle vraie à ce moment ?) |
| `bridge.closed` | 09:20 en `pont_ferme`, ou commande | at |
| `refuge.full` | un refuge atteint sa capacité | **refuge** |
| `tick` | à chaque pas (mode sync) | **step** ; thinkers, wall_ms (temps réel du pas) |
| `metrics` | régulièrement | statistiques LLM et RAG du moment (appels, tokens, latence) ; memoire (`postgres` ou `ram`), pg_requetes, pg_ms (durée moyenne d'une recherche dans PostgreSQL), pg_vecteurs (pgvector actif), pg_souvenirs_vectorises (vecteurs de souvenirs calculés), pg_file (écritures en attente) |
| `run.paused`, `run.resumed` | commande pause / reprise | — |
| `run.end` | fin du run | **indicators** (valeurs finales) ; calls, calls_total, tokens_in, tokens_out, incidents, incidents_by_kind, temporal_violations, avg_latency_ms, p95_latency_ms, rag_*, memoire, pg_*, scenario, mode, seed, n_agents, llm_agents, update_at, rumor_at, agents (résumé par habitant) |
| `narration` | narrateur IA ([sim/narrateur.py](../sim/narrateur.py)), en direct seulement : après un moment fort (au plus une fois toutes les 2 min simulées et 20 s réelles), sinon toutes les 10 min | **text** (la phrase dite), **source** (`llm` ou `modele` : phrase écrite sans LLM, quand celle du LLM n'est pas fidèle ou n'arrive pas) ; faits (les faits observés, du plus au moins important ; la phrase ne parle que du premier), t_faits, model, latency_ms, rejet (pourquoi la phrase du LLM a été écartée), regard (habitant par les yeux duquel on voit, commande `regard`), fiche (habitant dont la fiche est commentée, commande `fiche`), intro (présentation du run après 30 s simulées : nombre d'habitants, agents LLM et modèles, mode, « run réel »), conclusion (dernière phrase : ce que le run montre, tirée des indicateurs finaux) |

### Habitants

| type | quand | data |
|---|---|---|
| `agent.think` | chaque décision | **action**, **why** (justification), **decider** (`rule`, `big`, `small`, ou `rule` après un échec LLM) ; model (modèle réellement utilisé), api (API qui a répondu), t_info (heure de la dernière information utilisée), risk, latency_ms, retrieved (textes retrouvés : documents, `(souvenir)`, `(groupe du quartier)`), retrieved_meta (id, fiabilité), query, memoire (`postgres` ou `ram` : où le RAG a cherché ; absent pour un agent à règles), chemin (étapes suivies dans le graphe LangGraph, ex. `["observer", "se_souvenir", "decider", "croire", "agir"]`) ; scene (seulement pour les habitants listés dans `SCENE` : situation avant décision, messages lus, calcul des règles et actions écartées, prompt et réponse brute du LLM, voir [scene.md](scene.md)) |
| `agent.belief` | la croyance change | **bridge**, **refuge**, **danger**, **risk** ; certainty |
| `agent.say` | un message part vers des contacts | **to**, **text**, **kind** (`relais`, `observation`, `correction`…), **origin** (source d'origine), **msg_id** ; hops, parent (message relayé), claims, decider, model, canaux (par destinataire : `face_a_face`, `telephone`, `groupe`). kind `famille` : appel au départ dans le foyer |
| `message.lost` | destinataires injoignables | **to**, **reason** (réseau coupé, aucun canal commun) ; kind, msg_id |
| `agent.observe` | l'habitant voit l'eau | **what** ; depth, where |
| `agent.prepare` | il commence à préparer son départ | **ready_at** ; refuge |
| `agent.depart` | il part (irréversible) | **refuge**, **via** (`pont_central`, `passage_hauteurs` ou `sans_franchissement`), **path** ; nodes, length, why |
| `agent.reroute` | il change de chemin en route | **reason**, **path** ; refuge, old_refuge, via, nodes |
| `agent.blocked` | plus de chemin praticable, même pour rentrer chez soi | **reason** ; at |
| `agent.shelter` | aucun chemin sûr vers un refuge : l'habitant reste (ou rentre) chez lui, à l'étage | **reason** |
| `agent.distress` | en danger : dehors dans 30 cm d'eau ou plus, 50 cm au rez-de-chaussée sans pouvoir monter à l'étage, ou 70 cm dans un bâtiment de plain-pied (`REGLES_EAU=realiste`) (paramètres de maquette) | **reason** ; depth |
| `agent.distress_end` | il n'est plus en danger (il a bougé, ou l'eau a baissé) | — |
| `agent.victim` | en danger depuis `VICTIM_MIN` minutes (15 par défaut) : victime, il ne bouge plus | **reason** ; minutes |
| `house.damage` | l'eau devant une maison passe un seuil : `legers` (5 cm), `graves` (20 cm), `sinistree` (50 cm) | **house** (foyer), **agents**, **level** ; depth |
| `agent.verify` | il appelle le poste municipal | **until** (fin de l'appel, 3 min) ; topic |
| `agent.verify_result` | réponse du poste | **result** ; bridge |
| `agent.arrive` | arrivée au refuge | **refuge** ; t_depart, load, cap |
| `llm.incident` | réponse LLM inutilisable | **kind** (`timeout`, `unparsable`, `llm_error`, `role_exit`, `assistant_posture`, `agent_exception`, `invalid_output`) ; détail. L'habitant repasse alors sur ses règles (A4). Deux autres sortes signalent une réponse utilisée mais douteuse, sans changer la décision : `unsupported_belief` (croyance sur le pont sans aucune information reçue) et `danger_ignored` (« pas de danger imminent » avec 30 cm d'eau ou plus devant l'habitant) |

### Commandes (Godot → simulation)

Godot envoie du JSON sur le WebSocket ; la passerelle le pose dans `alerte.commands`. La simulation répond par un
`command.ack` (**cmd** ; mode, paused) dans `alerte.events`.

| commande | effet |
|---|---|
| `{"type": "inject_alert"}` | bulletin d'évacuation de la mairie, maintenant |
| `{"type": "inject_rumor", "targets": ["A06"]}` | rumeur sur le pont (targets facultatif) |
| `{"type": "close_bridge"}` | ferme le Pont Central |
| `{"type": "pause"}` / `{"type": "resume"}` | met l'horloge simulée en pause / la relance |
| `{"type": "set_mode", "mode": "sync"}` | relance un run dans l'autre mode |
| `{"type": "set_scenario", "scenario": "pont_ouvert"}` | relance un run avec l'autre scénario |
| `{"type": "restart"}` | relance un run avec les mêmes réglages |
| `{"type": "network_down"}` | coupe le réseau mobile maintenant |
| `{"type": "camera", "agent": "A10", "fpv": true}` | régie (par exemple un script de tournage) : la caméra de Godot suit cet habitant, par ses yeux si `fpv` ; la simulation le renvoie dans son `command.ack` |
| `{"type": "regard", "agent": "A10"}` | Godot passe par les yeux de cet habitant (touche V) : le narrateur l'annonce (`narration` avec `regard`), d'après son état réel (destination, ce qu'il croit du pont) |
| `{"type": "fiche", "agent": "A04"}` | Godot garde la fiche de cet habitant ouverte 4 s (une fois par habitant et par run, jamais en rejeu) : le narrateur la commente (`narration` avec `fiche`) en citant mot pour mot son dernier souvenir et la justification de sa dernière décision |
| `{"type": "set_speed", "scale": 10}` | change la vitesse du temps simulé tout de suite (0,5 à 60) ; répond par `run.speed` (**scale**) |
| `{"type": "set_profiles", "profiles": {...}, "settings": {...}}` | interface de gestion : enregistre les habitants et réglages (`data/villageois.json`) et relance ; `{"type": "set_profiles", "reset": true}` les efface |

### Voix (passerelle → Godot, WebSocket seulement)

La passerelle lit avec Piper (voix française « siwis », locale, sans Internet ni LLM) chaque `narration`, puis envoie le
son à Godot : `{"type": "narration.audio",
"run_id", "seq" (l'événement lu), "wav" (WAV en base64)}`. Ces messages ne passent ni par Kafka ni par le JSONL : le son se
refait à partir du texte, y compris au rejeu. Godot joue une sirène avant chaque bulletin, et un fond de pluie et d'eau qui suit la crue.

### Indicateurs (passerelle → Godot et `alerte.indicators`)

La passerelle recalcule les indicateurs à chaque événement avec `sim/indicators.py` (le même code que la simulation)
et publie un événement de type `indicator` (même enveloppe, `agent` = `null`). Son `data` contient les valeurs, plus
`source_seq` et `source_type` (l'événement brut qui a fait bouger l'indicateur, à retrouver par son `seq` dans le JSONL : F6)
et `lag_ms` (délai entre l'émission de cet événement et le calcul).

Valeurs : `safe` et `safe_pct` (à l'abri), `departed`, `depart_delay_avg` (minutes après le premier bulletin de 09:00),
`convergence_refuge` et `refuge_mode` (part des habitants qui visent le refuge le plus choisi), `convergence_bridge`,
`exact_bridge`, `exact_refuge`, `exact_danger` (part qui a juste sur chaque fait), `common_context` et
`common_context_avg` (voir architecture, section 1), `messages` (par type), `verified`, `rumor_relays_before_correction`,
`rumor_corrected`, `refuge_load`, `blocked`, `wet_avg_min` (minutes passées dans l'eau, en moyenne), `truth`.

### Agrégats Spark (`alerte.spark`)

Publiés par `spark/flux_spark.py`, une ligne JSON par run et par fenêtre de 10 s de temps réel (champ `t_proc`). Une
fenêtre est republiée chaque fois qu'elle change (mode `update`), jusqu'à 30 s après sa fin (filigrane).

| champ | sens |
|---|---|
| `debut`, `fin` | bornes de la fenêtre (temps réel) |
| `run_id` | le run |
| `evenements`, `messages`, `departs`, `arrivees`, `victimes` | nombre d'événements de chaque sorte dans la fenêtre |
| `decisions_llm`, `incidents_llm` | décisions prises par un LLM, incidents LLM |
| `niveau_eau_max` | niveau d'eau maximal vu dans la fenêtre (m) |
| `heure_simulee` | heure simulée atteinte (`HH:MM`) |
