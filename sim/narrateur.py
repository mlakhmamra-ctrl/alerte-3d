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
GARDER = ("rumeur", "victime", "danger", "fausse", "vraie", "plein", "contexte commun")   # mot du fait que la phrase du LLM doit garder (une rumeur n'est pas un fait)
MOTS_MAX = 32                                   # au-delà, la phrase du LLM est jugée trop longue pour un sous-titre


def hm(t):
    """Minutes depuis minuit → « 9 h 20 »."""
    t = int(round(t)); return f"{t // 60} h {t % 60:02d}"


def modele_dit(m):
    """« qwen2.5:7b » → « Qwen 2.5 de 7 milliards de paramètres » (lu à voix haute)."""
    x = re.match(r"([a-zA-Z]+)([\d.]*):(\d+(?:\.\d+)?)b$", m or "")
    return f"{x[1].capitalize()} {x[2]} de {x[3]} milliards de paramètres".replace("  ", " ") if x else str(m)


def pct(x):
    """0,456 → « 46 % »."""
    return f"{round(100 * (x or 0))} %"


def nombres(txt):
    """Ensemble des nombres écrits en chiffres dans un texte (« 09 » et « 9 » comptent pour le même)."""
    return {int(x) for x in NOMBRE.findall(txt)}


def coupe(txt, n):
    """Coupe un texte cité à n caractères, sur un mot."""
    txt = " ".join(str(txt).split())
    return txt if len(txt) <= n else txt[:n].rsplit(" ", 1)[0] + "…"


