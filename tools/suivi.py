"""Suivi d'un seul habitant dans la scène 3D (rejouer_3d.py --suivre A04) : à chacune de ses décisions, un texte explique
ce qu'il savait, ce qu'il a choisi, et pourquoi pas les autres actions. Tout vient de l'enregistrement (champ « scene ») et,
si on les donne, des tests de verifier_causes.py (--tests). Rien n'est inventé : ce qui n'a pas été testé est marqué comme tel.

Ajoute aussi des positions intermédiaires (une par seconde simulée) : l'enregistrement n'en a qu'une toutes les 10 à 15 s,
trop peu pour une vue à la première personne. L'habitant suivi est replacé sur les rues de son trajet enregistré, les
autres en ligne droite entre deux positions. Seul l'affichage change, jamais les décisions ni les heures."""
import math
from expliquer_scene import ACTION_FR, ETAT_FR, SANS_EFFET, SOURCE_FR

ACTIONS = list(ACTION_FR)
TRAJET = ("agent.depart", "agent.reroute")
FIN_TRAJET = ("agent.arrive", "agent.shelter", "agent.blocked", "agent.victim")
MOMENTS = {"agent.depart": "IL PART", "agent.arrive": "IL ARRIVE AU REFUGE", "agent.shelter": "IL SE MET À L'ABRI",
           "agent.blocked": "IL EST BLOQUÉ", "agent.victim": "IL EST VICTIME"}
VERT, ROUGE, OR, GRIS, BLEU, VIOLET = "3ddc84", "ff6b6b", "ffd23f", "9fb0c0", "53d6ff", "c9a8ff"

def hms(t):
    """Minutes depuis minuit → « 09:20:30 »."""
    s = round(t * 60); return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}"

def net(x, n=160):
    """Texte libre (messages, LLM) : coupé, et « [ » neutralisé pour ne pas être lu comme une balise par Godot."""
    x = str(x); x = x if len(x) <= n else x[:n - 1] + "…"
    return x.replace("[", "[lb]")

def col(c, x):
    """Colore un texte pour les panneaux de Godot (BBCode)."""
    return f"[color=#{c}]{x}[/color]"
def titre(x):
    """Titre de rubrique en gras et en bleu dans un panneau."""
    return f"\n[b]{col(BLEU, x)}[/b]"

def echo(say, msg_id, aid):
    """Si un message reçu reprend mot pour mot un texte que l'habitant a lui-même envoyé (relayé par d'autres), renvoie la
    chaîne des identifiants, sinon None. Il peut l'avoir recopié de quelqu'un d'autre : la chaîne s'arrête à son envoi."""
    chaine, i = [], msg_id
    while i in say and i not in chaine and say[i]["data"]["text"] == say[msg_id]["data"]["text"]:
        chaine.append(i)
        if say[i]["agent"] == aid: return " → ".join(reversed(chaine)) if len(chaine) > 1 else None
        i = say[i]["data"].get("parent")
    return None

def sans_effet(action, etat):
    """Pourquoi la simulation ignorerait cette action dans cet état (None si elle a un effet)."""
    if action == "partir" and etat == "preparing": return "pas avant d'être prêt ; ensuite il part tout seul"
    if action == "partir" and etat != "home": return "il n'est plus chez lui"
    regle = SANS_EFFET.get(action)
    return regle[1] if regle and etat not in regle[0] else None

def pourquoi_pas(d, sc, test):
    """Rubrique « pourquoi pas une autre action ? » : ce que disent les essais répétés du LLM et les règles pour chaque action écartée."""
    rg, est_llm, etat, choix = sc["regles"], d["decider"] in ("big", "small"), sc["etat"], d["action"]
    L = [titre("POURQUOI PAS UNE AUTRE ACTION ?")]
    if est_llm: L.append(col(GRIS, "On ne peut pas lire le raisonnement d'un LLM : on regarde ce que donnent les essais et les règles."))
    orig = ((test or {}).get("variantes") or {}).get("prompt original")
    n = sum(orig["actions"].values()) if orig else 0
    for a in ACTIONS:
        if a == choix: continue
        if not est_llm:
            L.append(f"{col(ROUGE, '✗')} {ACTION_FR[a]} : {net(rg['ecartees'].get(a, 'pas le choix des règles'), 150)}"); continue
        infos = []
        if n: infos.append(f"{orig['actions'].get(a, 0)}/{n} essais avec le même prompt")
        imp = sans_effet(a, etat)
        if imp: infos.append(f"sans effet ici ({imp})")
        if a == rg["action"]: infos.append(col(OR, "c'est le choix des règles"))
        elif a in ("rester", "preparer_depart", "partir", "verifier") and rg["ecartees"].get(a): infos.append("règles : " + net(rg["ecartees"][a], 85))
        L.append(f"{col(ROUGE, '✗')} [b]{ACTION_FR[a]}[/b] : " + (" · ".join(infos) or "pas testé"))
    return L

