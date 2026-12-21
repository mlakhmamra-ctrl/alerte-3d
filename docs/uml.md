# Diagrammes UML, technologie par technologie

Ce document décrit ALERTE 3D en UML, une technologie à la fois. Chaque diagramme est tiré du code du dépôt (fichiers cités sous
chaque schéma) : il montre ce que le système fait, pas une intention. Les diagrammes sont écrits en Mermaid : GitHub les affiche
directement, et l'extension Mermaid de VS Code aussi.

| # | Technologie | Rôle dans le projet | Diagrammes |
|---|---|---|---|
| 0 | Vue d'ensemble | Qui utilise le système et pour quoi | cas d'utilisation |
| 1 | Docker Compose | Lance et relie tous les services | déploiement |
| 2 | Apache Kafka | Transporte les événements et les commandes | composants, séquence |
| 3 | Passerelle Python (websockets, aiokafka) | Relie Kafka et Godot, valide le contrat, calcule les indicateurs | séquence, activité |
| 4 | Simulation Python (asyncio) | Fait vivre le quartier et les 100 habitants | classes, états, activité |
| 5 | LangGraph | Ordonne le cycle de décision d'un habitant | états |
| 6 | Ollama, Groq (LLM) et OpenJev (superviseur) | Font raisonner 20 habitants (56 sur les runs des vidéos) ; OpenJev répond d'abord | séquence |
| 7 | RAG (recherche hybride, embeddings nomic-embed-text) | Rappelle documents et souvenirs avant une décision | activité |
| 8 | PostgreSQL et pgvector | Mémoire des habitants, messages, documents du RAG | classes (modèle de données), séquence |
| 9 | Godot 4 | Visualisation 3D et commandes de l'observateur | classes, séquence |
| 10 | Apache Spark | Analyse des runs (batch) et agrégats sur le flux (streaming) | activité, séquence |
| 11 | GitHub Actions, pytest, ruff | Contrôle qualité à chaque push | activité |

---

## 0. Vue d'ensemble : cas d'utilisation

```mermaid
flowchart LR
    obs(["👤 Observateur<br/>(Godot)"])
    adm(["👤 Organisateur<br/>(page admin/)"])
    ana(["👤 Analyste<br/>(scripts, Spark, pgAdmin)"])
    subgraph sys["Système ALERTE 3D"]
        uc1(("Suivre la crue<br/>en 3D"))
        uc2(("Injecter une alerte,<br/>une rumeur, fermer le pont"))
        uc3(("Inspecter un habitant :<br/>mémoire, décision"))
        uc4(("Changer vitesse, mode,<br/>scénario, relancer"))
        uc5(("Régler les habitants<br/>et les lots de LLM"))
        uc6(("Rejouer un run<br/>sans LLM"))
        uc7(("Analyser les runs :<br/>indicateurs, Spark, SQL"))
    end
    obs --- uc1 & uc2 & uc3 & uc4 & uc6
    adm --- uc5
    ana --- uc6 & uc7
```

---

## 1. Docker Compose : diagramme de déploiement

