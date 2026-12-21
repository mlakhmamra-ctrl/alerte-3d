"""ALERTE 3D — décisions humaines et évacuation collective pendant une crue (fiche ALERTE, thématique ESSAIM).
Simulation Python : monde (crue, rues, refuges) + N_AGENTS habitants (les 12 de la fiche, dont 4 LLM, puis des voisins générés, dont 16 LLM par défaut ; LLM via Ollama ou une API). Tous les événements vont dans Kafka
(topic alerte.events) et dans data/runs/<run_id>.jsonl. La passerelle (gateway/) les relaie à Godot.
Modes : async (chacun à son rythme, latence réelle du LLM comprise) / sync (pas de 30 s simulées, on attend le plus lent)."""
import asyncio, json, math, os, random, time, uuid
from agents import Agent, SEV, who, CORRECTION as LLM_CORRECTION
from corpus import DOCS
from indicators import Indicators
from llm import LLM, Stats, backends_from_env
from memoire_pg import MemoirePG
from narrateur import Narrateur
from profiles import population, extra_llm_ids, apply_overrides, add_batch, CANAUX, MAX_AGENTS
from rag import RAG
from world import Flood, Streets, REFUGES, REFUGE_R, BRIDGE, CRUES, heightmap, hm, t_of, ekey, X0, X1, Z0, Z1, CELL, NX, NZ, RIVER_Z, RIVER_W, BED_Y, S as WORLD_SCALE, PASS_X, EXTENDED

def env(k, d):
    """Lit une variable d'environnement (.env) avec une valeur par défaut, en retirant un éventuel commentaire « # … » en fin de ligne."""
    return os.getenv(k, str(d)).split("#")[0].strip()
KAFKA = env("KAFKA", "")                                    # vide = pas de Kafka (tests, lots de runs) : fichier JSONL seulement
OLLAMA = env("OLLAMA_URL", "http://ollama:11434")          # les API LLM elles-mêmes sont lues par llm.backends_from_env
N = int(env("N_AGENTS", 12)); MODE = env("MODE", "async"); SCALE = float(env("TIME_SCALE", 1))   # 1 = temps réel : 1 s simulée = 1 s réelle
LLM_IDS = [x.strip() for x in env("LLM_AGENTS", "A04,A05,A06,A11").split(",") if x.strip() and x.strip() != "none"]
EXTRA_IDS, EXTRA_BIG = extra_llm_ids(N, int(env("LLM_EXTRA", 0)) if LLM_IDS else 0)   # LLM_EXTRA : habitants générés qui pensent aussi avec un LLM
LLM_IDS += [x for x in EXTRA_IDS if x not in LLM_IDS]
REPARTITION = [x.strip() for x in env("LLM_REPARTITION", "").split(",") if x.strip()]   # local,groq : habitants LLM répartis à tour de rôle (vide = toutes les API)
SCENARIO = env("SCENARIO", "pont_ferme")                    # pont_ouvert : crue modérée, rumeur fausse ; pont_ferme : crue forte, pont fermé à 09:20
UPDATE_AT = t_of(env("UPDATE_AT", "09:30"))                 # H1 : mise à jour de la mairie à 09:10 ou 09:30
RUMOR_AT = env("RUMOR_AT", "09:20"); RUMOR_TO = [x.strip() for x in env("RUMOR_TO", "A06,A09").split(",") if x.strip()]
SEED = int(env("SEED", 1)); BATCH = int(env("BATCH", 0)); REPLAY = env("REPLAY_FILE", ""); RUNS = env("RUNS_DIR", "/data/runs")
TIMEOUT = float(env("LLM_TIMEOUT", 90)); TEMP = float(env("LLM_TEMPERATURE", .7))
SUPERVISEUR = env("LLM_SUPERVISEUR", "")                        # API OpenJev de LLM_BACKENDS qui répond en premier à chaque décision LLM (vide : pas de supervision)
SUP_SEUIL = float(env("LLM_SUPERVISION_SEUIL", .35)); SUP_DELAI = float(env("LLM_SUPERVISION_DELAI", 20))
THINK_EVERY = float(env("THINK_EVERY", 4)); LLM_MIN_GAP = float(env("LLM_MIN_GAP", 1)); RAG_MODE = env("RAG_MODE", "hybrid"); EMBED_MODEL = env("EMBED_MODEL", "nomic-embed-text")
T_START, T_END = t_of("09:00"), t_of(env("T_END", "10:00"))
SCHEMA = "alerte.event/1"; TOPIC = "alerte.events"
KAFKA_DELAI = float(env("KAFKA_DELAI", 5))                    # s : au-delà, un envoi vers Kafka est abandonné (la simulation ne se fige pas)
MEMOIRE = env("MEMOIRE", "postgres")                         # postgres : mémoire et RAG dans PostgreSQL (repli en RAM si la base ne répond pas) ; ram : comme avant
PG_DSN = env("PG_DSN", "postgresql://postgres:alerte@postgres:5432/alerte")
DOC = {d["id"]: d for d in DOCS}
PEAK = {"pont_ouvert": 0.32, "pont_ferme": 0.75}
DT = 5.0                                                     # pas physique (s simulées)
# conséquences de la crue (paramètres de maquette, pas des données réelles) : en danger, victime, dégâts des maisons
OUT_DANGER = float(env("OUT_DANGER", .3))                    # m d'eau : dehors, en danger
IN_DANGER = float(env("IN_DANGER", .5))                      # m d'eau au rez-de-chaussée : en danger si l'on ne peut pas monter à l'étage
FLAT_DANGER = float(env("FLAT_DANGER", .7))                  # m d'eau : en danger dans un bâtiment de plain-pied (adulte valide, sans étage)
VICTIM_MIN = float(env("VICTIM_MIN", 15))                    # min en détresse avant de devenir victime
DAMAGE = ((.5, "sinistree"), (.2, "graves"), (.05, "legers"))   # m d'eau devant la maison -> niveau de dégâts
CRUE = env("CRUE", "rapide")                                 # lente, rapide (fiche) ou eclair : vitesse de montée de l'eau (world.CRUES)
PANNE_RESEAU = env("PANNE_RESEAU", "none")                   # "09:40" : le réseau mobile tombe (téléphone et groupe coupés) ; none = jamais
SPEED_MAX = 60.0                                             # vitesse maximale réglable en cours de run (60 = 1 min simulée par seconde)
FACE_DIST = 15.0                                             # m : à portée de voix, on se parle de vive voix (pas besoin de réseau)
SIREN_R = 90.0 * WORLD_SCALE                                 # m autour de la place : on entend la sirène de la mairie
FAMILY_WAIT = float(env("FAMILY_WAIT", 5))                   # min : un habitant prêt attend au plus ce temps les autres membres de son foyer
DELAY = {"face_a_face": (.1, .5), "telephone": (.3, 1.5), "groupe": (.5, 3.0)}   # min avant d'être lu, par canal
NARRATEUR = env("NARRATEUR", "1") == "1"                    # narrateur IA (sim/narrateur.py) : seulement en direct (Kafka), jamais dans les tests ni les lots
NARRATEUR_TOUS = float(env("NARRATEUR_TOUS", 10))            # min simulées sans moment fort avant que le narrateur reparle
NARRATEUR_ECART = float(env("NARRATEUR_ECART", 2))           # min simulées au moins entre deux narrations (et 20 s réelles)
SCENE = env("SCENE", "")                                     # enregistrement de scène : habitants suivis en détail (A04,A06 ; all = tous), voir docs/scene.md
VILLAGEOIS = env("VILLAGEOIS_FILE", os.path.join(os.path.dirname(RUNS.rstrip("/")) or ".", "villageois.json"))   # réglages de l'interface de gestion