def bloc_test(d, test):
    """Rubrique « vérification » : pour chaque variante testée (une chose changée à la fois), combien de fois l'habitant refait le même choix."""
    L = [titre("VÉRIFICATION : ON CHANGE UNE CHOSE À LA FOIS")]
    if not test: return [*L, col(GRIS, "Cette décision n'a pas été testée.")]
    choix = d["action"]
    L.append(col(GRIS, f"Combien de fois choisit-il encore « {ACTION_FR[choix]} » ? En bleu : il croit le pont fermé."))
    for nom, v in test["variantes"].items():
        tot = sum(v["actions"].values()); k = v["actions"].get(choix, 0)
        autre = max((a for a in v["actions"] if a != choix), key=lambda a: v["actions"][a], default=None)
        suite = f"  {col(GRIS, 'sinon : ' + ACTION_FR.get(autre, autre).split(' auprès')[0])}" if autre else ""
        if v.get("pont"): suite += f"  {col(BLEU, 'pont fermé : ' + str(v['pont'].get('ferme', 0)) + '/' + str(tot))}"
        gras = f"[b]{k}/{tot}[/b]"
        L.append(f"• {nom} : {col(OR, gras) if nom == 'prompt original' else gras}{suite}")
    o = test["variantes"].get("prompt original")
    if o:
        k, tot = o["actions"].get(choix, 0), sum(o["actions"].values())
        if 0 < k < tot: L.append(col(OR, "⚠ Même prompt, réponses différentes : une part du choix vient du hasard (température du LLM)."))
        elif k == 0: L.append(col(OR, "⚠ Son choix enregistré n'est jamais revenu dans ces essais : il est rare, donc dû en partie au hasard."))
    return L

def explication(e, num, total, vus, say, test):
    """Le texte complet affiché à une décision de l'habitant suivi : ce qu'il sait, ce qu'il décide, pourquoi, et les vérifications."""
    d, aid = e["data"], e["agent"]; sc = d["scene"]; rg = sc["regles"]; est_llm = d["decider"] in ("big", "small")
    qui = f"LLM {d.get('model') or ''}".strip() if est_llm else ("règles (le LLM n'a pas donné de réponse valable)" if sc.get("llm") else "règles")
    L = [f"[b]DÉCISION {num}/{total} · {hms(e['t_sim'])}[/b]  {col(GRIS, qui)}"]
    L.append(titre("CE QU'IL SAIT À CE MOMENT"))
    cb = sc["croyance_avant"]
    L.append(f"{ETAT_FR.get(sc['etat'], sc['etat'])} · " + (f"voit {sc['eau_vue_cm']} cm d'eau" if sc["eau_vue_cm"] else "n'a pas vu d'eau")
             + f" · croit : pont {cb['pont']}, refuge {cb['refuge']}, danger {'oui' if cb['danger'] else 'non'}")
    neufs = [m for m in sc["messages"] if m["id"] not in vus]; vus.update(m["id"] for m in sc["messages"])
    for m in neufs[-3:]:
        L.append(f"✉ {m['heure']} {net(m['de'], 40)} : « {net(m['texte'], 95)} »")
        ch = echo(say, m["id"], aid)
        if ch: L.append(col(OR, f"⚠ Ce qu'il ne sait pas forcément : il avait lui-même envoyé ce texte ({ch}). C'est un écho."))
    if len(neufs) > 3: L.append(col(GRIS, f"(+ {len(neufs) - 3} autre(s) nouveau(x) message(s))"))
    if not neufs: L.append(col(GRIS, "aucun nouveau message lu"))
    L.append(titre("CE QU'IL CHOISIT"))
    L.append(f"[b]{col(VERT, '✓ ' + ACTION_FR[d['action']].upper())}[/b] · risque déclaré {d.get('risk')}/100")
    pont = (((sc.get("llm") or {}).get("reponse") or {}).get("croyance") or {}).get("pont_central") if est_llm else None
    if pont and pont != cb["pont"]: L.append(col(OR, f"Il change d'avis sur le pont : {cb['pont']} → [b]{pont}[/b]"))
    imp = sans_effet(d["action"], sc["etat"])
    if imp: L.append(col(OR, f"⚠ Sans effet : il est « {ETAT_FR.get(sc['etat'], sc['etat'])} » ({imp})."))
    L.append(titre("POURQUOI ?"))
    L.append(f"Il dit : [i]« {net(d.get('why', ''))} »[/i]")
    if est_llm: L.append(col(GRIS, "C'est un texte écrit par le LLM : il ne prouve pas la vraie cause."))
    src = ", ".join(f"{SOURCE_FR[k]} {v:g}" for k, v in sorted(rg["sources_risque"].items(), key=lambda x: -x[1]) if v > 0) or "aucune"
    L.append(("Avec ces informations, les règles auraient choisi : [b]" + ACTION_FR[rg["action"]] + "[/b]. " if est_llm else "")
             + f"Risque calculé par les règles : {rg['risque']}/100 ({src}).")
    if not est_llm:
        for c in rg["conditions"]:
            v, s = (("oui" if x else "non") if isinstance(x, bool) else x for x in (c["valeur"], c["seuil"]))
            L.append(f"{col(VERT, '✓') if c['ok'] else col(ROUGE, '✗')} {c['test']} : {v} (il faut {s})")
    L += pourquoi_pas(d, sc, test)
    if est_llm: L += bloc_test(d, test)
    return "\n".join(L)