```mermaid
flowchart TB
    subgraph pc["«nœud» PC Windows (carte NVIDIA)"]
        godot["«artefact» Godot 4<br/>godot/main.tscn"]
        admin["«artefact» Navigateur<br/>admin/index.html, analyse/index.html"]
        subgraph docker["«environnement d'exécution» Docker Compose (docker-compose.yml)"]
            kafka["«conteneur» kafka<br/>apache/kafka:3.8.0 (KRaft)"]
            init["«conteneur» kafka-init<br/>crée les 5 topics puis s'arrête"]
            ollama["«conteneur» ollama<br/>qwen2.5:7b, qwen2.5:0.5b, nomic-embed-text"]
            pull["«conteneur» ollama-pull<br/>télécharge les modèles une fois"]
            gw["«conteneur» gateway<br/>gateway/main.py"]
            pg["«conteneur» postgres<br/>pgvector/pgvector:pg16"]
            sim["«conteneur» sim<br/>sim/main.py"]
            replay["«conteneur» replay<br/>(profil replay)"]
            sb["«conteneur» spark-batch<br/>(profil spark-batch)"]
            sf["«conteneur» spark-flux<br/>(profil spark)"]
        end
        vol[("«volume» ./data<br/>runs JSONL, data/spark")]
        vols[("«volumes» ollama, pgdata, ivy")]
    end
    groq["«nœud externe» API Groq<br/>(LLM_BACKENDS, LLM_REPARTITION=local,groq)"]
    subgraph oj["«environnement d'exécution» Docker Compose d'OpenJev (autre dossier, option)"]
        openjev["«conteneur» OpenJev<br/>modèle Laya 1.0, sur le GPU, port 8080"]
    end

    godot -- "WebSocket :8765" --> gw
    admin -- "WebSocket :8765" --> gw
    gw -- "Kafka :9092" --> kafka
    sim -- "Kafka :9092" --> kafka
    sf -- "Kafka :9092" --> kafka
    replay -- "Kafka :9092" --> kafka
    sim -- "HTTP :11434" --> ollama
    sim -- "HTTPS" --> groq
    sim -- "HTTP :8080 /v1/systemone<br/>(host.docker.internal)" --> openjev
    sim -- "SQL :5432" --> pg
    init -. "dépend de" .-> kafka
    pull -. "dépend de" .-> ollama
    sim --- vol
    sb --- vol
    ollama --- vols
    pg --- vols
```

- `lancer.bat gpu` ajoute `docker/gpu.yml` : la carte NVIDIA est réservée au conteneur `ollama`. `docker/demo.yml`, `docker/api.yml`
  et `docker/faux.yml` sont les autres variantes.
- Ports publiés sur le PC : 8765 (passerelle) et 5440 (PostgreSQL, pour pgAdmin). Ollama n'est pas publié : la simulation le joint à
  l'intérieur du réseau Docker.

---

## 2. Apache Kafka

### 2.1 Diagramme de composants : topics, producteurs, consommateurs

```mermaid
flowchart LR
    sim["«composant» sim"]
    gw["«composant» gateway"]
    sf["«composant» spark-flux"]
    replay["«composant» replay"]
    subgraph k["«composant» Kafka"]
        ev[["alerte.events"]]
        cmd[["alerte.commands"]]
        ind[["alerte.indicators"]]
        dlq[["alerte.dlq"]]
        sp[["alerte.spark"]]
    end
    sim -- "produit (clé = run_id)" --> ev
    replay -- "produit (rejeu)" --> ev
    ev -- "consomme" --> gw
    ev -- "consomme" --> sf
    gw -- "commandes de Godot" --> cmd
    cmd -- "consomme (groupe sim)" --> sim
    gw -- "indicateurs en flux" --> ind
    gw -- "événements non conformes" --> dlq
    sf -- "fenêtres de 10 s" --> sp
```

Le contrat des messages (enveloppe `alerte.event/1` et champs obligatoires par type) est décrit dans [evenements.md](evenements.md).

### 2.2 Diagramme de séquence : un événement, de la simulation à l'écran

```mermaid
sequenceDiagram
    autonumber
    participant A as Agent (sim)
    participant W as World.emit (sim)
    participant F as Journal JSONL
    participant P as PostgreSQL
    participant K as Kafka alerte.events
    participant G as Passerelle
    participant S as spark-flux
    participant V as Godot
    A->>W: emit("agent.depart", refuge, via, path)
    W->>W: seq += 1, enveloppe alerte.event/1
    W->>F: écrit une ligne (rejouable sans LLM)
    W->>P: file d'écriture (asynchrone)
    W->>K: send(clé = run_id)
    par lecture par la passerelle
        K-->>G: message
        G->>G: valid(ev) puis Indicators.feed(ev)
        G-->>V: broadcast WebSocket (événement, puis indicateur)
    and lecture par Spark
        K-->>S: message (micro-lot toutes les 5 s)
    end
```

---

## 3. Passerelle (Python, websockets, aiokafka)

### 3.1 Diagramme d'activité : traitement d'un message Kafka

