"""Narrateur : raconte à voix haute, pour les spectateurs, ce qui se passe vraiment dans la simulation.

Il ne regarde que les événements que la simulation publie (mêmes données que Godot et les indicateurs). Il parle peu :
après un moment fort (bulletin, rumeur, pont fermé, réseau coupé, refuge plein, premier habitant en danger, victime…),
au plus une fois toutes les NARRATEUR_ECART minutes simulées (et 20 secondes réelles, pour qu'il ne parle pas sans arrêt
en accéléré), et sinon toutes les NARRATEUR_TOUS minutes. À chaque fois,
une seule phrase courte, sur le fait le plus important, dans un événement « narration » :
  - un LLM (Ollama, modèle grand par défaut) redit en une phrase vivante le fait le plus important, et lui seul
    (avec plusieurs faits à la fois, le modèle 7b mélangeait les chiffres) ; les autres faits restent dans l'événement ;
  - garde-fou : si la phrase contient un nombre absent de ce fait, perd un mot clé (« rumeur », « victime »…), est trop
    longue, ou si le LLM ne répond pas, on garde
    la phrase écrite par le modèle de phrase (source « modele ») : le narrateur ne peut pas inventer un chiffre ;
  - sans agent LLM dans le run, seul le modèle de phrase sert (aucun appel LLM).
La narration est un événement du run : elle est écrite dans le JSONL et donc rejouée telle quelle, sans LLM (E3).
La passerelle la change en voix (Piper, voix française locale) et Godot l'affiche en sous-titre en la faisant entendre.
Le narrateur a son propre client LLM et ses propres compteurs : il ne fausse pas les mesures des habitants (E4)."""
import asyncio, re, time

SYSTEME = ("Tu es la voix off d'une simulation de crue dans un quartier fictif, Rive-Claire. Tu commentes en direct pour des spectateurs. "
           "On te donne UN fait. Redis-le en UNE seule phrase de 25 mots au plus, en français, au présent, vivante mais sobre. "
           "N'ajoute rien qui ne soit pas dans le fait : aucun nom, aucun chiffre, aucun lieu, aucune intention, aucune cause. "
           "Recopie chaque nombre avec le mot qui le suit, sans les mélanger. Les noms comme « Voisin 24 » ou « Hugo » sont des "
           "habitants, jamais des lieux. Une victime reste une victime (jamais « blessé ») ; « en danger » reste « en danger ». "
           "Ne commence pas par l'heure. Ne donne aucun conseil. Réponds par un objet JSON {\"texte\": \"...\"}.")
SCHEMA = {"type": "object", "properties": {"texte": {"type": "string"}}, "required": ["texte"]}
NOMBRE = re.compile(r"\d+")
GARDER = ("rumeur", "victime", "danger", "fausse", "vraie", "plein")   # mot du fait que la phrase du LLM doit garder (une rumeur n'est pas un fait)
MOTS_MAX = 32                                   # au-delà, la phrase du LLM est jugée trop longue pour un sous-titre


def hm(t):
    """Minutes depuis minuit → « 9 h 20 »."""
    t = int(round(t)); return f"{t // 60} h {t % 60:02d}"


def nombres(txt):
    """Ensemble des nombres écrits en chiffres dans un texte (« 09 » et « 9 » comptent pour le même)."""
    return {int(x) for x in NOMBRE.findall(txt)}


