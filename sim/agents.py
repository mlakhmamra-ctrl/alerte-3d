"""Habitants de Rive-Claire. Un même cycle pour tous (fiche ALERTE) :
observer -> interpréter -> agir -> communiquer -> mettre à jour la mémoire.
- Agents à règles : seuils explicites (profiles.py), aucune génération de texte libre.
- Agents LLM : le LLM interprète, justifie et rédige le message ; le code garde la main sur ce qui est possible
  (contacts, temps, déplacements). Si le LLM échoue, l'agent applique ses règles pour ce tour (A4)."""
import asyncio
import math
import time
import os
import zlib
from graphe import GRAPHE
from world import REFUGES, BRIDGE, STAIRS, ekey, hm, via_of, speed_factor
STATE_FR = {"home": "chez soi", "preparing": "se prépare", "walking": "en route", "blocked": "bloqué(e)", "arrived": "au refuge", "sheltered": "à l'abri à l'étage", "victim": "victime"}

WALK = 1.2                                   # m/s, vitesse de référence de la fiche
SAFE_DEPTH = 0.2                             # m : au-delà, un habitant au sec refuse d'entrer dans la rue (corpus crue-03)
DANGER_DEPTH = 0.3                           # m : surpris par l'eau qui monte, il quitte la rue pour le bâtiment le plus proche
# Réflexes face à l'eau. prudent : tout le monde applique SAFE_DEPTH / DANGER_DEPTH, quoi qu'il croie (runs enregistrés avant le
# 17/12/2026). realiste : ce que l'habitant croit compte ; celui qui ne croit pas au danger, ou qui est téméraire, s'arrête plus tard,
# et le bâtiment le plus proche peut être de plain-pied (on ne peut pas y monter à l'étage).
# strict (règle par défaut depuis le 20/12/2026) : marcher dans l'eau est dangereux. Personne n'entre dans une rue à 5 cm d'eau,
# et qui est dehors quand l'eau arrive à 5 cm rentre dans le bâtiment le plus proche (consigne securite-01 du corpus, rappelée
# dans le prompt des habitants LLM). Sur la graine 1 sans LLM : 1 habitant pris dans 30 cm d'eau au lieu de 23 (realiste).
REGLES_EAU = os.getenv("REGLES_EAU", "strict").split("#")[0].strip()
DENIAL_DEPTH = 0.4                           # m : sans croire au danger (ou téméraire), il ne fait demi-tour qu'à partir d'ici
DENIAL_SHELTER = 0.45                        # m : ... et ne quitte la rue pour un bâtiment qu'à partir d'ici
STRICT_DEPTH = 0.05                          # m : REGLES_EAU=strict, personne n'entre dans une rue où l'eau atteint 5 cm...
STRICT_SHELTER = 0.05                        # m : ... et qui est dehors quand l'eau arrive à 5 cm rentre aussitôt dans le bâtiment le plus proche
TEMERAIRE_PCT = 10                           # % d'habitants téméraires : traversent l'eau même en croyant au danger
PLAIN_PIED_PCT = 30                          # % de chances que le bâtiment le plus proche soit de plain-pied
SEV = {"vigilance": 30, "alerte": 65, "evacuation": 95}
FAST_RISE = 1.5                              # cm/min : au-delà, un habitant qui voit l'eau la voit monter « à vue d'œil »
CANAL_FR = {"face_a_face": "de vive voix", "telephone": "par téléphone", "groupe": "sur le groupe du quartier", "radio": "à la radio",
            "sirene": "par la sirène", "officiel": "par l'alerte officielle sur mobile"}
ACTIONS = ["rester", "preparer_depart", "partir", "changer_itineraire", "relayer", "verifier", "corriger"]
# Correction des réponses LLM (LLM_CORRECTION=1) : une consigne de plus dans le prompt système (pont « inconnu » sans information),
# et une seule relance quand la réponse est invalide, crée une croyance sans source ou ignore l'eau vue. La relance dit ce qui ne va pas,
# sans jamais donner la vérité du monde ; l'habitant peut garder sa réponse s'il a une raison. 0 = comportement d'avant (comparaison).
CORRECTION = os.getenv("LLM_CORRECTION", "0").split("#")[0].strip() == "1"

def danger_ignore(danger, water_seen):
    """Garde-fou : le LLM répond « pas de danger imminent » alors que l'habitant voit DANGER_DEPTH m d'eau ou plus.
    On le signale (incident danger_ignored). En REGLES_EAU=realiste, cette croyance a une conséquence : l'habitant qui ne croit pas
    au danger entre plus loin dans l'eau avant de faire demi-tour (Agent.water_limits)."""
    return not danger and water_seen >= DANGER_DEPTH

def trait(key, pct):
    """Tirage fixe (même résultat à chaque run, pour une même clé) sans toucher au générateur aléatoire du run."""
    return zlib.crc32(key.encode()) % 100 < pct

def who(src, agents):
    """Nom lisible de l'auteur d'un message, pour les justifications et les prompts : la mairie, un message anonyme, ou « Prénom (id) »."""
    if src == "mairie": return "la mairie (bulletin officiel)"
    if src == "anonyme": return "un message anonyme sans source"
    a = agents.get(src); return f"{a.name} ({src})" if a else src