```mermaid
flowchart TD
    start((début)) --> lire["Lire un message de alerte.events"]
    lire --> json{"JSON lisible et<br/>conforme au contrat ?"}
    json -- non --> dlq["Envoyer le message brut<br/>dans alerte.dlq"] --> lire
    json -- oui --> rs{"type = run.start ?"}
    rs -- oui --> vider["Vider le tampon<br/>et les derniers ticks"] --> garder
    rs -- non --> garder{"type lourd ?<br/>world.tick, flood.update,<br/>metrics, tick"}
    garder -- oui --> dernier["Garder seulement le dernier<br/>de ce type"]
    garder -- non --> tampon["Ajouter au tampon<br/>(4 000 derniers)"]
    dernier --> diff["Diffuser à tous les clients WebSocket"]
    tampon --> diff
    diff --> calc["Indicators.feed(ev)"]
    calc --> nv{"Nouvel indicateur ?"}
    nv -- non --> lire
    nv -- oui --> pub["Diffuser l'indicateur aux clients<br/>et le publier dans alerte.indicators<br/>(avec source_seq et lag_ms)"] --> lire
```

### 3.2 Diagramme de séquence : connexion de Godot et envoi d'une commande

```mermaid
sequenceDiagram
    autonumber
    participant V as Godot
    participant G as Passerelle (handler)
    participant K as Kafka
    participant S as Simulation
    V->>G: ouvre ws://127.0.0.1:8765
    G-->>V: tampon du run en cours (run.start, messages...) puis derniers ticks
    Note over V: la scène est reconstruite même si Godot arrive en cours de run
    V->>G: {"type": "inject_alert"}
    G->>K: alerte.commands
    K-->>S: AIOKafkaConsumer (groupe sim) -> file cmdq
    S->>S: World.command() : bulletin d'évacuation
    S->>K: command.ack, puis official.bulletin, agent.say...
    K-->>G: alerte.events
    G-->>V: diffusion
```

---

## 4. Simulation (Python, asyncio)

### 4.1 Diagramme de classes

```mermaid
classDiagram
    direction LR
    class World {
        +str run
        +str mode
        +str scenario
        +int seed
        +dict agents
        +bool network_up
        +emit(typ, agent, data)
        +send(a, text, claims, kind, origin)
        +bulletin(level, t)
        +rumor(t, targets)
        +close_bridge()
        +retrieve(a, focus) dict
        +command(c)
        +go(cmdq) dict
        +run_sync()
        +run_async()
        +summary() dict
    }
    class Clock {
        +str mode
        +float scale
        +now() float
        +set_scale(scale)
        +pause()
        +resume()
    }
    class Bus {
        +AIOKafkaProducer p
        +start()
        +send(ev)
    }
    class Agent {
        +str id
        +str kind
        +str state
        +int risk
        +str bridge
        +bool danger
        +str refuge
        +list mem
        +list inbox
        +think(w, retrieve)
        +rule_decide(w, now) dict
        +llm_decide(w, now, r) dict
        +conclude(w, d, decided_by, r, t_info, chemin)
        +apply(w, d, now)
        +depart(w, now, via)
        +reroute(w, now, via, reason)
        +step(w, now, dt_s)
    }
    class Flood {
        +str kind
        +float peak
        +level(t) float
        +depth(x, z, t) float
        +cells(t) list
    }
    class Streets {
        +dict nodes
        +path(src, dst, blocked) list
        +length(p) float
    }
    class Indicators {
        +feed(ev, full) dict
        +snap(ev) dict
    }
    class LLM {
        +list backends
        +ask(agent, tier, system, user, schema) dict
        +warmup()
    }
    class Backend {
        +str name
        +str provider
        +dict models
        +int parallel
        +load() float
    }
    class Stats {
        +dict calls
        +dict by_api
        +snap() dict
    }
    class RAG {
        +str mode
        +build()
        +search(query, k) list
        +recall(query, mem, sites, k) list
    }
    class MemoirePG {
        +bool ok
        +bool vector
        +connect(docs, kb) bool
        +souvenir(run, agent, t, texte, tags)
        +message(...)
        +evenement(ev)
        +documents(question, kb, k) list
        +rappel(run, agent, question, ...) list
        +collectif(run) list
        +flush()
    }
    World *-- "1" Clock
    World *-- "1" Flood
    World *-- "1" Streets
    World *-- "1" Indicators
    World *-- "1" LLM
    World *-- "100" Agent : agents
    World o-- "1" Bus
    World o-- "1" RAG : kb
    World o-- "0..1" MemoirePG : pg
    LLM *-- "1..*" Backend
    LLM o-- "1" Stats
    Agent ..> World : émet par
```