def custom():
    """Réglages enregistrés par l'interface de gestion : {"settings": {...}, "profiles": {id: {...}}}. Vide si aucun."""
    try:
        with open(VILLAGEOIS, encoding="utf-8") as f: c = json.load(f)
        return c if isinstance(c, dict) else {}
    except (OSError, ValueError): return {}

def apply_settings(cs):
    """Applique les réglages enregistrés par la page de gestion des villageois (mode, scénario, crue, vitesse) aux variables globales, en refusant les valeurs invalides."""
    global MODE, SCENARIO, CRUE, PANNE_RESEAU, SCALE
    if cs.get("mode") in ("sync", "async"): MODE = cs["mode"]
    if cs.get("scenario") in PEAK: SCENARIO = cs["scenario"]
    if cs.get("crue") in CRUES: CRUE = cs["crue"]
    try: SCALE = max(.5, min(SPEED_MAX, float(cs["vitesse"]))) if "vitesse" in cs and SCALE > 0 else SCALE   # 0 (lots de runs) : inchangé
    except (TypeError, ValueError): pass
    p = str(cs.get("panne_reseau", PANNE_RESEAU))
    if p == "none" or (len(p) == 5 and p[2] == ":" and p.replace(":", "").isdigit()): PANNE_RESEAU = p
DEFAULTS = {"mode": MODE, "scenario": SCENARIO, "crue": CRUE, "panne_reseau": PANNE_RESEAU, "vitesse": SCALE}   # valeurs de .env, rétablies par « réinitialiser »

def ev_base(typ, agent, data, run="control", seq=0, t_sim=-1):
    """Construit l'enveloppe commune à tous les événements (contrat alerte.event/1 : schéma, run, numéro, type, heures simulée et réelle, habitant, données)."""
    return {"schema": SCHEMA, "run_id": run, "seq": seq, "type": typ, "t_sim": t_sim, "t_proc": int(time.time() * 1000), "agent": agent, "data": data}

class Bus:
    """Envoi des événements vers Kafka (topic alerte.events). Sans Kafka (KAFKA vide, lots de runs, tests), les envois sont simplement ignorés."""
    def __init__(s):
        """Pas encore de producteur Kafka : il est créé par start()."""
        s.p = None; s.pause_jusqua = 0.0; s.perdus = 0
    async def start(s):
        """Ouvre la connexion à Kafka si une adresse est configurée."""
        if KAFKA:
            from aiokafka import AIOKafkaProducer
            s.p = AIOKafkaProducer(bootstrap_servers=KAFKA, linger_ms=5); await s.p.start()
    async def send(s, ev):
        """Publie un événement en JSON sur Kafka ; la clé est l'identifiant du run, pour garder l'ordre des événements d'un même run.
        Kafka ne doit jamais figer la simulation (le fichier JSONL reste la référence) : un envoi qui attend plus de KAFKA_DELAI s
        est abandonné, et Kafka est laissé de côté 30 s avant de réessayer ; les événements non envoyés sont comptés (perdus)."""
        if not s.p: return
        if time.monotonic() < s.pause_jusqua: s.perdus += 1; return
        try: await asyncio.wait_for(s.p.send(TOPIC, json.dumps(ev, ensure_ascii=False).encode(), key=str(ev["run_id"]).encode()), KAFKA_DELAI)
        except Exception as ex:
            s.perdus += 1; s.pause_jusqua = time.monotonic() + 30
            print(f"Kafka ne répond pas ({ex!r:.80}) : événements gardés dans le fichier JSONL, nouvel essai dans 30 s ({s.perdus} non envoyés)", flush=True)

class Clock:
    """Horloge simulée (minutes depuis minuit). En mode sync elle n'avance que lorsque la simulation la fait avancer ; en mode async elle suit le temps réel multiplié par la vitesse, et sait se mettre en pause."""
    def __init__(s, mode, scale):
        """Démarre l'horloge à 09:00 (T_START) avec le mode et la vitesse donnés."""
        s.mode, s.scale = mode, scale; s.fixed = s.base = T_START; s.start = time.monotonic(); s.paused_at = None; s.lost = 0.0
    def now(s):
        """Heure simulée actuelle, en minutes : fixée par la boucle en sync, calculée depuis le temps réel (moins les pauses) en async."""
        if s.mode == "sync": return s.fixed
        ref = s.paused_at if s.paused_at is not None else time.monotonic()
        return s.base + (ref - s.start - s.lost) * s.scale / 60.0
    def set_scale(s, scale):                  # change la vitesse en cours de run, sans saut de l'horloge simulée
        """Change la vitesse en cours de run sans faire sauter l'heure simulée (commande + / - de Godot)."""
        s.base = s.now(); s.start = s.paused_at if s.paused_at is not None else time.monotonic(); s.lost = 0.0; s.scale = scale
    def pause(s):
        """Met l'horloge en pause (commande Pause de Godot)."""
        if s.paused_at is None: s.paused_at = time.monotonic()
    def resume(s):
        """Reprend après une pause : la durée de la pause est retirée du temps écoulé."""
        if s.paused_at is not None: s.lost += time.monotonic() - s.paused_at; s.paused_at = None
    @property
    def paused(s):
        """Vrai si l'horloge est en pause."""
        return s.paused_at is not None