class Narrateur:
    """Suit les événements du run et produit, de temps en temps, une phrase fidèle sur ce qui vient de se passer."""
    def __init__(s, llm=None, tier="big", tous=10.0, ecart=2.0, ecart_reel=20.0):
        """llm : client LLM propre au narrateur (None : modèle de phrase seulement) ; tous : minutes simulées entre deux
        narrations quand rien de marquant n'arrive ; ecart : minutes simulées au moins entre deux narrations ; ecart_reel : secondes réelles."""
        s.llm, s.tier, s.tous, s.ecart, s.ecart_reel = llm, tier, tous, ecart, ecart_reel; s.derniere_reel = None
        s.noms, s.refuges, s.caps = {}, {}, {}
        s.partis, s.arrives, s.danger, s.victimes = set(), set(), set(), set()
        s.charge = {}; s.pleins = set(); s.relais = 0; s.corrige = False; s.premier_danger = False
        s.faits, s.citation = [], None                     # faits : (importance, phrase) ; importance 5 et plus = moment fort
        s.derniere, s.prochaine, s.occupe = None, None, False
        s.appels = s.repli = 0; s.incidents = {}

    def nom(s, i):
        """Nom lisible d'un habitant."""
        return s.noms.get(i, i or "?")

    def fait(s, txt, importance=3):
        """Ajoute un fait à raconter, avec son importance (les moins importants tombent s'il y en a trop)."""
        s.faits.append((importance, txt)); s.faits.sort(key=lambda f: -f[0]); del s.faits[6:]

    def feed(s, ev):
        """Met à jour l'état connu du narrateur à partir d'un événement publié par la simulation."""
        t, d, a = ev["type"], ev.get("data", {}), ev.get("agent")
        if t == "run.start":
            s.noms = {x["id"]: x["name"] for x in d.get("agents", [])}
            s.refuges = {r["id"]: r["name"] for r in d.get("refuges", [])}; s.caps = {r["id"]: r["cap"] for r in d.get("refuges", [])}
            s.prochaine = d.get("t_start", 540)
            s.fait(f"La crue commence à Rive-Claire : {d.get('n_agents', 0)} habitants doivent décider, sans chef, s'ils partent et vers quel refuge.", 5)
        elif t == "official.bulletin":
            rate = len(d.get("missed", []))
            s.fait(f"La mairie diffuse un bulletin {'d’évacuation' if d.get('level') == 'evacuation' else 'de vigilance'} ; "
                   + (f"{rate} habitants ne le reçoivent pas." if rate else "tous les habitants le reçoivent."), 8)
        elif t == "rumor":
            s.fait(f"Une rumeur anonyme prétend : « {d.get('text', '')[:90]} ». Cette rumeur est {'vraie' if d.get('true') else 'fausse'}.", 8)
        elif t == "bridge.closed": s.fait("Le Pont Central vient de fermer, mais les habitants ne le savent pas encore.", 9)
        elif t == "network.down": s.fait("Le réseau mobile tombe : plus de téléphone ni de groupe du quartier.", 7)
        elif t == "refuge.full" and d.get("refuge") not in s.pleins:                 # une seule fois par refuge
            s.pleins.add(d.get("refuge"))
            s.fait(f"Le refuge « {s.refuges.get(d.get('refuge'), d.get('refuge'))} » est plein : les habitants qui arrivent doivent aller vers un autre refuge.", 6)
        elif t == "agent.depart": s.partis.add(a)
        elif t == "agent.arrive":
            s.arrives.add(a); s.danger.discard(a); r = d.get("refuge"); s.charge[r] = d.get("load", s.charge.get(r, 0) + 1)
        elif t == "agent.distress":
            if not s.premier_danger: s.premier_danger = True; s.fait(f"Premier habitant en danger : {s.nom(a)}, {d.get('reason', '')}.", 7)
            s.danger.add(a)
        elif t == "agent.distress_end": s.danger.discard(a)
        elif t == "agent.victim":
            s.danger.discard(a); s.victimes.add(a)
            s.fait(f"{s.nom(a)} devient victime de la crue ({len(s.victimes)} victime{'s' if len(s.victimes) > 1 else ''} en tout).", 9 if len(s.victimes) == 1 else 6)
        elif t == "agent.say":
            if d.get("origin") == "anonyme": s.relais += 1
            if d.get("kind") == "correction" and not s.corrige:                  # cité mot pour mot : on ne présume pas de ce qu'elle corrige
                s.corrige = True; s.fait(f"{s.nom(a)} envoie une correction à ses voisins : « {str(d.get('text', ''))[:100]} ».", 5)
        elif t == "agent.think" and d.get("decider") in ("big", "small") and d.get("action") in ("partir", "preparer_depart", "verifier", "corriger", "changer_itineraire"):
            s.citation = (a, d.get("action"), str(d.get("why", ""))[:120])   # la dernière décision d'un agent LLM, citée mot pour mot

    def regard(s, a, refuges):
        """Godot passe par les yeux d'un habitant (touche V, commande « regard ») : phrase qui l'annonce, tirée de son état réel."""
        quoi = "un habitant qui raisonne avec un LLM" if a.kind != "rule" else "un habitant qui suit des règles"
        dest = refuges.get(a.refuge, {}).get("name") if a.refuge not in (None, "aucun") else None
        etat = {"walking": f"en route vers {dest}" if dest else "en route", "preparing": "en train de préparer son départ", "home": "encore chez soi",
                "arrived": f"arrivé au refuge {dest}" if dest else "au refuge", "sheltered": "à l'abri à l'étage", "blocked": "bloqué par l'eau",
                "victim": "victime de la crue"}.get(a.state, a.state)
        pont = {"ouvert": "croit le Pont Central ouvert", "ferme": "croit le Pont Central fermé"}.get(a.bridge, "ne sait pas si le Pont Central est ouvert")
        de = "d'" if a.name[:1].upper() in "AEIOUYÉÈH" else "de "
        return {"text": f"Nous voyons maintenant par les yeux {de}{a.name}, {quoi}, {etat}, qui {pont}.", "source": "modele",
                "faits": [f"regard sur {a.id}", f"état {a.state}", f"refuge {a.refuge}", f"pont {a.bridge}"], "regard": a.id}

    def bilan(s):
        """Les chiffres du moment, en une phrase courte."""
        return (f"{len(s.partis)} habitants sont partis, {len(s.arrives)} sont au refuge"
                + (f", {len(s.danger)} en danger" if s.danger else "") + (f", {len(s.victimes)} victime{'s' if len(s.victimes) > 1 else ''}" if s.victimes else "") + ".")

    def pret(s, now, reel=None):
        """Vrai s'il est temps de parler : un moment fort attend et l'écart minimal est passé, ou rien depuis NARRATEUR_TOUS minutes.
        reel : heure réelle (secondes), pour garder au moins ecart_reel secondes entre deux phrases."""
        if s.occupe or s.prochaine is None: return False
        if reel is not None and s.derniere_reel is not None and reel < s.derniere_reel + s.ecart_reel: return False
        if s.derniere is not None and now < s.derniere + s.ecart: return False
        return (bool(s.faits) and s.faits[0][0] >= 5) or now >= s.prochaine

    def preparer(s, now, final=False):
        """Prend les faits à raconter, du plus au moins important (et vide la liste) ; renvoie (faits, phrase de repli sans LLM)."""
        faits = [f for _, f in s.faits]
        if final: faits.insert(0, "Fin du scénario. " + s.bilan())
        elif not faits and s.citation:                                   # rien de marquant : on écoute un habitant LLM
            a, act, why = s.citation
            faits.append(f"{s.nom(a)}, un habitant qui raisonne avec un LLM, décide de {act.replace('_', ' ')} : « {why} ».")
        faits.append(s.bilan() if not final else f"Il est {hm(now)}.")
        s.faits, s.citation = [], None
        s.derniere = now; s.prochaine = now + s.tous
        return faits, faits[0]

    async def _incident(s, _a, kind, _detail):
        """Incident du LLM du narrateur : compté à part (les incidents des habitants ne changent pas)."""
        s.incidents[kind] = s.incidents.get(kind, 0) + 1

    async def raconter(s, now, final=False):
        """Construit une narration : phrase du LLM si elle est fidèle aux faits et courte, sinon phrase du modèle. Renvoie le data de l'événement."""
        s.occupe = True
        try:
            faits, repli = s.preparer(now, final)
            data = {"text": repli, "source": "modele", "faits": faits, "t_faits": round(now, 2)}
            if s.llm is None: return data
            s.appels += 1
            o = await s.llm.ask(None, s.tier, SYSTEME, "Fait : " + repli, SCHEMA, check_fields=("texte",))   # un seul fait : pas de chiffres mélangés
            texte = str((o or {}).get("texte", "")).strip()
            garde = all((m in texte.lower()) == (m in repli.lower()) for m in GARDER)    # ni mot clé perdu, ni ajouté (« en danger » pour une victime)
            if texte and garde and len(texte.split()) <= MOTS_MAX and nombres(texte) <= nombres(repli):
                data.update(text=texte, source="llm", model=o.get("_model"), latency_ms=o.get("_latency_ms"))
            else:
                s.repli += 1; data["rejet"] = "pas de réponse" if not texte else "nombre absent du fait, mot clé perdu ou phrase trop longue"
            return data
        finally: s.occupe = False

    async def boucle(s, w):
        """Tâche de fond d'un run : raconte dès que c'est le moment, sans jamais bloquer la simulation."""
        while not w.stop.is_set():
            await asyncio.sleep(.5)
            now = w.clock.now()
            if w.clock.paused or not s.pret(now, time.monotonic()): continue
            await w.emit("narration", None, **await s.raconter(now)); s.derniere_reel = time.monotonic()

    def snap(s):
        """Compteurs du narrateur pour run.end : appels LLM, replis sur le modèle de phrase, incidents."""
        return {"narrateur_appels": s.appels, "narrateur_replis": s.repli, "narrateur_incidents": dict(s.incidents)}