Fichiers : [sim/main.py](../sim/main.py) (World, Clock, Bus), [sim/agents.py](../sim/agents.py), [sim/world.py](../sim/world.py)
(Flood, Streets), [sim/indicators.py](../sim/indicators.py), [sim/llm.py](../sim/llm.py), [sim/rag.py](../sim/rag.py),
[sim/memoire_pg.py](../sim/memoire_pg.py).

### 4.2 Diagramme d'états : la vie d'un habitant

```mermaid
stateDiagram-v2
    [*] --> home
    home --> preparing : décision preparer_depart ou partir
    preparing --> walking : prêt (t_ready), décision partir, chemin trouvé
    preparing --> sheltered : aucun chemin praticable, reste chez soi à l'étage
    walking --> arrived : atteint un refuge
    walking --> walking : changer_itineraire, ou retour chez soi
    walking --> sheltered : aucun chemin sûr, ou eau ≥ 30 cm sous les pieds (45 cm s'il ne croit pas au danger ou est téméraire) : bâtiment le plus proche
    walking --> blocked : pris dans une eau trop haute pour marcher
    blocked --> walking : un autre chemin est trouvé
    blocked --> victim : dehors dans l'eau depuis 15 min
    walking --> victim : dehors dans l'eau depuis 15 min
    home --> victim : rez-de-chaussée inondé 15 min, ne peut pas monter
    sheltered --> victim : rez-de-chaussée inondé 15 min, ne peut pas monter (ou bâtiment de plain-pied, 70 cm)
    arrived --> [*]
    sheltered --> [*]
    victim --> [*]
    note right of victim
        agent.distress dès le danger,
        agent.victim après VICTIM_MIN minutes
        (World.distress, sim/main.py)
    end note
```

### 4.3 Diagramme d'activité : les deux modes d'exécution

```mermaid
flowchart TD
    go["World.go() : émet run.start"] --> mode{"mode ?"}
    mode -- sync --> s1["Pas de 30 s simulées"]
    s1 --> s2["Qui veut réfléchir ? (wants)"]
    s2 --> s3["Agents à règles, un par un, dans l'ordre"]
    s3 --> s4["Agents LLM en parallèle<br/>(barrière : le plus lent fixe le pas)"]
    s4 --> s5["Le monde avance de 30 s, événement tick"]
    s5 --> s6{"09:00 + durée<br/>atteinte ?"}
    s6 -- non --> s2
    mode -- async --> a1["Tâche physique : le monde suit l'horloge<br/>(toutes les 0,1 s)"]
    mode -- async --> a2["Une tâche par habitant :<br/>réfléchit à son rythme, latence du LLM comprise"]
    a1 --> a3{"T_END atteint ?"}
    a3 -- non --> a1
    s6 -- oui --> fin["run.end : bilan, flush PostgreSQL"]
    a3 -- oui --> fin
```

---

## 5. LangGraph : diagramme d'états du cycle de décision

Le graphe est compilé une fois et partagé par les 100 habitants ([sim/graphe.py](../sim/graphe.py)). Chaque nœud est une étape ;
les choix sont des arêtes conditionnelles.

```mermaid
stateDiagram-v2
    [*] --> observer
    observer --> [*] : fin (à l'abri, arrivé, victime, LLM en marche)
    observer --> regles : agent à règles
    observer --> se_souvenir : agent LLM
    se_souvenir --> decider : RAG (documents, souvenirs, groupe)
    decider --> croire : réponse valide
    decider --> regles : réponse invalide ou pas de réponse
    croire --> agir
    regles --> agir
    agir --> [*] : agent.think publié avec le chemin suivi
    note right of decider
        Agent.llm_decide : schéma JSON imposé,
        contrôles (incidents invalid_output,
        unsupported_belief, danger_ignored)
    end note
```

---

## 6. Ollama, Groq et OpenJev : diagramme de séquence d'une décision LLM

### 6.1 Supervision par OpenJev (`LLM_SUPERVISEUR=openjev`)