class World:
    """Un run complet : le quartier, la crue, les habitants, les messages, les refuges, les indicateurs, et l'écriture de chaque événement (fichier JSONL, Kafka, PostgreSQL). Un objet World par run."""
    def __init__(s, bus, kb, seed, mode, scenario, pg=None):
        """Prépare un run : graine du hasard, identifiant, fichier JSONL, horloge, client LLM, quartier, population, refuges, scénario du pont et état initial de tous les compteurs."""
        s.bus, s.kb, s.mode, s.scenario, s.pg = bus, kb, mode, scenario, pg
        s.rng = random.Random(seed); s.seed = seed; s.run = uuid.uuid4().hex[:8]; s.seq = 0
        os.makedirs(RUNS, exist_ok=True); s.file = open(f"{RUNS}/{s.run}.jsonl", "w", encoding="utf-8")
        s.clock = Clock(mode, SCALE if SCALE > 0 else 60.0); s.stats = Stats(); s.ind = Indicators(); s.stop = asyncio.Event(); s.auto = False
        s.llm = LLM(backends_from_env(env, OLLAMA), TIMEOUT, TEMP, s.stats, s.incident, float(env("LLM_COOLDOWN", 60)), SUPERVISEUR, SUP_SEUIL, SUP_DELAI); s.think_every = THINK_EVERY
        s.streets = Streets(); s.flood = Flood(PEAK.get(scenario, .75), CRUE); s.network_up = True
        s.bridge_open = True; s.bridge_close_at = t_of("09:20") if scenario == "pont_ferme" else None
        cu = s.custom = custom(); s.profiles = population(N, set(LLM_IDS), s.rng, big_ids=("A04", "A05", *EXTRA_BIG))
        for k, lot in enumerate((cu.get("settings") or {}).get("lots") or [], 1):      # lots ajoutés depuis l'interface de gestion
            if isinstance(lot, dict): add_batch(s.profiles, lot, s.rng, k)
        s.profiles = apply_overrides(s.profiles, cu.get("profiles", {}))
        s.agents = {}
        ids = [p["id"] for p in s.profiles]
        s.scene = set(ids) if SCENE == "all" else {x.strip() for x in SCENE.split(",") if x.strip() in ids}
        for p in s.profiles:
            home = s.streets.add_home(p["id"], *p["pos"])
            a = Agent(p, home, random.Random(s.rng.random())); s.agents[a.id] = a
            if a.kind != "rule": a.last_think = T_START - LLM_MIN_GAP + a.rng.uniform(0, LLM_MIN_GAP)   # premières réflexions LLM étalées, pas toutes à 09:00
        s.llm.assign(s.agents.values(), REPARTITION)                    # API attitrée de chaque habitant LLM (local, groq… à tour de rôle)
        for a in s.agents.values(): a.model = s.llm.model_of(a.kind, a.api)
        s.families = {}
        for a in s.agents.values(): s.families.setdefault(a.p["famille"], []).append(a.id)
        for a in s.agents.values(): a.family = set(s.families[a.p["famille"]]) - {a.id}
        s.houses = {f: {"pos": s.agents[ids[0]].p["pos"], "ids": ids, "max": 0.0, "level": None} for f, ids in s.families.items()}
        s.llm_ids = [a.id for a in s.agents.values() if a.kind != "rule"]
        if s.pg and s.pg.ok:                                             # la mémoire de chaque habitant part aussi dans PostgreSQL
            s.pg.start_run(s.run, scenario, seed, T_START, T_END, [(a.id, a.name) for a in s.agents.values()])
            for a in s.agents.values():
                for t, text, tags in a.mem: s.pg.souvenir(s.run, a.id, t, text, tags)   # souvenirs d'avant la crue (profils)
                a.sink = s.souvenir
        s.near = {}; s.street_nodes = sorted({n for k in s.streets.meta for n in k})   # caches : points visibles, carrefours
        s.occupancy = {r: [] for r in REFUGES}; s.msg_id = 0; s.truth_last = None; s.t_phys = T_START; s.next_tick = T_START; s.next_flood = T_START
        s.schedule = [(T_START, "bulletin", {"level": "vigilance"}), (UPDATE_AT, "bulletin", {"level": "evacuation"})]
        if RUMOR_AT and RUMOR_AT != "none": s.schedule.append((t_of(RUMOR_AT), "rumor", {}))
        if s.bridge_close_at: s.schedule.append((s.bridge_close_at, "close_bridge", {}))
        if PANNE_RESEAU != "none": s.schedule.append((t_of(PANNE_RESEAU), "network_down", {}))
        s.schedule.sort(key=lambda x: x[0]); s.t_evt = None; s.last_cmd = {}
        s.narr = None
        if NARRATEUR and KAFKA and not BATCH:                            # en direct seulement : les runs de test et d'étude restent identiques
            s.narr = Narrateur(tous=NARRATEUR_TOUS, ecart=NARRATEUR_ECART, tier=env("NARRATEUR_MODELE", "big"))
            s.narr.indic = lambda: s.ind.snap({})                       # indicateurs d'émergence (sans avancer leur intégrale)
            texte = [b for b in backends_from_env(env, OLLAMA) if b.provider != "openjev"]      # OpenJev ne rédige pas : le narrateur a besoin de texte
            if LLM_IDS and texte: s.narr.llm = LLM(texte, float(env("NARRATEUR_TIMEOUT", 10)), .4, Stats(), s.narr._incident)

    # ---------- événements ----------
    async def emit(s, typ, agent=None, **data):
        """Écrit un événement : numéro de séquence, heure simulée, ligne dans le fichier JSONL, mise à jour des indicateurs, copie dans PostgreSQL et envoi sur Kafka. Toute la sortie de la simulation passe par ici."""
        s.seq += 1; ev = ev_base(typ, agent, data, s.run, s.seq, round(s.t_evt if s.t_evt is not None else s.clock.now(), 3))
        s.file.write(json.dumps(ev, ensure_ascii=False) + "\n"); s.file.flush(); s.ind.feed(ev, full=False)
        if s.pg: s.pg.evenement(ev)
        if s.narr and typ != "narration": s.narr.feed(ev)
        await s.bus.send(ev)
    def souvenir(s, a, t, text, tags, msg):                      # Agent.remember -> PostgreSQL
        """Recopie un souvenir d'habitant (Agent.remember) dans PostgreSQL, si la mémoire en base est active."""
        if s.pg: s.pg.souvenir(s.run, a.id, t, text, tags, msg)

    async def incident(s, a, kind, detail):
        """Compte et publie un incident (llm.incident) : réponse illisible, délai dépassé, croyance sans source, danger ignoré…"""
        s.stats.inc += 1; s.stats.kinds[kind] = s.stats.kinds.get(kind, 0) + 1
        await s.emit("llm.incident", a.id if a else None, kind=kind, detail=detail)

    # ---------- messages ----------
    async def send(s, a, text, claims, kind, origin, hops=0, parent=None, to=None):
        """Un habitant envoie un message à ses contacts : choisit le canal de chacun, tire un délai de lecture, dépose le message dans leur boîte, note les destinataires injoignables, enregistre le message (PostgreSQL, souvenirs) et publie agent.say. Un même texte n'est envoyé qu'une fois par habitant."""
        now = s.clock.now(); key = (text, kind)
        if key in a.sent_keys: return
        a.sent_keys.add(key); s.msg_id += 1; mid = f"m{s.msg_id}"; want = [c for c in (to or a.p["contacts"]) if c in s.agents]
        to, canaux, lost = [], {}, []
        for c in want:
            b = s.agents[c]; ch = s.canal(a, b, kind)
            if ch is None: lost.append(c); continue
            lo, hi = DELAY[ch]
            delay = s.rng.uniform(lo, hi) + (1 if b.state == "walking" and ch != "face_a_face" else 0)   # on lit moins vite en marchant
            b.inbox.append({"id": mid, "src": a.id, "origin": origin, "hops": hops, "text": text, "claims": claims, "kind": kind, "canal": ch,
                            "level": claims.get("level", "alerte"), "t_sent": now, "t_deliver": now + delay, "parent": parent})
            to.append(c); canaux[c] = ch
        if s.pg:
            s.pg.message(s.run, mid, a.id, origin, parent, hops, kind, text, claims, now,
                         [(c, canaux[c], s.agents[c].inbox[-1]["t_deliver"], False) for c in to] + [(c, None, None, True) for c in lost])
        if lost:
            a.remember(now, f"{hm(now)} — impossible de joindre {', '.join(lost)} (pas de réseau ni de moyen commun)", "message")
            await s.emit("message.lost", a.id, to=lost, kind=kind, msg_id=mid, reason="réseau coupé" if not s.network_up else "aucun canal commun")
        if not to: return
        a.remember(now, f"{hm(now)} — j'ai écrit à {', '.join(to)} : « {text} »", "message", *[c for c in to], msg=mid)
        await s.emit("agent.say", a.id, to=to, text=text, kind=kind, origin=origin, hops=hops, msg_id=mid, parent=parent, claims=claims, decider=a.kind, model=a.model,
                     canaux=canaux)

    def canal(s, a, b, kind):
        """Moyen par lequel a joint b : de vive voix (même foyer ou à portée de voix), sinon téléphone ou groupe du quartier
        (réseau mobile nécessaire, et il faut que les deux aient ce moyen). None : impossible de le joindre."""
        if b.id in a.family or math.dist((a.x, a.z), (b.x, b.z)) <= FACE_DIST: return "face_a_face"
        if not s.network_up: return None
        both = set(a.p.get("canaux", [])) & set(b.p.get("canaux", []))
        if kind in ("relais", "message") and "groupe" in both: return "groupe"        # on fait suivre sur le groupe du quartier
        return "telephone" if "telephone" in both else "groupe" if "groupe" in both else None

    async def network_down(s):
        """Coupe le réseau mobile (commande ou PANNE_RESEAU) : téléphone et groupe du quartier ne passent plus, seule la voix reste."""
        if not s.network_up: return
        s.network_up = False; await s.emit("network.down", None, at=round(s.clock.now(), 2), canaux=["telephone", "groupe"])

    async def family_wait(s, a, t):
        """a est prêt : attend-il encore sa famille ? Au premier appel il prévient les membres pas encore prêts (de vive voix).
        Un membre à règles qui était encore chez lui se met à préparer son départ ; un membre LLM décide lui-même."""
        # trié : un set n'a pas d'ordre stable d'un lancement à l'autre (sinon les runs ne sont pas reproductibles)
        late = [m for m in (s.agents[i] for i in sorted(a.family)) if m.state == "home" or (m.state == "preparing" and t < m.t_ready)]
        if not late or t >= a.t_ready + FAMILY_WAIT: return False
        if not a.family_called:
            a.family_called = True
            await s.send(a, "On part au refuge, prépare-toi vite, je t'attends.", {"danger": True, "level": "evacuation", "refuge": a.refuge if a.refuge in REFUGES else None},
                         "famille", origin=a.id, to=[m.id for m in late])
            for m in late:
                if m.state == "home" and m.kind == "rule": await m.start_prep(s, t, why=f"{a.name} me demande de partir avec la famille")
        return True

    async def family_join(s, a, t):
        """a vient de partir : les membres de son foyer prêts partent avec lui, vers le même refuge, à l'allure du plus lent."""
        group = [a] + [m for m in (s.agents[i] for i in sorted(a.family)) if m.state == "preparing" and t >= m.t_ready]
        if len(group) == 1: return
        for m in group[1:]:
            m.refuge = a.refuge; await m.depart(s, t, a.via if a.via in ("pont_central", "passage_hauteurs") else None)
        walking = [m for m in group if m.state == "walking"]
        pace = min(m.p["mob"] for m in walking)
        for m in walking: m.pace = pace

    async def observation_message(s, a, what):
        """Un habitant à règles prévient ses contacts de ce qu'il a vu (pont fermé, eau près de chez lui), selon sa tendance à relayer. Les agents LLM écrivent eux-mêmes leurs messages."""
        if a.kind != "rule" or a.rng.random() > max(.5, a.p["relay"]): return     # les agents LLM rédigent eux-mêmes au tour suivant
        now = s.clock.now()
        if what == "pont_ferme": txt, cl = f"J'ai vu à {hm(now)} que le Pont Central est fermé, passez par le Passage des Hauteurs.", {"bridge": "ferme", "danger": True, "level": "alerte"}
        else: txt, cl = f"À {hm(now)} il y a déjà {int(a.water_seen * 100)} cm d'eau près de chez moi.", {"danger": True, "level": "alerte"}
        await s.send(a, txt, cl, "observation", origin=a.id)

    def deliver(s, a, t):
        """Messages remis entre le pas précédent et t. Seuls ceux pas encore remis sont parcourus (la boîte ne fait que grossir)."""
        if len(a.inbox) > a.n_pending: a.pending += a.inbox[a.n_pending:]; a.n_pending = len(a.inbox)
        if not a.pending: return []
        new = [m for m in a.pending if s.t_phys < m["t_deliver"] <= t]
        a.pending = [m for m in a.pending if m["t_deliver"] > t]
        for m in new:
            a.dirty = True
            if m["claims"].get("danger") or SEV.get(m["level"], 0) >= 60: a.confirm.add(m["origin"])
            a.remember(m["t_deliver"], f"{hm(m['t_deliver'])} — {who(m['src'], s.agents)} m'a écrit : « {m['text']} »", "message", m["src"], m["origin"],
                       *(["pont"] if m["claims"].get("bridge") else []), msg=m["id"])
        return new

    # ---------- monde ----------
    def truth(s, t):
        """Vérité : pont, danger, refuges encore accessibles depuis la place (place libre + chemin avec moins de 50 cm d'eau)."""
        blocked = set() if s.bridge_open else {ekey(*BRIDGE)}
        nodes, depth = s.streets.nodes, s.flood.depth                   # une profondeur par carrefour, pas une par rue qui y arrive
        deep = {n for n in s.street_nodes if depth(*nodes[n], t) >= .5}
        wet = {k for k in s.streets.meta if k[0] in deep or k[1] in deep}
        acc = [r for r, R in REFUGES.items() if len(s.occupancy[r]) < R["cap"] and s.streets.path("PLACE", R["node"], blocked | wet)[0]]
        return {"bridge": "ouvert" if s.bridge_open else "ferme", "danger": t >= s.flood.t_bank, "refuges": acc}

    async def bulletin(s, level, t):
        """Diffuse un bulletin de la mairie (vigilance à 09:00, puis évacuation) à tous les habitants qui le reçoivent, avec l'état réel du pont au moment du bulletin."""
        tr = s.truth(t)
        if level == "vigilance": txt = "Mairie, 09:00 : vigilance crue. La rivière va monter ce matin. Préparez-vous à partir vers un refuge."; cl = {"danger": False, "level": "vigilance"}
        else:
            txt = (f"Mairie, {hm(t)} : évacuation des Quais. Le Pont Central est {'OUVERT' if tr['bridge'] == 'ouvert' else 'FERMÉ, prenez le Passage des Hauteurs'}. "
                   f"Refuges : Gymnase des Hauteurs (rive nord) et École des Tilleuls (7 places)."
                   + (" Ouest du quartier : Église Saint-Roch. Est du quartier : Collège du Plateau, ou Salle des Fêtes du Moulin." if EXTENDED else ""))
            cl = {"danger": True, "bridge": tr["bridge"], "refuge": "gymnase", "level": "evacuation"}
        s.msg_id += 1; mid = f"m{s.msg_id}"; who_got = []; canaux = {}; missed = []
        place = s.streets.nodes["PLACE"]
        for a in s.agents.values():
            silent = a.rng.random() < .1 and level == "vigilance"                # téléphone en silencieux : certains ratent le premier bulletin
            ch = ("officiel" if s.network_up and "telephone" in a.p.get("canaux", []) and not silent else
                  "radio" if "radio" in a.p.get("canaux", []) and a.state in ("home", "preparing", "sheltered") else
                  "sirene" if level == "evacuation" and math.dist((a.x, a.z), place) <= SIREN_R else None)
            if ch is None: missed.append(a.id); continue
            text, claims = (("Sirène de la mairie : signal d'évacuation.", {"danger": True, "level": "evacuation"}) if ch == "sirene" else (txt, cl))
            a.inbox.append({"id": mid, "src": "mairie", "origin": "mairie", "hops": 0, "text": text, "claims": claims, "kind": "officiel", "level": level, "canal": ch,
                            "t_sent": t, "t_deliver": t + a.rng.uniform(0, 3), "verified": True, "parent": None}); who_got.append(a.id); canaux[a.id] = ch
        if s.pg: s.pg.message(s.run, mid, None, "mairie", None, 0, "officiel", txt, cl, t,
                              [(x, canaux[x], s.agents[x].inbox[-1]["t_deliver"], False) for x in who_got])
        await s.emit("official.bulletin", None, level=level, text=txt, claims=cl, msg_id=mid, to=who_got, canaux=canaux, missed=missed)

    async def rumor(s, t, targets=None):
        """Injecte la rumeur : un message anonyme qui affirme l'inverse de l'état du pont, envoyé à quelques habitants (RUMOR_TO ou tirés au hasard). L'événement rumor dit si elle est vraie ou fausse."""
        claim = "ferme" if s.bridge_open else "ouvert"
        txt = "Le Pont Central est fermé, il ne faut plus passer par là !" if claim == "ferme" else "Le Pont Central est rouvert, c'est le plus rapide !"
        if claim == "ferme" and s.bridge_close_at and s.bridge_close_at <= t + 1: claim_true = True
        else: claim_true = (claim == "ferme") == (not s.bridge_open)
        tg = [x for x in (targets or RUMOR_TO) if x in s.agents] or s.rng.sample(list(s.agents), min(2, len(s.agents)))
        s.msg_id += 1; mid = f"m{s.msg_id}"
        for x in tg:
            s.agents[x].inbox.append({"id": mid, "src": "anonyme", "origin": "anonyme", "hops": 0, "text": txt, "claims": {"bridge": claim, "danger": True, "level": "alerte"},
                                      "kind": "rumeur", "level": "alerte", "t_sent": t, "t_deliver": t + .2, "parent": None})
        if s.pg: s.pg.message(s.run, mid, None, "rumeur", None, 0, "rumeur", txt, {"bridge": claim, "danger": True, "level": "alerte"}, t,
                              [(x, None, t + .2, False) for x in tg])
        await s.emit("rumor", None, text=txt, claim=claim, targets=tg, msg_ids=[mid], true=claim_true)

    async def close_bridge(s):
        """Ferme le Pont Central (scénario pont_ferme ou commande de Godot) et publie bridge.closed."""
        if not s.bridge_open: return
        s.bridge_open = False; await s.emit("bridge.closed", None, at=s.clock.now())

    def mairie_knows(s, t):
        """Vrai si le poste municipal connaît déjà l'état du pont à l'heure t (dès 09:15, ou dès sa fermeture)."""
        return t >= t_of("09:15") or (s.bridge_close_at and t >= s.bridge_close_at)

    async def verify_done(s, a, t):
        """Fin de l'appel d'un habitant au poste municipal : réponse selon le réseau et ce que sait la mairie, déposée dans sa boîte et sa mémoire. Un habitant à règles qui découvre une fausse information envoie une correction."""
        a.verify_until = None
        if not s.network_up:
            res, cl = "Pas de réseau : impossible de joindre le poste municipal.", {"level": "vigilance"}
        elif not s.mairie_knows(t) and s.bridge_open:
            res, cl = "Le poste municipal n'a pas encore d'information sur le pont.", {"level": "vigilance"}
        else:
            b = "ouvert" if s.bridge_open else "ferme"; res = f"Poste municipal, {hm(t)} : le Pont Central est {b.upper()}."; cl = {"bridge": b, "danger": t >= t_of("09:10"), "level": "alerte"}
        s.msg_id += 1; mid = f"m{s.msg_id}"
        a.inbox.append({"id": mid, "src": "mairie", "origin": "mairie", "hops": 0, "text": res, "claims": cl, "kind": "verification", "level": cl["level"],
                        "t_sent": t, "t_deliver": t, "verified": True, "parent": None})
        if s.pg: s.pg.message(s.run, mid, None, "mairie", None, 0, "verification", res, cl, t, [(a.id, "telephone", t, False)])
        a.dirty = True; a.remember(t, f"{hm(t)} — j'ai appelé le poste municipal : {res}", "pont", "verification", msg=mid)
        await s.emit("agent.verify_result", a.id, result=res, bridge=cl.get("bridge"))
        if a.kind == "rule" and cl.get("bridge"):                           # un vérificateur à règles corrige l'erreur qu'il a reçue
            wrong = [m for m in a.inbox if m["claims"].get("bridge") not in (None, cl["bridge"]) and m["src"] != "mairie"]
            if wrong:
                await s.send(a, f"Correction : j'ai appelé la mairie à {hm(t)}, le Pont Central est {cl['bridge'].upper()}. Le message « {wrong[-1]['text'][:60]} » est faux.",
                             {"bridge": cl["bridge"], "danger": True, "level": "alerte"}, "correction", origin="mairie", parent=wrong[-1]["id"])

    def look_around(s, a, t):
        """Hauteur d'eau la plus forte que l'habitant voit autour de chez lui (sa maison et les rues à moins de 12 m), à l'heure t."""
        pts = s.near.get((a.x, a.z))                                     # chez soi, on ne bouge pas : les points visibles sont toujours les mêmes
        if pts is None:
            pts = s.near[(a.x, a.z)] = [(a.x, a.z)] + [s.streets.nodes[n] for n in s.streets.nodes
                                                         if math.dist(s.streets.nodes[n], (a.x, a.z)) < 12 and not n.startswith(("H_", "E_"))]
        return max(s.flood.depth(x, z, t) for x, z in pts)

    async def distress(s, a, t):
        """En danger : dehors dans OUT_DANGER m d'eau, ou à l'intérieur avec IN_DANGER m au rez-de-chaussée sans pouvoir
        monter à l'étage (no_stairs, ou abrité dans un bâtiment de plain-pied). Toujours en danger après VICTIM_MIN minutes : victime (il ne bouge plus)."""
        if a.state in ("arrived", "victim"): return
        d = s.flood.depth(a.x, a.z, t); cm = int(d * 100)
        why = (f"dehors dans {cm} cm d'eau" if a.state in ("walking", "blocked") and d >= OUT_DANGER else
               f"{cm} cm d'eau au rez-de-chaussée, ne peut pas monter à l'étage" if a.p["no_stairs"] and d >= IN_DANGER else
               f"{cm} cm d'eau dans un bâtiment de plain-pied, pas d'étage où monter" if a.flat_shelter and d >= FLAT_DANGER else None)
        if why and a.distress_since is None:
            a.distress_since = t; a.remember(t, f"{hm(t)} — en danger : {why}", "danger", "eau")
            await s.emit("agent.distress", a.id, reason=why, depth=round(d, 2))
        elif not why and a.distress_since is not None:
            a.distress_since = None; await s.emit("agent.distress_end", a.id)
        elif why and t - a.distress_since >= VICTIM_MIN:
            mins = round(t - a.distress_since, 1); a.state, a.path, a.distress_since = "victim", [], None
            await s.emit("agent.victim", a.id, reason=why, minutes=mins)

    async def house_damage(s, h, H, t):
        """Dégâts d'une maison : niveau atteint par la plus haute eau vue devant sa porte (ne redescend pas)."""
        d = s.flood.depth(*H["pos"], t)
        if d <= H["max"]: return
        H["max"] = d; lvl = next((n for th, n in DAMAGE if d >= th), None)
        if lvl != H["level"]:
            H["level"] = lvl; await s.emit("house.damage", None, house=h, agents=H["ids"], depth=round(d, 2), level=lvl)

    async def arrive(s, a, t):
        """Un habitant atteint son refuge : il entre s'il reste de la place (agent.arrive), sinon il apprend que le refuge est plein (refuge.full) et repart vers un autre."""
        r = a.refuge
        if len(s.occupancy[r]) < REFUGES[r]["cap"]:
            s.occupancy[r].append(a.id); a.state, a.t_arrive = "arrived", t; a.x, a.z = s.streets.nodes[REFUGES[r]["node"]]
            ang = len(s.occupancy[r]) * 2.4; a.x += math.cos(ang) * (REFUGE_R - 2) * .7; a.z += math.sin(ang) * (REFUGE_R - 2) * .7
            a.remember(t, f"{hm(t)} — arrivé(e) au {REFUGES[r]['name']}", "arrivee", r)
            await s.emit("agent.arrive", a.id, refuge=r, t_depart=a.t_depart, load=len(s.occupancy[r]), cap=REFUGES[r]["cap"])
        else:
            a.known_full.add(r); a.remember(t, f"{hm(t)} — le {REFUGES[r]['name']} est plein", "refuge", r)
            await s.emit("refuge.full", a.id, refuge=r)
            await a.reroute(s, t, None, "refuge plein")

    async def advance(s, t_to):
        """Fait avancer le monde physique jusqu'à t_to (minutes), par pas de DT secondes. Identique dans les deux modes."""
        while s.t_phys < t_to - 1e-9:
            t = min(t_to, s.t_phys + DT / 60.0); s.t_evt = t
            await s.run_schedule(t)
            for a in s.agents.values(): await s.agent_physics(a, t)
            for h, H in s.houses.items(): await s.house_damage(h, H, t)
            s.t_phys = t
            await s.publish_world(t)
        s.t_evt = None
        s.see_contacts_leave()

    async def run_schedule(s, t):
        """Événements programmés du scénario (bulletins, rumeur, fermeture du pont, panne du réseau) arrivés à l'heure t."""
        while s.schedule and s.schedule[0][0] <= t:
            at, kind, arg = s.schedule.pop(0)
            if kind == "bulletin": await s.bulletin(arg["level"], at)
            elif kind == "rumor": await s.rumor(at)
            elif kind == "close_bridge": await s.close_bridge()
            elif kind == "network_down": await s.network_down()

    async def agent_physics(s, a, t):
        """Un pas physique d'un habitant : messages remis, fin de vérification, départ, eau vue, marche, détresse."""
        s.deliver(a, t)
        if a.verify_until is not None and t >= a.verify_until: await s.verify_done(a, t)
        if a.state == "preparing" and t >= a.t_ready and not await s.family_wait(a, t):
            await a.depart(s, t, a.via_pref)
            if a.state == "walking": await s.family_join(a, t)
        if a.state not in ("arrived", "sheltered", "victim"):               # à l'étage chez soi : plus exposé à l'eau de la rue
            await s.observe_water(a, t)
            if s.flood.depth(a.x, a.z, t) >= .05: a.wet += t - s.t_phys     # pas réel (peut être < DT en temps réel)
        await a.step(s, t, (t - s.t_phys) * 60.0)
        await s.distress(a, t)

    async def observe_water(s, a, t):
        """L'habitant voit l'eau (autour de chez lui, ou sous ses pieds en marche) : à 3, 10 et 30 cm, il le note et peut prévenir."""
        seen = s.look_around(a, t) if a.state in ("home", "preparing") else s.flood.depth(a.x, a.z, t)
        for th in (.03, .1, .3):
            if a.water_seen < th <= seen:
                a.local_obs = True; a.confirm.add("observation"); a.dirty = True
                a.remember(t, f"{hm(t)} — je vois de l'eau dans la rue ({int(seen * 100)} cm)", "eau", "observation")
                await s.emit("agent.observe", a.id, what="eau", depth=round(seen, 2), where=[a.x, a.z])
                if th >= .1: a.water_seen = seen; await s.observation_message(a, "eau")
        a.water_seen = max(a.water_seen, seen)

    async def publish_world(s, t):
        """Vérité du monde (si elle change), positions (world.tick) et carte de l'eau (flood.update) pour Godot et l'analyse."""
        tr = s.truth(t)
        if tr != s.truth_last: s.truth_last = tr; await s.emit("world.truth", None, **tr)
        if t >= s.next_tick:
            s.next_tick = t + max(1.0, s.clock.scale) / 60.0              # une position par seconde réelle (10 s simulées si TIME_SCALE=10)
            await s.emit("world.tick", None, level=s.flood.level(t), bridge=s.bridge_open,
                         agents=[{"id": a.id, "x": round(a.x, 2), "z": round(a.z, 2), "state": a.state, "wet": round(a.wet, 2),
                                  "depth": round(s.flood.depth(a.x, a.z, t), 2), "thinking": a.thinking, "distress": a.distress_since is not None} for a in s.agents.values()])
        if t >= s.next_flood:
            s.next_flood = t + 1.0; await s.emit("flood.update", None, level=s.flood.level(t), cells=s.flood.cells(t), rate=s.flood.rate(t), crue=s.flood.kind)

    def see_contacts_leave(s):
        """Preuve sociale : chacun remarque le départ de ses contacts."""
        for a in s.agents.values():
            for c in a.p["contacts"]:
                o = s.agents.get(c)
                if o and o.t_depart is not None and c not in a.departed_contacts:
                    a.departed_contacts.add(c); a.dirty = True; a.remember(o.t_depart, f"{hm(o.t_depart)} — {o.name} est parti(e) vers un refuge", "voisin", c)

    # ---------- RAG ----------
    async def retrieve(s, a, focus):
        """RAG (nœud se_souvenir du graphe) : 2 documents du quartier, 3 souvenirs de l'habitant, et ce que dit le groupe du quartier
        (tableau commun) s'il y est inscrit et que le réseau passe. Dans PostgreSQL ; en RAM si la base ne répond pas (sans groupe)."""
        q = f"{focus} {a.p['situation']}"; sujets = {"pont", "eau", "message", "souvenir", "verification"}
        if s.pg and s.pg.ok:
            try:
                await s.pg.flush()                                       # tout ce qui a été vécu jusqu'ici est dans la base
                docs = [(DOC[i], sc) for i, sc in await s.pg.documents(q, s.kb, 2)]
                mems = await s.pg.rappel(s.run, a.id, q, sujets, a.p["contacts"], s.clock.now(), 3)
                coll = await s.pg.collectif(s.run) if "groupe" in a.p.get("canaux", []) and s.network_up else []
                return {"query": q, "source": "postgres",
                        "meta": [{"id": d["id"], "site": d["site"], "topic": d["topic"], "reliable": d["reliable"], "score": round(sc, 4)} for d, sc in docs],
                        "strings": [f"[{d['id']}, {d['source']} {d['year']}] {d['text']}" for d, _ in docs] + [f"(souvenir) {m}" for m in mems]
                                   + [f"(groupe du quartier) {x}" for x in coll]}
            except Exception as ex:
                s.pg.panne(ex); await s.incident(a, "memoire_pg", repr(ex)[:100])
        docs = await s.kb.search(q, 2); mems = s.kb.recall(q, a.mem, sujets, 3, set(a.p["contacts"]))
        meta = [{"id": d["doc"]["id"], "site": d["doc"]["site"], "topic": d["doc"]["topic"], "reliable": d["doc"]["reliable"], "score": round(d["score"], 4)} for d in docs]
        return {"query": q, "source": "ram", "meta": meta,
                "strings": [f"[{d['doc']['id']}, {d['doc']['source']} {d['doc']['year']}] {d['doc']['text']}" for d in docs] + [f"(souvenir) {m}" for m in mems]}

    # ---------- commandes de Godot ----------
    async def command(s, c):
        """Exécute une commande venue de Godot par Kafka : alerte, rumeur, fermeture du pont, pause, reprise, coupure du réseau, vitesse, ou fin du run pour relancer avec d'autres réglages."""
        t = c.get("type"); now = s.clock.now(); s.last_cmd = c
        cam = {k: c[k] for k in ("agent", "fpv") if t == "camera" and k in c}   # régie : la caméra de Godot suit cet habitant
        await s.bus.send(ev_base("command.ack", None, {"cmd": t, "mode": s.mode, "paused": s.clock.paused, **cam}))
        if t == "inject_alert": await s.bulletin("evacuation", now)
        elif t == "inject_rumor": await s.rumor(now, c.get("targets"))
        elif t == "close_bridge": await s.close_bridge()
        elif t == "pause": s.clock.pause(); await s.emit("run.paused", None)
        elif t == "resume": s.clock.resume(); await s.emit("run.resumed", None)
        elif t == "network_down": await s.network_down()
        elif t == "regard" and s.narr and c.get("agent") in s.agents:       # Godot voit par les yeux d'un habitant : le narrateur le dit
            await s.emit("narration", None, **s.narr.regard(s.agents[c["agent"]], REFUGES))
        elif t == "fiche" and s.narr and c.get("agent") in s.agents:        # Godot garde la fiche d'un habitant ouverte : le narrateur la commente
            await s.emit("narration", None, **s.narr.fiche(s.agents[c["agent"]]))
        elif t == "set_speed" and s.clock.scale > 0:
            try: v = max(.5, min(SPEED_MAX, float(c.get("scale", 1))))
            except (TypeError, ValueError): v = s.clock.scale
            s.clock.set_scale(v); apply_settings({"vitesse": v}); await s.emit("run.speed", None, scale=v)   # gardée pour les runs suivants
        elif t in ("restart", "set_mode", "set_scenario", "set_profiles"): s.auto = True; s.stop.set()

    async def safe_think(s, a):
        """Fait réfléchir un habitant ; si son code plante, le run continue et un incident agent_exception est publié."""
        try: await a.think(s, s.retrieve)
        except Exception as ex:
            import traceback; traceback.print_exc()
            await s.incident(a, "agent_exception", repr(ex)[:100])

    def wants(s, a, now):
        """Vrai si l'habitant doit réfléchir maintenant : pas encore à l'abri, pas déjà en train de penser, et nouveau message reçu ou heure de sa prochaine réflexion atteinte (un agent LLM attend au moins LLM_MIN_GAP minutes)."""
        if a.state in ("arrived", "sheltered", "victim") or a.thinking: return False
        if a.kind != "rule" and now < a.last_think + LLM_MIN_GAP: return False   # un agent LLM regroupe les messages reçus dans la minute (file d'attente du LLM)
        return a.dirty or now >= a.next_think

    async def go(s, cmdq):
        """Un run complet : run.start, boucle sync ou async jusqu'à T_END (ou un arrêt), puis run.end. Renvoie le bilan."""
        await s.emit_start()
        bg = [asyncio.create_task(s.metrics()), asyncio.create_task(s.commands(cmdq))]
        if s.narr: bg.append(asyncio.create_task(s.narr.boucle(s)))
        if s.mode == "sync": await s.run_sync()
        else: await s.run_async()
        summary = s.summary()
        if s.narr:                                                       # dernière narration : le bilan du scénario
            bg[-1].cancel(); await asyncio.gather(bg[-1], return_exceptions=True)
            try: await s.emit("narration", None, **await asyncio.wait_for(s.narr.raconter(s.clock.now(), final=True, sans_llm=s.clock.scale > 10), 40))
            except asyncio.TimeoutError: pass
            await s.emit("narration", None, **s.narr.conclusion())           # ce que le scénario montre
            summary.update(s.narr.snap())
        await s.emit("run.end", None, **summary)
        if s.pg: await s.pg.flush()                                     # le run complet est dans la base
        for b in bg: b.cancel()
        await s.llm.close(); s.file.close()
        if s.narr and s.narr.llm: await s.narr.llm.close()
        return summary

    async def emit_start(s):
        """run.start décrit tout le monde (carte, rues, refuges, habitants) : Godot et l'analyse s'en servent pour tout construire."""
        tr = s.truth(T_START); s.truth_last = tr
        await s.emit("run.start", None, n_agents=len(s.agents), max_agents=MAX_AGENTS, lots=(s.custom.get("settings") or {}).get("lots") or [], overrides=s.custom.get("profiles") or {}, mode=s.mode, scenario=s.scenario, seed=s.seed, time_scale=s.clock.scale, t_start=T_START, t_end=T_END,
                     update_at=UPDATE_AT, rumor_at=RUMOR_AT, bridge_close_at=s.bridge_close_at, models={"big": s.llm.model_of("big"), "small": s.llm.model_of("small")},
                     llm_agents=s.llm_ids, apis=[b.info() for b in s.llm.backends], crue=s.flood.info(), crues={k: v["nom"] for k, v in CRUES.items()},
                     panne_reseau=PANNE_RESEAU, canaux=list(CANAUX), families=s.families, custom=bool(s.custom), **({"scene": sorted(s.scene)} if s.scene else {}), **({"llm_correction": True} if LLM_CORRECTION and s.llm_ids else {}), **({"supervision": s.llm.supervision_info()} if s.llm.sup and s.llm_ids else {}),
                     map={"x0": X0, "x1": X1, "z0": Z0, "z1": Z1, "cell": CELL, "nx": NX, "nz": NZ, "river_z": RIVER_Z, "river_w": RIVER_W, "bed_y": BED_Y, "world_scale": WORLD_SCALE, "pass_x": PASS_X},
                     heightmap=heightmap(), streets=s.streets.export(),
                     refuges=[{"id": r, "name": R["name"], "cap": R["cap"], "x": s.streets.nodes[R["node"]][0], "z": s.streets.nodes[R["node"]][1], "radius": REFUGE_R} for r, R in REFUGES.items()],
                     agents=[{"id": a.id, "name": a.name, "kind": a.kind, "model": a.model, "situation": a.p["situation"], "x": a.x, "z": a.z,
                              "trust_off": a.p["trust_off"], "trust_nb": a.p["trust_nb"], "mob": a.p["mob"], "contacts": a.p["contacts"],
                              "threshold": a.p["threshold"], "prep": a.p["prep"], "no_stairs": a.p["no_stairs"], "needs_conf": a.p["needs_conf"], "relay": a.p["relay"],
                              "local_obs": a.p["local_obs"], "knows_detour": a.p["knows_detour"], "verifier": a.p["verifier"], "engine": a.kind, **({"api": a.api} if a.api else {}),
                              "famille": a.p["famille"], "family": sorted(a.family), "dependants": a.p.get("dependants", []), "canaux": a.p.get("canaux", [])}
                             for a in s.agents.values()])
        await s.emit("world.truth", None, **tr)
        for a in s.agents.values(): await a.publish_belief(s)

    async def commands(s, cmdq):
        """Commandes reçues de Godot (ou de l'interface de gestion) pendant le run."""
        while not s.stop.is_set():
            try: c = cmdq.get_nowait()
            except asyncio.QueueEmpty: await asyncio.sleep(.1); continue
            await s.command(c)

    async def run_sync(s):
        """Mode sync : pas de 30 s simulées ; à chaque pas, tous ceux qui veulent réfléchir le font, puis le monde avance."""
        step = 0
        while not s.stop.is_set() and s.clock.fixed < T_END:
            if s.clock.paused: await asyncio.sleep(.1); continue
            t0 = time.monotonic(); now = s.clock.fixed
            todo = [a for a in s.agents.values() if s.wants(a, now)]
            if todo and not await s.think_round(todo): break
            s.clock.fixed = now + 0.5; await s.advance(s.clock.fixed)
            await s.emit("tick", None, step=step, thinkers=len(todo), wall_ms=int((time.monotonic() - t0) * 1000)); step += 1
            if SCALE > 0: await asyncio.sleep(max(0, 30 / s.clock.scale - (time.monotonic() - t0)))
            else: await asyncio.sleep(0)

    async def think_round(s, todo):
        """Barrière du mode sync : le plus lent fixe la durée du pas. Les règles d'abord, une par une et dans l'ordre
        (runs reproductibles : le graphe rend la main entre ses étapes), puis les LLM en parallèle.
        Renvoie False si le run a été arrêté pendant le tour."""
        async def tour():
            """Mode sync : un tour de décision. Les habitants à règles pensent un par un, puis tous les agents LLM en parallèle ; on attend le plus lent avant d'avancer l'horloge."""
            for a in todo:
                if a.kind == "rule": await s.safe_think(a)
            await asyncio.gather(*(s.safe_think(a) for a in todo if a.kind != "rule"))
        tick = asyncio.ensure_future(tour())
        stopw = asyncio.ensure_future(s.stop.wait())
        await asyncio.wait({tick, stopw}, return_when=asyncio.FIRST_COMPLETED); stopw.cancel()
        if tick.done(): return True
        tick.cancel(); await asyncio.gather(tick, return_exceptions=True)
        return False

    async def run_async(s):
        """Mode async : chaque habitant réfléchit à son rythme (latence réelle du LLM comprise), la physique suit l'horloge."""
        async def physics():
            """Mode async : fait avancer le monde physique (eau, marche, messages) en continu jusqu'à 10:00."""
            while not s.stop.is_set():
                now = s.clock.now()
                if now >= T_END: await s.advance(T_END); s.stop.set(); break
                await s.advance(now); await asyncio.sleep(.1)
        async def life(a):
            """Mode async : la vie d'un habitant, qui réfléchit à son propre rythme dès qu'il en a besoin, indépendamment des autres."""
            await asyncio.sleep(a.rng.uniform(0, .5))
            while not s.stop.is_set():
                if s.wants(a, s.clock.now()) and not s.clock.paused: await s.safe_think(a)
                await asyncio.sleep(.1)
        tasks = [asyncio.create_task(physics())] + [asyncio.create_task(life(a)) for a in s.agents.values()]
        await s.stop.wait()
        for x in tasks: x.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def summary(s):
        """Bilan du run (événement run.end) : coûts LLM, RAG, mémoire, indicateurs finaux et devenir de chaque habitant."""
        return {**s.stats.snap(), **s.kb.snap(), **s.pgsnap(), "indicators": s.ind.snap({}), "scenario": s.scenario, "mode": s.mode, "seed": s.seed,
                "n_agents": len(s.agents), "llm_agents": s.llm_ids, "update_at": hm(UPDATE_AT), "rumor_at": RUMOR_AT, "crue": s.flood.kind, "panne_reseau": PANNE_RESEAU,
                "agents": [{"id": a.id, "state": a.state, "refuge": a.refuge, "t_depart": a.t_depart, "t_arrive": a.t_arrive, "wet": round(a.wet, 2), "via": a.via}
                           for a in s.agents.values()]}

    async def metrics(s):
        """Toutes les 3 s en mode async, publie les compteurs techniques (appels LLM, latences, RAG, mémoire) pour le panneau de Godot."""
        while not s.stop.is_set():
            await asyncio.sleep(3)
            await s.emit("metrics", None, **s.stats.snap(), **s.kb.snap(), **s.pgsnap(), llm_inflight=s.llm.inflight)

    def pgsnap(s):
        """Compteurs de la mémoire PostgreSQL, ou « ram » si la base n'est pas utilisée."""
        return s.pg.snap() if s.pg else {"memoire": "ram"}