def cle(e):
    """Ce qui rend une décision nouvelle (pour ne pas s'arrêter deux fois sur la même chose avec un habitant à règles)."""
    d = e["data"]; sc = d["scene"]; rg = sc["regles"]
    return (d["action"], d["decider"], sc["etat"], rg["action"], tuple(c["ok"] for c in rg["conditions"]), d["why"] if d["decider"] != "rule" else "")

def preparer(evs, aid, tests=None):
    """Renvoie les événements avec, pour l'habitant suivi, les « explication » (chacune fait une pause) et les positions
    intermédiaires. tests : le JSON de verifier_causes.py pour ce même run et cet habitant, ou None."""
    start = next((e for e in evs if e["type"] == "run.start"), None)
    noms = {a["id"]: a["name"] for a in start["data"]["agents"]} if start else {}
    if aid not in noms: raise ValueError(f"habitant inconnu : {aid}")
    if tests and (tests.get("run") != start["run_id"] or tests.get("agent") != aid):
        raise ValueError(f"ces tests concernent {tests.get('agent')} dans le run {tests.get('run')}, pas {aid} dans {start['run_id']}")
    say = {e["data"]["msg_id"]: e for e in evs if e["type"] == "agent.say"}
    decisions, derniere = [], None
    for e in evs:
        if e.get("agent") == aid and e["type"] == "agent.think" and e["data"].get("scene"):
            if cle(e) != derniere: decisions.append(id(e))
            derniere = cle(e)
    if not decisions: raise ValueError(f"{aid} n'a pas été suivi dans ce run : refaites-le avec SCENE={aid}")
    out, vus, num, finis = [], set(), 0, set()
    for e in evs:
        out.append(e)
        if e.get("agent") != aid: continue
        if id(e) in decisions:
            num += 1
            test = ((tests or {}).get("moments") or {}).get(hms(e["t_sim"]))
            out.append(panneau(e, explication(e, num, len(decisions), vus, say, test)))
        elif e["type"] in MOMENTS and (e["type"] not in finis or e["type"] == "agent.depart"):
            finis.add(e["type"]); d = e["data"]
            detail = f"Vers {d['refuge']} par {str(d['via']).replace('_', ' ')}. Raison enregistrée : « {net(d.get('why') or '?')} »" if e["type"] == "agent.depart" \
                else f"Refuge : {d['refuge']}." if e["type"] == "agent.arrive" else f"Raison : {net(d.get('reason') or '?')}."
            out.append(panneau(e, f"[b]{hms(e['t_sim'])} · {col(VIOLET, MOMENTS[e['type']])}[/b]\n\n{detail}\n\n"
                                  + col(GRIS, "Ce n'est pas une nouvelle décision du LLM ou des règles : c'est la suite de ses choix.")))
    return intercaler(out, aid)

def panneau(e, texte):
    """Transforme un texte en événement « explication » affiché par Godot à l'heure de la décision."""
    return {"schema": e["schema"], "type": "explication", "run_id": e["run_id"], "seq": -1, "t_sim": e["t_sim"], "t_proc": e["t_proc"],
            "agent": e["agent"], "replay": True, "data": {"texte": texte}}