```mermaid
sequenceDiagram
    autonumber
    participant Ag as Agent.decider_llm
    participant J as OpenJev (Laya 1.0, GPU)
    participant L as LLM.ask (Ollama ou Groq)
    participant W as World.incident
    Ag->>J: superviser() : POST /v1/systemone (situation courte, schéma)
    J-->>Ag: une probabilité par action (~0,5 s)
    alt action valide et probabilité ≥ seuil (0,35)
        Ag->>Ag: décision appliquée (supervision = openjev_seul)
    else OpenJev doute
        Ag->>L: ask() (voir 6.2), attente au plus LLM_SUPERVISION_DELAI (20 s)
        alt réponse valide à temps
            L-->>Ag: décision du LLM (supervision = escalade)
        else retard, réponse invalide ou appel précédent encore en cours
            Ag->>W: incident llm_retard
            Ag->>Ag: décision d'OpenJev appliquée (supervision = secours_openjev)
        end
    end
```

### 6.2 Appel au LLM

```mermaid
sequenceDiagram
    autonumber
    participant Ag as Agent.llm_decide
    participant L as LLM.ask
    participant O as Ollama local (GPU)
    participant Q as Groq (secours)
    participant W as World.incident
    Ag->>L: ask(tier big ou small, prompt système, situation, schéma JSON)
    L->>L: _order() : APIs disponibles, la moins chargée d'abord
    L->>O: POST /api/chat (format = schéma)
    alt réponse JSON
        O-->>L: message.content, tokens
        L->>L: contrôle du rôle (role_exit, assistant_posture)
        L-->>Ag: dict (+ _model, _api, _latency_ms)
    else quota, erreur HTTP, API injoignable
        O-->>L: erreur
        L->>L: API en pause (LLM_COOLDOWN)
        L->>Q: POST /chat/completions (json_object)
        Q-->>L: réponse
        L-->>Ag: dict
    else délai dépassé ou JSON illisible
        L->>W: incident timeout ou unparsable
        L-->>Ag: None (le graphe passe aux règles)
    end
    Ag->>Ag: valide action, croyances, refuge
    Ag->>W: incident danger_ignored si eau ≥ 30 cm et « pas de danger »
```

Fichiers : [sim/llm.py](../sim/llm.py), [sim/agents.py](../sim/agents.py).

---

## 7. RAG : diagramme d'activité de la recherche (nœud se_souvenir)

```mermaid
flowchart TD
    q["Question : sujet du moment + situation de l'habitant"] --> pgok{"PostgreSQL<br/>disponible ?"}
    pgok -- oui --> flush["Vider la file d'écriture<br/>(tout ce qui a été vécu est en base)"]
    flush --> emb{"Embedding de la question<br/>disponible ? (nomic-embed-text)"}
    emb -- oui --> h["rag_documents_hybride : plein texte + pgvector<br/>rag_souvenirs_hybride : sens, lieux, personnes, fraîcheur"]
    emb -- non --> t["rag_documents, rag_souvenirs :<br/>plein texte seul"]
    h --> grp{"Inscrit au groupe du quartier<br/>et réseau en service ?"}
    t --> grp
    grp -- oui --> coll["rag_collectif : tableau commun du quartier"]
    grp -- non --> out
    coll --> out["2 documents + 3 souvenirs (+ groupe)<br/>-> prompt du LLM"]
    pgok -- non --> ram["Repli en RAM (sim/rag.py) :<br/>TF-IDF + embeddings, fusion RRF (k = 60)"]
    ram --> out
```

Le corpus du quartier (29 documents, fictifs) est décrit dans [corpus.md](corpus.md).

---

## 8. PostgreSQL et pgvector

### 8.1 Diagramme de classes : le modèle de données (schéma `memoire`)