class Narrateur:
    """Suit les événements du run et produit, de temps en temps, une phrase fidèle sur ce qui vient de se passer."""
    def __init__(s, llm=None, tier="big", tous=10.0, ecart=2.0, ecart_reel=20.0):
        """llm : client LLM propre au narrateur (None : modèle de phrase seulement) ; tous : minutes simulées entre deux
        narrations quand rien de marquant n'arrive ; ecart : minutes simulées au moins entre deux narrations ; ecart_reel : secondes réelles."""
        s.llm, s.tier, s.tous, s.ecart, s.ecart_reel = llm, tier, tous, ecart, ecart_reel; s.derniere_reel = None
        s.noms, s.refuges, s.caps = {}, {}, {}
        s.partis, s.arrives, s.danger, s.victimes = set(), set(), set(), set()
        s.charge = {}; s.pleins = set(); s.relais = 0; s.corrige = False; s.premier_danger = False
        s.faits, s.citation = [], None                     # faits : (importance, phrase, heure simulée, heure réelle) ; importance 5 et plus = moment fort
        s.derniere, s.prochaine, s.occupe = None, None, False
        s.appels = s.repli = 0; s.incidents = {}
        s.intro = None; s.debut = 540.0; s.kinds = {}; s.decisions = {}; s.n = 0        # intro : présentation du run, dite à la première reprise
        s.maintenant = 0.0; s.perime = 10.0                             # perime : âge (min simulées) au-delà duquel un fait n'est plus dit
        s.indic = None; s.paliers = set(); s.tour = 0                   # indic : fonction qui renvoie les indicateurs d'émergence du moment

    def nom(s, i):
        """Nom lisible d'un habitant."""
        return s.noms.get(i, i or "?")

    def fait(s, txt, importance=3):
        """Ajoute un fait à raconter, avec son importance (les moins importants tombent s'il y en a trop) et l'heure simulée où il arrive."""
        s.faits.append((importance, txt, s.maintenant, time.monotonic())); s.faits.sort(key=lambda f: -f[0]); del s.faits[6:]

    def feed(s, ev):
        """Met à jour l'état connu du narrateur à partir d'un événement publié par la simulation."""
        t, d, a = ev["type"], ev.get("data", {}), ev.get("agent")
        if isinstance(ev.get("t_sim"), (int, float)) and ev["t_sim"] >= 0: s.maintenant = ev["t_sim"]
        if t == "run.start":
            s.noms = {x["id"]: x["name"] for x in d.get("agents", [])}
            s.refuges = {r["id"]: r["name"] for r in d.get("refuges", [])}; s.caps = {r["id"]: r["cap"] for r in d.get("refuges", [])}
            s.prochaine = s.debut = d.get("t_start", 540)
            ag = d.get("agents", []); s.kinds = {x["id"]: x.get("kind", "rule") for x in ag}; s.n = d.get("n_agents", len(ag))
            llm = [x for x in ag if x.get("kind", "rule") != "rule"]
            mods = sorted({modele_dit(x.get("model")) for x in llm if x.get("model")})
            api = [f"l'API {x.get('name')}" for x in d.get("apis", []) if x.get("name") != "local"]      # appels envoyés aussi à une API distante
            mode = ("mode asynchrone : chacun décide à son rythme" if d.get("mode") == "async"
                    else "mode synchrone : tous décident au même pas de temps")
            s.intro = (f"Run réel, pas un rejeu. {s.n} habitants, dont {len(llm)} qui raisonnent avec un LLM, "
                       + (" et ".join(mods) + (f", avec en renfort {' et '.join(api)}" if api else "") + ", " if mods else "") + f"et {s.n - len(llm)} qui suivent des règles ; {mode}. "
                       "Sans chef, ils doivent décider s'ils partent, et vers quel refuge.")
        elif t == "official.bulletin":
            rate = len(d.get("missed", []))
            s.fait(f"La mairie diffuse un bulletin {'d’évacuation' if d.get('level') == 'evacuation' else 'de vigilance'} ; "
                   + (f"{rate} habitants ne le reçoivent pas." if rate else "tous les habitants le reçoivent."), 8)
        elif t == "rumor":
            s.fait(f"Une rumeur anonyme prétend : « {d.get('text', '')[:90]} ». Cette rumeur est {'vraie' if d.get('true') else 'fausse'}.", 8)
        elif t == "bridge.closed": s.fait(f"À {hm(s.maintenant)}, le Pont Central ferme, sans que les habitants le sachent.", 9)   # l'heure : la phrase reste juste dite plus tard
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
        if t == "agent.think": s.decisions[a] = (str(d.get("action", "")), str(d.get("why", "")), d.get("decider"))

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

    def fiche(s, a):
        """Godot garde ouverte la fiche d'un habitant (commande « fiche ») : sa mémoire et sa justification, citées mot pour mot."""
        quoi = "un habitant qui raisonne avec un LLM" if a.kind != "rule" else "un habitant qui suit des règles"
        souv = [x for _, x, _ in a.mem]
        act, why, dec = s.decisions.get(a.id, ("", a.why, None))
        par = {"rule": "par ses règles", "big": "par le grand modèle", "small": "par le petit modèle"}.get(dec, "")
        txt = (f"Ouvrons la fiche de {a.name}, {quoi}. Sa mémoire garde {len(souv)} souvenir{'s' if len(souv) > 1 else ''}"
               + (f" ; le dernier : « {coupe(souv[-1], 110)} »" if souv else "") + ". "
               + (f"Sa dernière décision, {act.replace('_', ' ')}, prise {par}, avec cette justification : « {coupe(why, 120)} »." if act
                  else f"Pas encore de décision : « {coupe(why, 120)} »."))
        return {"text": txt, "source": "modele", "faits": [f"fiche de {a.id}", f"{len(souv)} souvenirs", f"décision {act or 'aucune'} ({dec})"], "fiche": a.id}

    def paliers_indic(s):
        """Indicateurs d'émergence : un fait quand le contexte commun ou la convergence sur un refuge passe un palier (une fois chacun)."""
        if s.indic is None: return
        i = s.indic()
        for cle, seuil in (("common_context", .5), ("common_context", .75), ("convergence_refuge", .4)):
            if (cle, seuil) in s.paliers or (i.get(cle) or 0) < seuil: continue
            s.paliers.add((cle, seuil))
            if cle == "common_context":
                s.fait(f"Indicateur d'émergence : le contexte commun atteint {pct(i[cle])} : {pct(i[cle])} des habitants ont maintenant "
                       "la même lecture juste du pont, du refuge et du danger, en croisant la mairie, les voisins et ce qu'ils voient.", 6)
            else:
                s.fait(f"Les choix convergent : {pct(i[cle])} des habitants visent le même refuge, {s.refuges.get(i.get('refuge_mode'), i.get('refuge_mode'))}.", 6)

    def point_indic(s):
        """Phrase sur les indicateurs du moment (narration régulière, quand rien de marquant n'arrive)."""
        i = s.indic() if s.indic else {}
        if not i: return None
        return (f"Où en est le quartier : le contexte commun est à {pct(i.get('common_context'))}, "
                f"{pct(i.get('convergence_refuge'))} des habitants visent le même refuge, et {i.get('safe', 0)} sont à l'abri.")

    def conclusion(s):
        """Dernière phrase du run : ce que le scénario montre, tirée des indicateurs finaux (aucun LLM : pas de chiffre inventé)."""
        i = s.indic() if s.indic else {}
        n = max(1, s.n)
        llm = [x for x, k in s.kinds.items() if k != "rule"]; reg = [x for x, k in s.kinds.items() if k == "rule"]
        part = lambda ids: pct(sum(1 for x in ids if x in s.arrives) / len(ids)) if ids else None
        v = len(s.victimes)
        txt = (f"Ce que montre ce run : sans chef, {len(s.arrives)} habitants sur {n} ont rejoint un refuge, "
               + ("sans aucune victime" if v == 0 else f"avec {v} victime{'s' if v > 1 else ''}")
               + f", et le contexte commun moyen a été de {pct(i.get('common_context_avg'))}. ")
        if llm and reg: txt += f"{part(llm)} des habitants LLM et {part(reg)} des habitants à règles sont au refuge. "
        vrai = (i.get("truth") or {}).get("bridge")                       # état réel du pont, comparé à ce que les habitants croient
        if vrai: txt += (f"Le Pont Central est {'fermé' if vrai == 'ferme' else vrai}, mais seuls {pct(i.get('exact_bridge'))} des habitants le savent : une information périmée continue de circuler."
                         if (i.get("exact_bridge") or 0) < .5 else f"{pct(i.get('exact_bridge'))} des habitants connaissent l'état réel du Pont Central.")
        return {"text": txt.strip(), "source": "modele", "faits": ["conclusion", f"indicateurs {dict((k, i.get(k)) for k in ('safe', 'common_context_avg', 'victims'))}"], "conclusion": True}

    def bilan(s):
        """Les chiffres du moment, en une phrase courte."""
        return (f"{len(s.partis)} habitants sont partis, {len(s.arrives)} sont au refuge"
                + (f", {len(s.danger)} en danger" if s.danger else "") + (f", {len(s.victimes)} victime{'s' if len(s.victimes) > 1 else ''}" if s.victimes else "") + ".")

    def frais(s, f, now):
        """Un fait reste bon à dire pendant perime minutes simulées, ou 40 secondes réelles (en ×40, l'écart entre deux phrases dépasse 10 min simulées)."""
        return now - f[2] <= s.perime or time.monotonic() - f[3] <= 40

    def pret(s, now, reel=None):
        """Vrai s'il est temps de parler : un moment fort attend et l'écart minimal est passé, ou rien depuis NARRATEUR_TOUS minutes.
        reel : heure réelle (secondes), pour garder au moins ecart_reel secondes entre deux phrases."""
        if s.occupe or s.prochaine is None: return False
        if reel is not None and s.derniere_reel is not None and reel < s.derniere_reel + s.ecart_reel: return False
        if s.derniere is not None and now < s.derniere + s.ecart: return False
        s.faits = [f for f in s.faits if s.frais(f, now)]               # en accéléré, « le pont vient de fermer » dit 30 min plus tard serait faux
        return (bool(s.faits) and s.faits[0][0] >= 5) or now >= s.prochaine

    def preparer(s, now, final=False):
        """Prend les faits à raconter, du plus au moins important (et vide la liste) ; renvoie (faits, phrase de repli sans LLM)."""
        faits = [f[1] for f in s.faits if s.frais(f, now)]
        if final: faits.insert(0, "Fin du scénario. " + s.bilan())
        elif not faits and (not s.citation or s.tour % 2) and s.point_indic():   # rien de marquant : un tour sur deux, les indicateurs
            faits.append(s.point_indic())
        elif not faits and s.citation:                                   # sinon on écoute un habitant LLM
            a, act, why = s.citation
            faits.append(f"{s.nom(a)}, un habitant qui raisonne avec un LLM, décide de {act.replace('_', ' ')} : « {why} ».")
        faits.append(s.bilan() if not final else f"Il est {hm(now)}.")
        s.tour += 1
        s.faits, s.citation = [], None
        s.derniere = now; s.prochaine = now + s.tous
        return faits, faits[0]

    async def _incident(s, _a, kind, _detail):
        """Incident du LLM du narrateur : compté à part (les incidents des habitants ne changent pas)."""
        s.incidents[kind] = s.incidents.get(kind, 0) + 1

    async def raconter(s, now, final=False, sans_llm=False):
        """Construit une narration : phrase du LLM si elle est fidèle aux faits et courte, sinon phrase du modèle. Renvoie le data de l'événement."""
        s.occupe = True
        try:
            faits, repli = s.preparer(now, final)
            data = {"text": repli, "source": "modele", "faits": faits, "t_faits": round(now, 2)}
            if s.llm is None or sans_llm: return data                    # sans_llm : en accéléré, pas d'attente derrière les appels des habitants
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
            if w.clock.paused: continue
            if s.intro and now >= s.debut + .5:                         # 30 s simulées après le début : on présente le run (paramètres, run réel)
                await w.emit("narration", None, text=s.intro, source="modele", faits=["présentation du run"], intro=True)
                s.intro = None; s.derniere_reel = time.monotonic(); continue
            s.paliers_indic()
            if not s.pret(now, time.monotonic()): continue
            await w.emit("narration", None, **await s.raconter(now, sans_llm=w.clock.scale > 10)); s.derniere_reel = time.monotonic()

    def snap(s):
        """Compteurs du narrateur pour run.end : appels LLM, replis sur le modèle de phrase, incidents."""
        return {"narrateur_appels": s.appels, "narrateur_replis": s.repli, "narrateur_incidents": dict(s.incidents)}