class Agent:
    """Un habitant : son profil (fiche), ce qu'il croit (risque, pont, refuge, danger), sa mémoire, sa boîte de messages, son état (chez lui, se prépare, marche, à l'abri, victime) et sa façon de décider, par règles ou avec un LLM."""
    def __init__(s, p, home_node, rng):
        """Crée l'habitant à partir de son profil : position et maison, souvenirs de départ, croyances initiales (pont inconnu, aucun refuge, pas de danger), trait téméraire tiré de façon déterministe, et état « chez soi »."""
        s.p = p; s.id, s.name = p["id"], p["name"]; s.kind = p["engine"]; s.model = None; s.api = None; s.rng = rng
        s.x, s.z = float(p["pos"][0]), float(p["pos"][1]); s.home = home_node; s.node = home_node
        s.mem = [(540.0, m, {"souvenir"}) for m in p.get("memory", [])]
        s.inbox = []; s.pending = []; s.n_pending = 0; s.seen_msgs = set(); s.sent_keys = set(); s.sink = None
        # état mental (fiche) : risque 0-100, confiance 1-5, refuge préféré, certitude
        s.risk = 0; s.bridge = "inconnu"; s.bridge_cert = 0.0; s.danger = False; s.refuge = "aucun"
        s.confirm = set(); s.local_obs = False; s.known_blocked = set(); s.water_seen = 0.0
        s.state = "home"; s.t_ready = None; s.t_depart = None; s.t_arrive = None; s.path = []; s.seg = 0; s.via = "aucun"
        s.wet = 0.0; s.why = "chez soi, ne sait pas encore qu'une crue arrive"; s.last_retrieved = []
        s.dirty = True; s.next_think = 540.0; s.last_think = -1e9; s.thinking = False; s.verify_until = None
        s.departed_contacts = set(); s.going_home = False; s.distress_since = None
        s.inbox_read = []; s.checked = set(); s.known_full = set(); s.bridge_seen = False; s.via_pref = None
        s.family = set(); s.family_called = False; s.pace = None      # family : autres membres du foyer (World) ; pace : allure du groupe familial
        s.temeraire = REGLES_EAU == "realiste" and trait(s.id + ":temeraire", TEMERAIRE_PCT)
        s.flat_shelter = False                                       # à l'abri dans un bâtiment de plain-pied : pas d'étage où monter

    def water_limits(s):
        """(demi-tour, abri) : hauteurs d'eau (m) où l'habitant refuse la rue devant lui, puis quitte la rue où il est."""
        if REGLES_EAU == "realiste" and (s.temeraire or not s.danger): return DENIAL_DEPTH, DENIAL_SHELTER
        if REGLES_EAU == "strict": return STRICT_DEPTH, STRICT_SHELTER
        return SAFE_DEPTH, DANGER_DEPTH

    def shelter_nearby(s):
        """Il entre dans le bâtiment le plus proche ; en realiste, celui-ci est parfois de plain-pied."""
        s.state = "sheltered"; s.going_home = False
        s.flat_shelter = REGLES_EAU == "realiste" and trait(f"{s.id}:{s.node}", PLAIN_PIED_PCT)
        return " (plain-pied, pas d'étage)" if s.flat_shelter else ""

    # ---------- perception ----------
    def remember(s, t, text, *tags, msg=None):
        """Ajoute un souvenir horodaté et étiqueté (60 au plus gardés en mémoire de travail) ; la copie complète part dans PostgreSQL si la mémoire en base est active."""
        s.mem.append((t, text, set(tags))); del s.mem[:-60]
        if s.sink: s.sink(s, t, text, tags, msg)                  # copie dans PostgreSQL (World), qui garde tout

    def trust_of(s, src, canal=None):
        """Confiance (1 à 5) accordée à une source : celle du profil pour la mairie, 1 pour un anonyme, 5 pour la famille, celle des voisins sinon (un point de moins sur le groupe du quartier)."""
        if src == "mairie": return s.p["trust_off"]
        if src == "anonyme": return 1
        if src in s.family: return 5                                  # on croit sa famille
        return max(1, s.p["trust_nb"] - (1 if canal == "groupe" else 0))   # le groupe du quartier : on y lit de tout, on s'y fie moins

    def trust_msg(s, m):
        """Confiance accordée à un message reçu, selon son auteur et le canal par lequel il est arrivé."""
        return s.trust_of(m["src"], m.get("canal"))

    # ---------- interprétation à règles (aussi le repli des agents LLM) ----------
    def rule_risk_parts(s, now, w):
        """Les quatre sources du risque perçu (0-100 chacune) : alerte officielle, messages des autres, eau vue, voisins partis."""
        off = max([SEV.get(m["level"], 0) * s.p["trust_off"] / 5 for m in s.inbox_read if m["src"] == "mairie"] or [0])
        msg = max([SEV.get(m["level"], 0) * s.trust_msg(m) / 5 for m in s.inbox_read if m["src"] != "mairie"] or [0])
        obs = 90 if s.water_seen >= .3 else 60 if s.water_seen >= .1 else 35 if s.water_seen >= .03 else 0
        if obs and w.flood.rate(now) >= FAST_RISE: obs = min(100, obs + 20)          # l'eau monte à vue d'œil : c'est plus inquiétant
        soc = min(40, 15 * len(s.departed_contacts)) * s.p["trust_nb"] / 5
        return {"officiel": off, "messages": msg, "eau_vue": obs, "voisins_partis": soc}

    def rule_risk(s, now, w):
        """La source la plus forte compte entière, les autres pour 30 % : plusieurs signaux faibles s'additionnent sans tout dominer."""
        parts = sorted(s.rule_risk_parts(now, w).values(), reverse=True)
        return int(min(100, parts[0] + .3 * sum(parts[1:])))

    def rule_bridge_belief(s):
        """Dernière information crue sur le pont : la plus récente parmi celles dont la source est assez fiable."""
        best = None
        for m in s.inbox_read:
            b = m["claims"].get("bridge")
            if b not in ("ouvert", "ferme"): continue
            tr = s.trust_msg(m)
            if m["src"] == "mairie" or m.get("verified") or tr >= 3:
                if best is None or m["t_deliver"] >= best[1]: best = (b, m["t_deliver"], tr)
        return (best[0], min(1.0, best[2] / 5)) if best else (s.bridge, s.bridge_cert)

    def ready_to_leave(s, risk=None):
        """Les conditions de départ des règles : risque au moins égal au seuil du profil, assez de confirmations, et, pour qui l'exige, une observation locale ou une information vérifiée."""
        if (s.risk if risk is None else risk) < s.p["threshold"]: return False
        if len(s.confirm) < s.p["needs_conf"]: return False
        if s.p["local_obs"] and not (s.local_obs or any(m.get("verified") or m["src"] == "mairie" and SEV.get(m["level"], 0) >= 90 for m in s.inbox_read)): return False
        return True

    def choose_refuge_and_route(s, w, refuge=None, via=None, bridge=None):
        """Choisit refuge et chemin d'après ce que l'agent CROIT (pont, rues inondées qu'il connaît), pas d'après la vérité.
        bridge : croyance sur le pont à utiliser à la place de la sienne (explication de scène, sans rien modifier)."""
        bridge = s.bridge if bridge is None else bridge
        blocked = set(s.known_blocked)
        if bridge == "ferme": blocked.add(ekey(*BRIDGE))
        if via == "passage_hauteurs": blocked.add(ekey(*BRIDGE))
        if via == "pont_central": blocked.add(ekey(*STAIRS))
        avoid = s.p["no_stairs"]
        prefs = [refuge] if refuge in REFUGES else []
        if s.water_seen >= .2: prefs += sorted(REFUGES, key=lambda r: w.streets.path(s.node, REFUGES[r]["node"], blocked, avoid)[1])
        prefs += [s.p.get("zone", "gymnase"), "gymnase", "ecole"]      # refuge désigné par la mairie (le gymnase pour les habitants de la fiche)
        prefs += sorted(REFUGES, key=lambda r: w.streets.path(s.node, REFUGES[r]["node"], blocked, avoid)[1])   # puis les autres, du plus proche au plus loin
        if s.p["knows_detour"] and bridge != "ouvert" and via is None: blocked.add(ekey(*BRIDGE))
        for r in dict.fromkeys(prefs):
            if r in s.known_full: continue
            p, d = w.streets.path(s.node, REFUGES[r]["node"], blocked, avoid)
            if p is None and s.p["knows_detour"]: p, d = w.streets.path(s.node, REFUGES[r]["node"], set(s.known_blocked) | ({ekey(*BRIDGE)} if bridge == "ferme" else set()), avoid)
            if p: return r, p
        return None, None

    async def rule_decide(s, w, now):
        """Décision par règles : calcule le risque et la croyance sur le pont, décide s'il y a danger, puis choisit vérifier, préparer le départ, partir ou rester, avec une justification lisible (« risque 62 ≥ seuil 55… »)."""
        s.risk = s.rule_risk(now, w)
        b, c = s.rule_bridge_belief()
        if b != s.bridge: s.bridge, s.bridge_cert = b, c
        if s.risk >= 60 or any(m["claims"].get("danger") for m in s.inbox_read if s.trust_msg(m) >= 3): s.danger = True
        # vérifier une information non officielle sur le pont (agents vérificateurs)
        unver = [m for m in s.inbox_read if m["claims"].get("bridge") and m["src"] != "mairie" and not m.get("verified") and m["id"] not in s.checked]
        if s.p["verifier"] and unver and s.state in ("home", "preparing") and s.verify_until is None:
            s.checked.update(m["id"] for m in unver)
            return dict(action="verifier", justification=f"règle : vérifie auprès du poste municipal le message de {who(unver[-1]['src'], w.agents)} sur le pont", message="")
        if s.state == "home" and s.ready_to_leave():
            r, p = s.choose_refuge_and_route(w)
            if r: s.refuge = r
            return dict(action="preparer_depart" if s.p["prep"] > 0 else "partir",
                        justification=f"règle : risque perçu {s.risk} ≥ seuil {s.p['threshold']}, {len(s.confirm)} confirmation(s) ; refuge visé : {REFUGES[r]['name'] if r else 'aucun'}", message="")
        if s.state == "home":
            r, _ = s.choose_refuge_and_route(w); s.refuge = r or "aucun"
            miss = "seuil non atteint" if s.risk < s.p["threshold"] else "attend une confirmation" if len(s.confirm) < s.p["needs_conf"] else "attend une observation locale"
            return dict(action="rester", justification=f"règle : risque {s.risk}/seuil {s.p['threshold']} — {miss}", message="")
        return dict(action="rester", justification=s.why, message="")

    # ---------- enregistrement de scène (SCENE=A04,A06) : pourquoi cette décision et pas une autre ----------
    def rule_explain(s, w, now):
        """Refait le raisonnement des règles à cet instant SANS RIEN MODIFIER : sources du risque, conditions de départ
        une à une, action que les règles choisiraient, et pour chaque autre action la raison pour laquelle elle est écartée.
        Pour un agent LLM, c'est le contrefactuel : « ce qu'aurait fait un habitant à règles avec le même profil »."""
        parts = s.rule_risk_parts(now, w); risk = s.rule_risk(now, w)
        bridge, _ = s.rule_bridge_belief()
        p = s.p; nconf = len(s.confirm)
        obs_ok = bool(s.local_obs or any(m.get("verified") or m["src"] == "mairie" and SEV.get(m["level"], 0) >= 90 for m in s.inbox_read))
        conds = [dict(test="risque perçu ≥ seuil", valeur=risk, seuil=p["threshold"], ok=risk >= p["threshold"]),
                 dict(test="confirmations de sources différentes", valeur=nconf, seuil=p["needs_conf"], ok=nconf >= p["needs_conf"], sources=sorted(s.confirm))]
        if p["local_obs"]: conds.append(dict(test="a vu l'eau lui-même, ou ordre d'évacuation officiel / info vérifiée", valeur=obs_ok, seuil=True, ok=obs_ok))
        pret = s.ready_to_leave(risk)
        unver = [m for m in s.inbox_read if m["claims"].get("bridge") and m["src"] != "mairie" and not m.get("verified") and m["id"] not in s.checked]
        peut_verifier = bool(p["verifier"] and unver and s.state in ("home", "preparing") and s.verify_until is None)
        r, path = s.choose_refuge_and_route(w, bridge=bridge)
        dep = "preparer_depart" if p["prep"] > 0 else "partir"
        if peut_verifier: choix = "verifier"
        elif s.state == "home" and pret: choix = dep
        else: choix = "rester"
        manque = [c["test"] for c in conds if not c["ok"]]
        etat = STATE_FR.get(s.state, s.state)
        ecartees = {}
        if choix != "verifier":
            ecartees["verifier"] = ("son profil ne vérifie pas les informations" if not p["verifier"] else "aucun message non officiel sur le pont à vérifier" if not unver
                                    else "déjà en train de vérifier" if s.verify_until is not None else f"impossible dans l'état « {etat} »")
        for a in ("preparer_depart", "partir"):
            if a == choix: continue
            if s.state == "preparing": ecartees[a] = f"déjà en préparation : il part tout seul dès qu'il est prêt, vers {hm(s.t_ready)} (avec son foyer)"
            elif s.state != "home": ecartees[a] = f"déjà « {etat} »"
            elif choix == "verifier": ecartees[a] = "il vérifie d'abord l'information sur le pont (la vérification passe avant le départ)"
            elif manque: ecartees[a] = "condition non remplie : " + " ; ".join(manque)
            else: ecartees[a] = f"son profil prépare d'abord ses affaires ({p['prep']} min)" if a == "partir" else "son profil part sans préparation"
        if choix != "rester": ecartees["rester"] = "toutes les conditions de départ sont remplies" if choix == dep else "il y a une information à vérifier d'abord"
        ecartees["relayer"] = f"pas un choix chez un agent à règles : il relaie chaque message fiable avec une probabilité de {p['relay']:g} (profil)"
        ecartees["changer_itineraire"] = "seulement en route ou bloqué" if s.state not in ("walking", "blocked") else "seulement quand il découvre un obstacle (pont fermé, rue inondée)"
        ecartees["corriger"] = "un agent à règles ne rédige pas de correction"
        dom = max(parts, key=parts.get)
        return dict(action=choix, risque=risk, sources_risque={k: round(v, 1) for k, v in parts.items()}, source_dominante=dom if parts[dom] > 0 else None,
                    conditions=conds, pret_a_partir=pret, croyance_pont=bridge, refuge=r, via_prevu=via_of(path) if path else None, ecartees=ecartees,
                    profil=dict(seuil=p["threshold"], confirmations=p["needs_conf"], obs_locale=p["local_obs"], verifie=p["verifier"], preparation=p["prep"],
                                confiance_mairie=p["trust_off"], confiance_voisins=p["trust_nb"], relais=p["relay"], connait_detour=p["knows_detour"]))

    def scene_snapshot(s, w, now):
        """Ce que l'habitant sait au moment de décider (rien de plus récent) : son état, l'eau, ses messages, sa famille."""
        rate = w.flood.rate(now) if s.water_seen > 0 else 0
        return dict(etat=s.state, eau_vue_cm=int(s.water_seen * 100), montee_cm_min=round(rate, 2), reseau=w.network_up,
                    croyance_avant=dict(pont=s.bridge, refuge=s.refuge, danger=s.danger, risque=s.risk),
                    messages=[dict(id=m["id"], heure=hm(m["t_deliver"]), de=who(m["src"], w.agents), origine=who(m["origin"], w.agents), canal=m.get("canal"),
                                   texte=m["text"], affirme={k: v for k, v in m["claims"].items() if v}, confiance=s.trust_msg(m), verifie=bool(m.get("verified")))
                              for m in s.inbox_read[-8:]],
                    n_messages=len(s.inbox_read), famille={c: STATE_FR.get(w.agents[c].state, w.agents[c].state) for c in sorted(s.family)},
                    contacts_partis=sorted(s.departed_contacts), rues_connues_coupees=len(s.known_blocked),
                    souvenirs=[f"{x}" for t, x, _ in s.mem[-4:]], regles=s.rule_explain(w, now))

    # ---------- LLM ----------
    def system_prompt(s, w):
        """Prompt système du LLM : qui est l'habitant (situation, confiances, vitesse, contraintes, personnes à charge, moyens de communication) et les règles du jeu à respecter."""
        p = s.p
        return (f"Tu es {s.name}, habitant(e) du quartier des Quais à Rive-Claire (monde fictif). {p['situation']} "
                f"Ta confiance dans les alertes officielles est de {p['trust_off']}/5, dans tes voisins de {p['trust_nb']}/5. "
                f"Tu te déplaces à {round(p['mob'] * WALK, 2)} m/s. {'Tu ne peux pas prendre d’escaliers. ' if p['no_stairs'] else ''}"
                f"{'Tu connais bien le détour par le Passage des Hauteurs. ' if p['knows_detour'] else ''}"
                f"{'Tu as à charge : ' + ', '.join(p['dependants']) + ' ; tu ne pars pas sans eux. ' if p.get('dependants') else ''}"
                f"Pour communiquer tu as : {', '.join(['la voix (à portée de voix)'] + [CANAL_FR[c] for c in p.get('canaux', [])])}. "
                f"Tu parles comme une vraie personne du quartier, en français, jamais comme un assistant. Tu ne sais que ce que tu as vu, lu ou entendu. "
                f"Marcher dans l'eau est dangereux : tu n'entres jamais dans une rue inondée ; si l'eau est devant chez toi, tu restes à l'abri en hauteur. "
                + ("Pour le pont central, réponds « inconnu » tant que tu ne l'as pas vu toi-même et qu'aucun message ne t'en a parlé. " if CORRECTION else "")
                + "Réponds uniquement en JSON.")

    @staticmethod
    def schema():
        """Schéma JSON imposé à la réponse du LLM : croyance (pont, refuge, danger imminent), risque 0-100, action parmi la liste, itinéraire, justification et message."""
        return {"type": "object", "properties": {
            "croyance": {"type": "object", "properties": {"pont_central": {"type": "string", "enum": ["ouvert", "ferme", "inconnu"]},
                                                          "refuge": {"type": "string", "enum": [*REFUGES, "aucun"]},
                                                          "danger_imminent": {"type": "boolean"}}, "required": ["pont_central", "refuge", "danger_imminent"]},
            "risque": {"type": "integer", "minimum": 0, "maximum": 100},
            "action": {"type": "string", "enum": ACTIONS},
            "itineraire": {"type": "string", "enum": ["pont_central", "passage_hauteurs", "aucun"]},
            "justification": {"type": "string"}, "message": {"type": "string"}},
            "required": ["croyance", "risque", "action", "itineraire", "justification", "message"]}

    async def llm_decide(s, w, now, r):
        """r : ce que le RAG a retrouvé (nœud se_souvenir du graphe). Renvoie la décision validée, ou None (secours : règles)."""
        msgs = "\n".join(f"- {hm(m['t_deliver'])}, de {who(m['src'], w.agents)} {CANAL_FR.get(m.get('canal'), '')}" + (f" (relayé, source d'origine : {who(m['origin'], w.agents)})" if m["origin"] != m["src"] else "")
                         + f" : « {m['text']} »" + (" [vérifié]" if m.get("verified") else "") for m in s.inbox_read[-6:]) or "- (aucun)"
        here = f"{int(s.water_seen * 100)} cm d'eau devant chez toi" if s.water_seen >= .05 else "de l'eau visible dans la rue" if s.water_seen > 0 else "pas d'eau visible près de toi"
        if s.water_seen > 0:
            rate = w.flood.rate(now); here += f", l'eau monte {'à vue d’œil' if rate >= FAST_RISE else 'lentement'} (environ {rate:g} cm par minute)"
        if not w.network_up: here += ". Ton téléphone n'a plus de réseau"
        state = {"home": "chez toi", "preparing": f"tu prépares ton départ (prêt à {hm(s.t_ready or now)})", "walking": f"en route vers {REFUGES.get(s.refuge, {}).get('name', '?')} par {s.via}",
                 "blocked": "bloqué(e) : le chemin prévu est coupé"}.get(s.state, s.state)
        contacts = ", ".join(f"{w.agents[c].name} ({c}, {'parti(e)' if c in s.departed_contacts else 'pas encore parti(e)'})" for c in s.p["contacts"] if c in w.agents)
        fam = ", ".join(f"{w.agents[c].name} ({c}, {STATE_FR.get(w.agents[c].state, w.agents[c].state)})" for c in sorted(s.family)) or "personne d'autre (tu vis seul(e))"
        user = (f"Il est {hm(now)}. Tu es {state}. Observation : {here}.\n"
                f"Ce que tu crois : pont central {s.bridge}, refuge visé {s.refuge}, danger imminent {'oui' if s.danger else 'non'}.\n"
                f"Messages reçus (les plus récents) :\n{msgs}\n"
                f"Ta famille sous ton toit : {fam}.\nTes contacts directs : {contacts}.\nCe que tu retrouves (documents du quartier, souvenirs, ce que dit le groupe du quartier) :\n" + "\n".join("- " + x for x in r["strings"]) + "\n"
                "Refuges : " + ", ".join(f"{R['name']} ({k}, rive {R['bank']}, {R['cap']} places{', ' + R['note'] if R['note'] else ''})" for k, R in REFUGES.items()) + ".\n"
                "Actions : rester, preparer_depart, partir, changer_itineraire, relayer (transmettre à tes contacts), verifier (appeler le poste municipal, 3 min), corriger (signaler une erreur à tes contacts).\n"
                "Réponds : croyance (pont_central, refuge, danger_imminent), risque (0-100), action, itineraire, justification (15 mots au plus, en citant ce qui t'a convaincu), "
                "message (ce que tu écris à tes contacts, une phrase courte avec la source et l'heure, ou \"\" si tu n'écris pas).")
        return await s.decider_llm(w, user)

    async def decider_llm(s, w, user):  # noqa: C901 (les trois chemins de la supervision restent lisibles ensemble)
        """Envoie le prompt au LLM de l'habitant, avec la supervision OpenJev si LLM_SUPERVISEUR est réglé :
        OpenJev répond d'abord ; sa réponse suffit si elle est valide et sûre (seuil) ; sinon le LLM a LLM_SUPERVISION_DELAI secondes,
        et s'il est en retard ou répond mal, la réponse d'OpenJev est appliquée. Renvoie la décision validée, ou None (secours : règles)."""
        s.last_prompt = (s.system_prompt(w), user) if s.id in w.scene else None    # gardés pour l'enregistrement de scène
        t0 = time.monotonic(); st = w.llm.stats
        def fin(d, mode=None, **sup):
            """Note la durée totale de la décision (supervision comprise) et le mode de supervision, puis renvoie la décision."""
            if d is not None:
                st.dec_lat.append(int((time.monotonic() - t0) * 1000))
                if mode: d["supervision"] = {"mode": mode, **sup}
            return d
        sv, sprobs, conf = None, [], None
        if w.llm.sup:                                               # supervision OpenJev : une première réponse en ~0,5 s, vérifiée comme celle d'un LLM
            court = s.system_prompt(w).split(" Ta confiance")[0] + "\n" + user.split("Ta famille")[0]   # Laya lit 1 024 tokens : l'essentiel seulement
            vo = await w.llm.superviser(s.kind, court, s.schema())
            if vo is not None:
                sv, sprobs = s.check_answer(vo); conf = vo.get("_confiance")
                if sv is not None and not sprobs and (conf or 0) >= w.llm.seuil:
                    st.sup["seul"] += 1; return fin(sv, "openjev_seul", confiance=round(conf, 3))
        if sv is None: o = await w.llm.ask(s, s.kind, s.system_prompt(w), user, s.schema())
        else:
            prev = getattr(s, "llm_en_cours", None)
            if prev is not None and not prev.done():                # son appel précédent n'est pas fini : pas de 2e appel, OpenJev décide
                for kind, detail, _ in sprobs: await w.incident(s, kind, detail)
                st.sup["secours"] += 1
                return fin(sv, "secours_openjev", confiance=round(conf or 0, 3), raison="LLM encore occupé")
            tache = s.llm_en_cours = asyncio.ensure_future(w.llm.ask(s, s.kind, s.system_prompt(w), user, s.schema()))
            tache.add_done_callback(lambda t: t.cancelled() or t.exception())   # résultat tardif ignoré, erreur éventuelle lue
            try: o = await asyncio.wait_for(asyncio.shield(tache), w.llm.delai)
            except asyncio.TimeoutError:                            # LLM en retard : l'habitant n'attend pas ; l'appel finit en arrière-plan
                o = None; st.sup["retards"] += 1                    # (jamais coupé : une génération interrompue fait grossir Ollama en mémoire)
                await w.incident(s, "llm_retard", f"pas de réponse du LLM en {w.llm.delai:g} s : décision d'OpenJev appliquée")
        if s.last_prompt: s.last_raw = {k: v for k, v in o.items() if not k.startswith("_")} if isinstance(o, dict) else None
        out, probs = s.check_answer(o) if o is not None else (None, [])
        if out is None and sv is not None:                          # LLM sans réponse utilisable : la réponse d'OpenJev, déjà là, est appliquée
            for kind, detail, _ in probs + sprobs: await w.incident(s, kind, detail)
            st.sup["secours"] += 1
            return fin(sv, "secours_openjev", confiance=round(conf or 0, 3), raison="retard" if o is None else "réponse invalide")
        if o is None: return None
        if sv is not None: st.sup["escalades"] += 1
        if probs and CORRECTION:                                    # une seule relance, qui dit ce qui ne va pas (jamais la vérité du monde)
            w.llm.stats.corrections += 1
            for kind, _, _ in probs: w.llm.stats.corr_kinds[kind] = w.llm.stats.corr_kinds.get(kind, 0) + 1
            redo = (user + "\n\nRelis ta réponse précédente : " + " ; ".join(p[2] for p in probs) + ". Corrige-la si tu t'es trompé(e) ; "
                    "si tu as une vraie raison de la garder, garde-la et dis cette raison dans la justification.")
            o2 = await w.llm.ask(s, s.kind, s.system_prompt(w), redo, s.schema())
            out2, probs2 = s.check_answer(o2) if o2 is not None else (None, probs)
            if out2 is not None:
                if out and out.get("latency_ms") and out2.get("latency_ms"): out2["latency_ms"] += out["latency_ms"]   # le temps des deux appels
                out, probs = out2, probs2
            if not probs: w.llm.stats.corrected += 1
        for kind, detail, _ in probs: await w.incident(s, kind, detail)       # ce qui reste faux après la relance éventuelle
        if sv is not None: return fin(out, "escalade", confiance=round(conf or 0, 3), openjev=sv["action"])
        return fin(out)

    def check_answer(s, o):
        """Vérifie une réponse du LLM. Renvoie (décision ou None si inutilisable, problèmes), chaque problème étant
        (type d'incident, détail pour le journal, ce qu'on dit à l'habitant s'il y a une relance)."""
        try:
            c = o["croyance"]; act = o["action"]
            assert act in ACTIONS and c["pont_central"] in ("ouvert", "ferme", "inconnu") and (c["refuge"] in REFUGES or c["refuge"] == "aucun")
            out = dict(action=act, justification=str(o.get("justification", ""))[:240], message=str(o.get("message", ""))[:300],
                       risk=int(o["risque"]), bridge=c["pont_central"], refuge=c["refuge"], danger=bool(c["danger_imminent"]),
                       via=o.get("itineraire") if o.get("itineraire") in ("pont_central", "passage_hauteurs") else None, latency_ms=o.get("_latency_ms"),
                       model=o.get("_model"), api=o.get("_api"))
        except Exception as ex:
            return None, [("invalid_output", f"{ex!r} {str(o)[:100]}", "elle ne respectait pas le format demandé (croyance, risque, action, itinéraire, "
                                                                          "avec seulement les valeurs permises)")]
        probs = []
        if out["bridge"] != "inconnu" and not any(m["claims"].get("bridge") for m in s.inbox_read) and not s.bridge_seen:   # C6/Q5 : croyance sans source
            probs.append(("unsupported_belief", f"croit le pont {out['bridge']} sans aucune information reçue",
                          f"tu dis que le pont central est {out['bridge']}, alors que tu ne l'as pas vu et qu'aucun message ne t'en a parlé"))
        if danger_ignore(out["danger"], s.water_seen):
            probs.append(("danger_ignored", f"voit {int(s.water_seen * 100)} cm d'eau et croit qu'il n'y a pas de danger imminent",
                          f"tu vois {int(s.water_seen * 100)} cm d'eau devant chez toi et tu réponds qu'il n'y a pas de danger imminent"))
        return out, probs

    # ---------- un tour de réflexion ----------
    async def think(s, w, retrieve):
        """Un tour de réflexion = un passage dans le graphe LangGraph de sim/graphe.py (observer, se souvenir, décider, agir)."""
        try: await GRAPHE.ainvoke({"agent": s, "monde": w, "chercher": retrieve, "chemin": []})
        finally: s.thinking = False

    async def conclude(s, w, d, decided_by, r, t_info, chemin, scene=None):
        """Nœud agir du graphe : trace la décision (agent.think, avec le chemin suivi), publie les croyances, applique l'action.
        scene : photo prise avant la décision (habitant suivi par SCENE) ; on y ajoute le prompt et la réponse brute du LLM."""
        now2 = w.clock.now()
        s.why = d["justification"] or s.why; s.last_retrieved = r["strings"] if r else []
        extra = {}
        if scene is not None:
            if s.kind != "rule" and getattr(s, "last_prompt", None):
                scene["llm"] = dict(systeme=s.last_prompt[0], prompt=s.last_prompt[1], reponse=getattr(s, "last_raw", None), valide=decided_by != "rule")
                s.last_prompt = None
            extra["scene"] = scene
        await w.emit("agent.think", s.id, action=d["action"], why=s.why, decider=decided_by, model=d.get("model") if decided_by != "rule" else None, api=d.get("api"),
                     t_info=round(t_info, 2), risk=s.risk, latency_ms=d.get("latency_ms"), retrieved=s.last_retrieved, retrieved_meta=r["meta"] if r else [], query=r["query"] if r else "",
                     memoire=r.get("source") if r else None, chemin=chemin, **({"supervision": d["supervision"]} if d.get("supervision") else {}), **extra)
        await s.publish_belief(w)
        await s.apply(w, d, now2)

    async def publish_belief(s, w):
        """Publie agent.belief quand une croyance change (le risque par tranches de 5), pour les indicateurs et l'affichage."""
        b = (s.bridge, s.refuge, s.danger, s.risk // 5)
        if b != getattr(s, "_last_belief", None):
            s._last_belief = b
            await w.emit("agent.belief", s.id, bridge=s.bridge, refuge=s.refuge, danger=s.danger, risk=s.risk, certainty=round(s.bridge_cert, 2))

    async def apply(s, w, d, now):
        """Applique l'action décidée si elle est possible dans l'état actuel (vérifier, préparer, partir, changer d'itinéraire ; sinon elle est sans effet), puis envoie ou relaie les messages : relais selon la confiance pour les règles, message rédigé par le LLM sinon."""
        a = d["action"]
        if a == "verifier" and s.verify_until is None and s.state in ("home", "preparing"):
            s.verify_until = now + 3; await w.emit("agent.verify", s.id, topic="pont", until=round(s.verify_until, 2))
        elif a in ("preparer_depart", "partir") and s.state == "home":
            await s.start_prep(w, now, full=a == "preparer_depart")
        elif a == "partir" and s.state == "preparing" and now >= s.t_ready:
            await s.depart(w, now, d.get("via"))
        elif a == "changer_itineraire" and s.state in ("walking", "blocked"):
            await s.reroute(w, now, d.get("via"), "décision")
        if d.get("via"): s.via_pref = d["via"]
        msg = d.get("message", "").strip()
        if s.kind == "rule" or not msg:
            fwd = [m for m in s.inbox_read if m["id"] not in s.seen_msgs]
            s.seen_msgs.update(m["id"] for m in fwd)
            if s.kind == "rule":
                for m in fwd:                                        # relais à règles : selon la confiance et le profil
                    if (m["src"] == "mairie" or s.trust_msg(m) >= 3) and s.rng.random() < s.p["relay"]:
                        keep = s.rng.random() > (.3 if s.p["relay"] > .7 else .1)        # la source se perd parfois en route
                        await w.send(s, m["text"], m["claims"], "relais", origin=m["origin"] if keep else s.id, hops=m["hops"] + 1, parent=m["id"])
        elif msg:
            kind = {"relayer": "relais", "corriger": "correction"}.get(a, "message")
            claims = {"bridge": s.bridge if s.bridge != "inconnu" else None, "danger": s.danger, "refuge": s.refuge if s.refuge != "aucun" else None,
                      "level": "evacuation" if s.risk >= 80 else "alerte" if s.risk >= 50 else "vigilance"}
            src_m = next((m for m in reversed(s.inbox_read) if m["claims"].get("bridge")), None)
            origin = s.id if (s.bridge_seen or kind == "correction" or not src_m) else src_m["origin"]
            await w.send(s, msg, claims, kind, origin=origin, hops=(src_m["hops"] + 1 if src_m and origin != s.id else 0), parent=src_m["id"] if src_m else None)
            s.seen_msgs.update(m["id"] for m in s.inbox_read)

    async def start_prep(s, w, now, full=True, why=None):
        """Commence la préparation du départ ; l'habitant sera prêt après son temps de préparation (réduit à 1 min s'il part tout de suite, sauf s'il a quelqu'un à charge)."""
        prep = s.p["prep"] if full or s.p["prep"] >= 6 else 1                # Lina et Maya ne peuvent pas partir sans préparer
        s.state, s.t_ready = "preparing", now + prep
        s.remember(now, f"{hm(now)} — je prépare mon départ (prêt vers {hm(s.t_ready)}){' : ' + why if why else ''}", "depart")
        await w.emit("agent.prepare", s.id, ready_at=round(s.t_ready, 2), refuge=s.refuge, why=why)

    # ---------- mouvements ----------
    async def shelter_or_block(s, w, now, reason):
        """Aucun chemin sûr vers un refuge : plutôt que d'attendre dans la rue pendant que l'eau monte, on rentre chez soi
        se mettre à l'étage (consigne de mise à l'abri) ; si le retour est coupé, on monte dans le bâtiment le plus proche.
        Bloqué seulement si l'on est déjà pris dans une eau trop haute pour marcher."""
        if s.node == s.home:
            s.state = "sheltered"; s.x, s.z = w.streets.nodes[s.home]
            s.remember(now, f"{hm(now)} — aucun chemin sûr ({reason}) : je reste chez moi, à l'étage", "abri")
            await w.emit("agent.shelter", s.id, reason=reason); return
        p, _ = w.streets.path(s.node, s.home, s.known_blocked)
        if p:
            s.path, s.seg, s.state, s.going_home, s.refuge, s.via = p, 0, "walking", True, "aucun", "retour"
            s.remember(now, f"{hm(now)} — aucun chemin sûr ({reason}) : je rentre me mettre à l'abri chez moi", "abri")
            await w.emit("agent.reroute", s.id, reason=f"{reason} : rentre chez soi", refuge=None, old_refuge=None, via="retour",
                         path=[w.streets.nodes[n] for n in p], nodes=p)
            return
        if speed_factor(w.flood.depth(s.x, s.z, now)) > 0 and not w.streets.on_crossing_node(s.node):
            flat = s.shelter_nearby()
            s.remember(now, f"{hm(now)} — aucun chemin sûr ({reason}), ni pour rentrer : j'entre dans le bâtiment le plus proche{flat}", "abri")
            await w.emit("agent.shelter", s.id, reason=f"{reason} : bâtiment le plus proche{flat}"); return
        s.state = "blocked"; await w.emit("agent.blocked", s.id, reason=reason, at=s.node)

    async def depart(s, w, now, via=None):
        """Quitte la maison : choisit le refuge et le chemin qu'il croit praticables, publie agent.depart avec le trajet ; sans chemin, il s'abrite ou se retrouve bloqué."""
        r, p = s.choose_refuge_and_route(w, s.refuge if s.refuge in REFUGES else None, via)
        if not p:
            await s.shelter_or_block(w, now, "aucun chemin que je crois praticable"); return
        s.refuge, s.path, s.seg, s.state = r, p, 0, "walking"; s.via = via_of(p)
        if s.t_depart is None: s.t_depart = now
        s.remember(now, f"{hm(now)} — je pars vers {REFUGES[r]['name']} par {s.via.replace('_', ' ')}", "depart", r)
        await w.emit("agent.depart", s.id, refuge=r, via=s.via, path=[w.streets.nodes[n] for n in p], nodes=p,
                     length=round(w.streets.length(p), 1), why=s.why)

    async def reroute(s, w, now, via, reason):
        """Change de chemin en route (rue inondée, pont fermé, refuge plein ou décision) : nouveau refuge et nouveau trajet depuis le carrefour où il est, sinon abri ou blocage."""
        s.node = s.path[s.seg] if s.path else s.node
        s.x, s.z = w.streets.nodes[s.node]
        old = s.refuge
        r, p = s.choose_refuge_and_route(w, None if reason == "refuge plein" else s.refuge, via)
        if not p:
            await s.shelter_or_block(w, now, reason); return
        s.refuge, s.path, s.seg, s.state, s.going_home = r, p, 0, "walking", False; s.via = via_of(p)
        s.remember(now, f"{hm(now)} — demi-tour ({reason}) : je vais vers {REFUGES[r]['name']} par {s.via.replace('_', ' ')}", "reroute", r)
        await w.emit("agent.reroute", s.id, reason=reason, refuge=r, old_refuge=old, via=s.via, path=[w.streets.nodes[n] for n in p], nodes=p)
        await s.publish_belief(w)

    async def step(s, w, now, dt_s):
        """Avance le marcheur de dt_s secondes. Voit la vérité seulement là où il est (pont fermé, eau trop haute)."""
        if s.state != "walking": return
        left = dt_s
        while left > 0 and s.state == "walking":
            if s.seg >= len(s.path) - 1:
                if s.going_home: s.going_home = False; await s.shelter_or_block(w, now, "rentré chez moi"); return
                await w.arrive(s, now); return
            a, b = s.path[s.seg], s.path[s.seg + 1]; bx, bz = w.streets.nodes[b]
            k = ekey(a, b)
            if k == ekey(*BRIDGE) and not w.bridge_open:                  # il voit la barrière : observation locale
                s.known_blocked.add(k); s.bridge, s.bridge_cert, s.bridge_seen = "ferme", 1.0, True; s.local_obs = True
                s.remember(now, f"{hm(now)} — j'ai vu moi-même que le Pont Central est fermé", "pont", "observation")
                await w.emit("agent.observe", s.id, what="pont_ferme", where=[s.x, s.z])
                await w.observation_message(s, "pont_ferme")
                await s.reroute(w, now, None, "pont fermé"); continue
            depth_next, depth_here = w.flood.depth(bx, bz, now), w.flood.depth(s.x, s.z, now)
            turn_at, shelter_at = s.water_limits()
            if depth_here >= shelter_at and not w.streets.on_crossing_node(a):      # l'eau monte sous ses pieds : il entre dans le bâtiment le plus proche
                flat = s.shelter_nearby()
                s.remember(now, f"{hm(now)} — l'eau monte autour de moi ({int(depth_here * 100)} cm) : j'entre dans le bâtiment le plus proche{flat}", "abri", "eau")
                await w.emit("agent.shelter", s.id, reason=f"{int(depth_here * 100)} cm d'eau : bâtiment le plus proche{flat}"); return
            # au sec, on n'entre pas dans une rue où l'on voit 20 cm d'eau ou plus (au bord de la rivière en crue, c'est la noyade),
            # 40 cm si l'on ne croit pas au danger ou qu'on est téméraire (realiste) ;
            # déjà dans l'eau, on continue vers la sortie, sauf si devant elle est trop haute pour marcher
            if (depth_here < turn_at <= depth_next) or (speed_factor(depth_next) == 0 and speed_factor(depth_here) > 0):
                s.known_blocked.add(k)
                s.remember(now, f"{hm(now)} — trop d'eau ({int(depth_next * 100)} cm) vers {w.streets.meta[k][1]}, je fais demi-tour", "eau")
                await w.emit("agent.observe", s.id, what="rue_inondee", where=[bx, bz], depth=round(depth_next, 2), street=w.streets.meta[k][1])
                await s.reroute(w, now, None, "rue inondée"); continue
            v = WALK * (s.pace or s.p["mob"]) * speed_factor(w.flood.depth(s.x, s.z, now))   # en famille : à l'allure du plus lent
            if v <= 0:
                s.state = "blocked"; await w.emit("agent.blocked", s.id, reason="eau trop haute ici", at=s.node); return
            d = math.hypot(bx - s.x, bz - s.z)
            if v * left >= d:
                s.x, s.z = bx, bz; left -= d / v; s.seg += 1; s.node = b
            else:
                s.x += (bx - s.x) / d * v * left; s.z += (bz - s.z) / d * v * left; left = 0