```mermaid
classDiagram
    direction LR
    class run {
        run_id : text «PK»
        scenario : text
        graine : int
        n_agents : int
        t_debut, t_fin : numeric
    }
    class agent {
        run_id : text «PK, FK»
        agent_id : text «PK»
        nom : text
    }
    class evenement {
        run_id : text «PK, FK»
        seq : int «PK»
        type : text
        t_sim : numeric
        data : jsonb
    }
    class souvenir {
        id : bigserial «PK»
        t_sim : numeric
        texte : text
        tags : text[]
        tsv : tsvector «généré»
        cle : text «généré»
    }
    class message {
        msg_id : text «PK»
        auteur, origine, parent : text
        sauts : int
        genre : text
        claims : jsonb
        t_sim : numeric
    }
    class reception {
        destinataire : text «PK»
        canal : text
        perdu : boolean
        t_recu : numeric
    }
    class fait_collectif {
        sujet, valeur : text «PK»
        premiere_fois, derniere_fois : numeric
        nb_messages : int
        sources : text[]
        officiel : boolean
    }
    class croyance {
        seq : int «PK»
        pont, refuge : text
        danger : boolean
        risque : int
        certitude : numeric
    }
    class verite {
        seq : int «PK»
        pont : text
        danger : boolean
        refuges : text[]
    }
    class document {
        doc_id : text «PK»
        site, topic, source : text
        annee : int
        fiable : boolean
        texte : text
        embedding : vector
    }
    class vecteur {
        cle : text «PK»
        modele : text
        embedding : vector
    }
    run "1" *-- "*" agent
    run "1" *-- "*" evenement
    run "1" *-- "*" message
    run "1" *-- "*" fait_collectif
    run "1" *-- "*" verite
    agent "1" *-- "*" souvenir
    agent "1" *-- "*" croyance
    message "1" *-- "*" reception
    message "0..1" <-- "*" message : parent (relais)
    souvenir ..> vecteur : cle
```