TACHES = set()                                                           # tâches de fond qui vivent tout le processus

async def replay(bus):   # E3 : rejeu à l'identique, sans aucun appel LLM
    """Rejoue un run enregistré (REPLAY_FILE) sur Kafka, au rythme de l'horloge simulée, sans aucun appel au LLM."""
    with open(REPLAY, encoding="utf-8") as f: evs = [json.loads(l) for l in f]
    prev = evs[0]["t_sim"]
    for ev in evs:
        gap = max(0, ev["t_sim"] - prev) if ev["t_sim"] >= 0 else 0
        await asyncio.sleep(gap * 60 / max(SCALE, 1)); prev = max(prev, ev["t_sim"])
        ev["t_proc"] = int(time.time() * 1000); ev["replay"] = True; await bus.send(ev)
    print("rejeu terminé :", REPLAY, flush=True)

async def main():
    """Point d'entrée : connexion à Kafka, RAG, mémoire PostgreSQL, préchauffage des modèles, lecture des commandes ; puis lot de runs (BATCH) ou runs successifs relancés depuis Godot."""
    global MODE, SCENARIO
    bus = Bus(); await bus.start()
    if REPLAY: await replay(bus); return
    import httpx
    apply_settings(custom().get("settings", {}))
    backends = backends_from_env(env, OLLAMA)
    local = any(b.name == "local" and b.provider == "ollama" for b in backends)   # embeddings du RAG : seulement si Ollama tourne en local
    print("API LLM :", ", ".join(f"{b.name} ({b.provider}, {b.models['big']} / {b.models['small']}, {b.parallel} en parallèle)" for b in backends) or "aucune", flush=True)
    kb = RAG(DOCS, mode=RAG_MODE if local else "lexical", ollama=OLLAMA, model=EMBED_MODEL, http=httpx.AsyncClient()); await kb.build()
    print("RAG :", kb.warn or f"{'hybride' if kb.emb else 'lexical'}, {len(DOCS)} documents", flush=True)
    pg = None
    if MEMOIRE == "postgres":
        pg = MemoirePG(PG_DSN)
        if await pg.connect(DOCS, kb): print(f"Mémoire : PostgreSQL ({'plein texte + pgvector' if pg.vector else 'plein texte'}), graphe LangGraph", flush=True)
        else: print("Mémoire :", pg.warn, "-> mémoire en RAM", flush=True)
    else: print("Mémoire : en RAM (MEMOIRE=ram), graphe LangGraph", flush=True)
    if LLM_IDS: await LLM(backends, TIMEOUT, TEMP, Stats(), None).warmup()
    cmdq = asyncio.Queue()
    if KAFKA:
        from aiokafka import AIOKafkaConsumer
        cons = AIOKafkaConsumer("alerte.commands", bootstrap_servers=KAFKA, group_id="sim", auto_offset_reset="latest", metadata_max_age_ms=5000); await cons.start()
        async def feed():
            """Lit les commandes de Godot sur Kafka (topic alerte.commands) et les met dans la file de la simulation."""
            async for m in cons:
                try: await cmdq.put(json.loads(m.value))
                except Exception: pass
        TACHES.add(asyncio.create_task(feed()))                        # garder une référence : asyncio ne garde qu'une référence faible
    if BATCH:                                                            # E2 : lot de runs enchaînés, graines successives
        out = []
        for i in range(BATCH):
            w = World(bus, kb, SEED + i, MODE, SCENARIO, pg); r = await w.go(cmdq); ind = r["indicators"]
            print(f"run {w.run} graine {SEED + i} : {ind['safe']}/{len(w.agents)} à l'abri, départ moyen +{ind['depart_delay_avg']} min, contexte commun moyen {ind['common_context_avg']} (final {ind['common_context']}), appels LLM {r['calls_total']}", flush=True)
            out.append({"run_id": w.run, **{k: r[k] for k in ("seed", "mode", "scenario", "calls_total", "tokens_in", "tokens_out", "incidents")}, **{k: v for k, v in ind.items() if not isinstance(v, dict)}})
        with open(f"{RUNS}/batch_{SCENARIO}_{MODE}_{'llm' if LLM_IDS else 'regles'}_{int(time.time())}.json", "w", encoding="utf-8") as f: json.dump(out, f, ensure_ascii=False, indent=1)
        return
    while True:
        while not cmdq.empty(): cmdq.get_nowait()
        w = World(bus, kb, SEED, MODE, SCENARIO, pg); await w.go(cmdq)
        c = w.last_cmd if w.auto else {}
        while not w.auto:                                                # fin du run : attend « relancer » depuis Godot
            c = await cmdq.get()
            await bus.send(ev_base("command.ack", None, {"cmd": c.get("type"), "mode": MODE}))
            if c.get("type") in ("restart", "set_mode", "set_scenario", "set_profiles"): break
        if c.get("type") == "set_mode" and c.get("mode") in ("sync", "async"): MODE = c["mode"]
        if c.get("type") == "set_scenario" and c.get("scenario") in PEAK: SCENARIO = c["scenario"]
        if c.get("type") == "set_profiles": save_custom(c)

def save_custom(c):
    """Commande de l'interface de gestion : enregistre les réglages (villageois.json) et les applique au run suivant.
    reset=true efface tout et revient aux profils de la fiche."""
    if c.get("reset"):
        try: os.remove(VILLAGEOIS)
        except OSError: pass
        apply_settings(DEFAULTS); return
    data = {"settings": c.get("settings") or {}, "profiles": c.get("profiles") or {}}
    try:
        with open(VILLAGEOIS, "w", encoding="utf-8") as f: json.dump(data, f, ensure_ascii=False, indent=1)
    except OSError as ex: print("villageois.json non enregistré :", ex, flush=True)
    apply_settings(data["settings"])

if __name__ == "__main__":
    if os.name == "nt": asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())   # psycopg asynchrone, hors Docker sous Windows
    asyncio.run(main())