# ---------- positions intermédiaires ----------
def projeter(chemin, x, z, mini=0.0):
    """Distance parcourue le long du chemin au point le plus proche de (x, z) (après « mini »), et écart à ce point."""
    meilleur, cumul = (mini, float("inf")), 0.0
    for (ax, az), (bx, bz) in zip(chemin, chemin[1:]):
        lg = math.hypot(bx - ax, bz - az)
        if lg > 0:
            u = max(0.0, min(1.0, ((x - ax) * (bx - ax) + (z - az) * (bz - az)) / lg ** 2))
            ecart = math.hypot(ax + u * (bx - ax) - x, az + u * (bz - az) - z)
            if cumul + u * lg >= mini - 1e-6 and ecart < meilleur[1] - 1e-6: meilleur = (cumul + u * lg, ecart)
        cumul += lg
    return meilleur

def point(chemin, s):
    """Position à une distance donnée le long d'un chemin (pour interpoler la marche de l'habitant suivi)."""
    for (ax, az), (bx, bz) in zip(chemin, chemin[1:]):
        lg = math.hypot(bx - ax, bz - az)
        if lg > 0 and s <= lg: return ax + (bx - ax) * s / lg, az + (bz - az) * s / lg
        s -= lg
    return tuple(chemin[-1])

def intercaler(evs, aid, pas=1 / 60):
    """Ajoute un world.tick par seconde simulée entre deux world.tick enregistrés."""
    ticks = [e for e in evs if e["type"] == "world.tick"]
    trajets = [e for e in evs if e.get("agent") == aid and e["type"] in TRAJET and e["data"].get("path")]
    fins = [(e["t_sim"], e["type"]) for e in evs if e.get("agent") == aid and e["type"] in FIN_TRAJET]
    neufs = []
    for a, b in zip(ticks, ticks[1:]):
        t0, t1 = a["t_sim"], b["t_sim"]; avant = {p["id"]: p for p in a["data"]["agents"]}
        n = round((t1 - t0) / pas)
        for k in range(1, n):
            t = t0 + (t1 - t0) * k / n; u = k / n; pos = []
            for q in b["data"]["agents"]:
                p = avant.get(q["id"], q)
                x, z = p["x"] + (q["x"] - p["x"]) * u, p["z"] + (q["z"] - p["z"]) * u
                if q["id"] == aid: x, z = sur_les_rues(p, q, t0, t1, t, trajets, fins, (x, z))
                pos.append({**p, "x": round(x, 2), "z": round(z, 2), "depth": p["depth"] + (q["depth"] - p["depth"]) * u})
            neufs.append({**a, "seq": -1, "t_sim": t, "data": {**a["data"], "level": a["data"]["level"] + (b["data"]["level"] - a["data"]["level"]) * u, "agents": pos}})
    # fusion dans l'ordre du temps : à heure égale, les vrais événements passent d'abord
    out, i = [], 0
    for e in evs:
        while i < len(neufs) and neufs[i]["t_sim"] < e["t_sim"] - 1e-9: out.append(neufs[i]); i += 1
        out.append(e)
    return out + neufs[i:]

def sur_les_rues(p, q, t0, t1, t, trajets, fins, droite):
    """Position de l'habitant suivi à l'heure t : le long de son trajet enregistré s'il n'en a qu'un entre deux positions."""
    utiles = [e for e in trajets if e["t_sim"] <= t1]
    if not utiles or sum(t0 < e["t_sim"] for e in utiles) > 1: return droite
    tr = utiles[-1]; debut = max(t0, tr["t_sim"])
    if tr["t_sim"] > t0 and tr["type"] == "agent.reroute": return droite          # change de chemin entre les deux positions
    fin, nature = next((f for f in fins if tr["t_sim"] <= f[0] <= t1), (t1, None))
    if fin <= t0: return droite                                                   # déjà arrivé : petit déplacement dans le refuge
    if t <= debut: return p["x"], p["z"]
    chemin = [tuple(c) for c in tr["data"]["path"]]
    s0, e0 = projeter(chemin, p["x"], p["z"])
    # seule une vraie arrivée mène au bout du chemin ; à l'abri, bloqué ou victime : il s'arrête à sa position enregistrée
    if nature == "agent.arrive" and fin < t1: s1, e1 = sum(math.dist(x, y) for x, y in zip(chemin, chemin[1:])), 0.0
    else: s1, e1 = projeter(chemin, q["x"], q["z"], s0)
    if e0 > .5 or e1 > .5 or s1 < s0: return droite                               # pas sur ce trajet : on n'invente pas
    if t >= fin: return point(chemin, s1)
    return point(chemin, s0 + (s1 - s0) * (t - debut) / max(1e-9, fin - debut))