- Déclencheurs : `message_publie` (après insertion d'un message) et `message_recu` (après une réception) tiennent à jour le
  tableau commun `fait_collectif` et les souvenirs des destinataires.
- Fonctions du RAG appelées par la simulation : `rag_documents`, `rag_documents_hybride`, `rag_souvenirs`, `rag_souvenirs_hybride`,
  `rag_collectif`. Vues : `tableau_commun`, `echanges`, `souvenir_compact`.
- Schéma complet : [postgres/01_schema.sql](../postgres/01_schema.sql). Détails : [memoire_postgresql.md](memoire_postgresql.md).

### 8.2 Diagramme de séquence : écritures en arrière-plan, lectures à la demande

```mermaid
sequenceDiagram
    autonumber
    participant W as World
    participant M as MemoirePG
    participant Q as File d'écriture (asyncio.Queue)
    participant E as Écrivain (1 connexion)
    participant DB as PostgreSQL
    participant P as Pool de lecture
    W->>M: evenement(ev), souvenir(...), message(...)
    M->>Q: _push(sql, args) (ne bloque pas la simulation)
    loop en continu
        E->>Q: lit par lots
        E->>DB: INSERT (déclencheurs : fait_collectif, souvenirs reçus)
    end
    Note over W,DB: avant une décision LLM (nœud se_souvenir)
    W->>M: flush()
    M->>Q: attend que la file soit vide
    W->>M: documents(), rappel(), collectif()
    M->>P: SELECT memoire.rag_...(...)
    P->>DB: requête
    DB-->>W: documents, souvenirs, tableau commun
```

---

## 9. Godot 4

### 9.1 Diagramme de classes

```mermaid
classDiagram
    direction LR
    class Main {
        «extends Node3D»
        +WebSocketPeer ws
        +Dictionary agents
        +String sel
        +bool follow
        +bool fpv
        +bool cine
        +Dictionary ind
        +_process(delta)
        +_handle(txt)
        +_start(d)
        +_send(d)
        +_on_button(id)
        +_camera(delta)
        +_hud()
    }
    class WorldBuilder {
        «extends Node3D»
        +build(d)
        +set_level(y, storm)
        +set_cells(depths, level)
        +set_bridge(open)
        +set_refuge(id, n, cap, name)
        +set_damage(ids, lvl)
    }
    class AgentView {
        «extends Node3D»
        +setup(d, skin, hair, cloth)
        +set_state(s)
        +say(txt, secs)
        +tick(delta, ground_y, sel)
    }
    class Shaders {
        terrain, soil, water, foliage
    }
    Main *-- "1" WorldBuilder : world
    Main *-- "100" AgentView : agents
    WorldBuilder ..> Shaders : matériaux
```

Fichiers : [godot/main.gd](../godot/main.gd), [godot/world_builder.gd](../godot/world_builder.gd),
[godot/agent_view.gd](../godot/agent_view.gd), [godot/shaders/](../godot/shaders/).

### 9.2 Diagramme de séquence : de l'événement à l'image

```mermaid
sequenceDiagram
    autonumber
    participant G as Passerelle
    participant M as Main (_process, chaque image)
    participant WB as WorldBuilder
    participant AV as AgentView
    participant U as Panneaux (HUD)
    G-->>M: run.start (carte, rues, maisons, habitants)
    M->>WB: build(d) : terrain, rivière, ponts, refuges
    M->>AV: setup() pour chaque habitant
    loop chaque image
        M->>M: ws.poll() puis _handle(txt) pour chaque paquet
        alt world.tick
            M->>AV: position cible, vitesse, état, profondeur d'eau
            M->>WB: set_bridge(ouvert ou fermé)
        else flood.update
            M->>WB: set_cells(profondeur par cellule)
        else agent.think / agent.belief / agent.say
            M->>U: fiche, mémoire, fil en direct
        else indicator
            M->>U: indicateurs et courbes
        else house.damage
            M->>WB: set_damage(maisons, niveau)
        end
        M->>AV: tick() : déplacement interpolé vers la cible
        M->>WB: set_level(niveau d'eau lissé)
        M->>M: _camera() : libre, suivie (F), par les yeux (V)
    end
    Note over M: un clic ou une touche (A, U, B, Espace, R...) appelle _send() vers la passerelle
```

---

## 10. Apache Spark

### 10.1 Diagramme d'activité : analyse batch (bronze, argent, or)

```mermaid
flowchart TD
    b["Bronze : data/runs/*.jsonl et data/etude/*/*.jsonl<br/>(un événement par ligne)"] --> lire["lire() : enveloppe alerte.event/1, lecture parallèle"]
    lire --> vol["table_volume : événements par type et par fichier"]
    lire --> filt["Retirer les événements lourds<br/>(world.tick, flood.update, tick, metrics)"]
    filt --> a["Argent : evenements/ en Parquet,<br/>partitionné par type"]
    filt --> runs["table_runs : bilan run.end + profils run.start"]
    runs --> cfg["table_par_config"]
    runs --> hab["table_habitants"] --> prof["table_par_profil"]
    filt --> diff["table_diffusion : messages par minute"]
    cfg & prof & diff & vol --> o["Or : tables Parquet + rapport_spark.md<br/>(data/spark/)"]
```

### 10.2 Diagramme de séquence : agrégats en direct (Structured Streaming)

```mermaid
sequenceDiagram
    autonumber
    participant K as Kafka alerte.events
    participant S as spark-flux (flux_spark.py)
    participant C as Checkpoint (data/spark/checkpoints)
    participant O as Kafka alerte.spark
    loop toutes les 5 s (micro-lot)
        S->>K: lit les nouveaux messages
        S->>S: from_json(ENVELOPPE), horodatage t_proc
        S->>S: filigrane 30 s, fenêtres de 10 s par run
        S->>S: compte événements, messages, départs, arrivées,<br/>victimes, décisions LLM, incidents, niveau d'eau max
        S->>C: enregistre l'avancement
        S->>O: fenêtres mises à jour (JSON, clé = run_id)
    end
```

Fichiers : [spark/analyse_spark.py](../spark/analyse_spark.py), [spark/flux_spark.py](../spark/flux_spark.py). Détails : [spark.md](spark.md).

---

## 11. GitHub Actions, pytest et ruff : diagramme d'activité du contrôle qualité

```mermaid
flowchart TD
    push(["push ou pull request"]) --> co["actions/checkout"]
    co --> java["Java 17 (Temurin) : Spark tourne sur la JVM"]
    java --> py["Python 3.12 + cache pip"]
    py --> dep["pip install -r requirements-dev.txt"]
    dep --> ruff{"ruff check sim gateway<br/>tools spark tests"}
    ruff -- erreur --> ko(["échec"])
    ruff -- ok --> tests{"python -m pytest<br/>unitaires, chaîne LLM (faux Ollama),<br/>reproductibilité, Spark"}
    tests -- échec --> ko
    tests -- ok --> ok(["succès"])
```

Fichier : [.github/workflows/qualite.yml](../.github/workflows/qualite.yml).
