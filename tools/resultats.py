"""Page HTML des résultats d'un run : sort final de chaque habitant et pourquoi, ses décisions et justifications,
les souvenirs retrouvés par le RAG, ses messages, ses prompts (habitants listés dans SCENE), indicateurs et statistiques LLM.
La page est autonome (s'ouvre dans un navigateur, sans serveur) ; elle se recharge toute seule tant que le run n'est pas fini.
  python tools/resultats.py <run_id>              -> data/resultats/<run_id>.html
  python tools/resultats.py <run_id> --suivre     -> idem, puis la refait toutes les 10 s jusqu'à la fin du run (bouton Résultats (L) de Godot)
  python tools/resultats.py                       -> le dernier run modifié"""
import glob, json, os, sys, time

ICI = os.path.dirname(os.path.abspath(__file__))
RACINE = os.path.dirname(ICI)
RUNS = os.path.join(RACINE, "data", "runs")
SORTIES = os.path.join(RACINE, "data", "resultats")
MODELE = os.path.join(ICI, "resultats_modele.html")


def dernier_run():
    """Le fichier de run le plus récemment modifié (le run en cours ou le dernier terminé)."""
    f = glob.glob(os.path.join(RUNS, "*.jsonl"))
    if not f: sys.exit(f"aucun run dans {RUNS}")
    return max(f, key=os.path.getmtime)


def hm(t):
    """Heure simulée (minutes depuis minuit) écrite en HH:MM."""
    if t is None or isinstance(t, str): return t
    t = float(t); return f"{int(t) // 60:02d}:{int(t) % 60:02d}"


def court(x, n=220):
    """Texte coupé à n caractères, pour les tableaux de la page."""
    x = "" if x is None else str(x)
    return x if len(x) <= n else x[:n - 1] + "…"


def indicateurs_en_direct(chemin):
    """Run pas encore fini : indicateurs recalculés avec sim/indicators.py (le même code que la simulation et la passerelle),
    et statistiques LLM tirées du dernier événement metrics."""
    sys.path.insert(0, os.path.join(RACINE, "sim"))
    try: from indicators import Indicators
    except Exception: return {}, {}
    ind, out, met = Indicators(), {}, {}
    with open(chemin, encoding="utf-8") as f:
        for ligne in f:
            try: e = json.loads(ligne)
            except ValueError: continue
            try: o = ind.feed(e)
            except Exception: o = None
            if o: out = o
            if e["type"] == "metrics": met = e["data"]
    return out, met


def charger(chemin):  # noqa: C901 (un seul passage sur le fichier, un cas par type d'événement)
    """Lit le JSONL du run : run.start, run.end, et pour chaque habitant ses décisions, souvenirs, messages et sort."""
    start, end, ag, evs = None, None, {}, []
    with open(chemin, encoding="utf-8") as f:
        for ligne in f:
            try: e = json.loads(ligne)
            except ValueError: continue                         # dernière ligne d'un run en cours, pas encore finie

            if e["type"] == "run.start": start = e
            elif e["type"] == "run.end": end = e
            if e["type"] not in ("world.tick", "flood.update", "metrics", "tick"): evs.append(e)
    if not start: sys.exit("pas de run.start dans ce fichier")
    for p in start["data"]["agents"]:
        ag[p["id"]] = {"p": p, "ev": [], "recus": [], "n_think": 0, "n_llm": 0, "n_say": 0, "fin": None, "issue": None,
                       "t_prep": None, "t_dep": None, "t_arr": None, "depart": None, "detresse": [], "victime": None, "abri": None,
                       "eau_max": 0.0, "prompts": [], "croyance": None, "reroutes": 0, "maison": None}
    noms = {k: v["p"]["name"] for k, v in ag.items()}
    for e in evs:
        t, d, a, typ = e["t_sim"], e["data"], e.get("agent"), e["type"]
        A = ag.get(a)
        if typ == "agent.think" and A:
            A["n_think"] += 1
            llm = d.get("decider") in ("big", "small")
            if llm: A["n_llm"] += 1
            item = {"t": hm(t), "k": "think", "action": d.get("action"), "why": d.get("why"), "dec": d.get("decider"),
                    "model": d.get("model"), "lat": d.get("latency_ms"), "risk": d.get("risk"), "chemin": d.get("chemin"),
                    "api": d.get("api"), "sup": d.get("supervision")}
            if llm or d.get("retrieved"):
                item["query"] = d.get("query")
                item["ret"] = [court(r, 200) for r in (d.get("retrieved") or [])[:4]]
                item["fiab"] = [m.get("id") for m in (d.get("retrieved_meta") or []) if not m.get("reliable", True)]
            sc = d.get("scene")
            if sc and isinstance(sc.get("llm"), dict):
                L = sc["llm"]
                A["prompts"].append({"t": hm(t), "systeme": L.get("systeme"), "prompt": L.get("prompt"),
                                     "reponse": L.get("reponse"), "valide": L.get("valide"), "regles": sc.get("regles")})
            # on garde toutes les décisions LLM, et seulement les changements d'action pour les règles (sinon des centaines de lignes)
            prec = next((x for x in reversed(A["ev"]) if x["k"] == "think"), None)
            if llm or not prec or prec.get("action") != item["action"] or prec.get("why") != item["why"]:
                A["ev"].append(item)
        elif typ == "agent.belief" and A:
            A["croyance"] = d
            A["ev"].append({"t": hm(t), "k": "belief", "txt": f"croit : pont {d.get('bridge')}, refuge {d.get('refuge')}, danger {'oui' if d.get('danger') else 'non'}, risque {d.get('risk')}"})
        elif typ == "agent.say" and A:
            A["n_say"] += 1
            dest = ", ".join(noms.get(x, x) for x in d.get("to", []))
            A["ev"].append({"t": hm(t), "k": "say", "txt": f"[{d.get('kind')}] à {dest} : « {court(d.get('text'), 180)} »"})
            for x in d.get("to", []):
                if x in ag and len(ag[x]["recus"]) < 60:
                    ag[x]["recus"].append({"t": hm(t), "de": f"{noms.get(a, a)} ({a})", "kind": d.get("kind"),
                                           "canal": (d.get("canaux") or {}).get(x), "txt": court(d.get("text"), 180)})
        elif typ == "official.bulletin":
            for x in d.get("to", []):
                if x in ag and len(ag[x]["recus"]) < 60:
                    ag[x]["recus"].append({"t": hm(t), "de": "Mairie", "kind": "officiel", "canal": (d.get("canaux") or {}).get(x), "txt": court(d.get("text"), 180)})
        elif typ == "rumor":
            for x in d.get("targets", []):
                if x in ag: ag[x]["recus"].append({"t": hm(t), "de": "inconnu", "kind": "rumeur", "canal": None, "txt": court(d.get("text"), 180)})
        elif typ == "agent.prepare" and A:
            A["t_prep"] = A["t_prep"] or t
            A["ev"].append({"t": hm(t), "k": "move", "txt": f"se prépare (prêt à {hm(d.get('ready_at'))}, vers {d.get('refuge')})"})
        elif typ == "agent.depart" and A:
            A["t_dep"] = t; A["depart"] = d
            A["ev"].append({"t": hm(t), "k": "move", "txt": f"PART vers {d.get('refuge')} par {d.get('via')} ({d.get('length')} m)" + (f" — {court(d.get('why'), 160)}" if d.get("why") else "")})
        elif typ == "agent.reroute" and A:
            A["reroutes"] += 1
            prec = next((x for x in reversed(A["ev"]) if x["k"] == "reroute"), None)
            txt = f"change de chemin ({d.get('reason')}) : vers {d.get('refuge')} par {d.get('via')}"
            if not prec or prec["txt"] != txt: A["ev"].append({"t": hm(t), "k": "reroute", "txt": txt})
        elif typ == "agent.arrive" and A:
            A["t_arr"] = t
            A["ev"].append({"t": hm(t), "k": "safe", "txt": f"ARRIVE au refuge {d.get('refuge')} ({d.get('load')}/{d.get('cap')} places)"})
        elif typ == "agent.shelter" and A:
            A["abri"] = (t, d.get("reason"))
            A["ev"].append({"t": hm(t), "k": "safe", "txt": f"se met à l'abri : {d.get('reason')}"})
        elif typ == "agent.observe" and A:
            dep = d.get("depth") or 0
            if dep >= A["eau_max"] + 0.05 or (A["eau_max"] == 0 and dep > 0):
                A["ev"].append({"t": hm(t), "k": "obs", "txt": f"voit l'eau : {round(dep * 100)} cm"})
            A["eau_max"] = max(A["eau_max"], dep)
        elif typ == "agent.verify" and A:
            A["ev"].append({"t": hm(t), "k": "move", "txt": "appelle le poste municipal pour vérifier"})
        elif typ == "agent.verify_result" and A:
            A["ev"].append({"t": hm(t), "k": "move", "txt": f"réponse du poste : {d.get('result')}"})
        elif typ == "agent.distress" and A:
            A["detresse"].append((t, d.get("reason")))
            A["ev"].append({"t": hm(t), "k": "danger", "txt": f"EN DANGER : {d.get('reason')}"})
        elif typ == "agent.distress_end" and A:
            A["ev"].append({"t": hm(t), "k": "safe", "txt": "n'est plus en danger"})
        elif typ == "agent.victim" and A:
            A["victime"] = (t, d.get("reason"))
            A["ev"].append({"t": hm(t), "k": "danger", "txt": f"VICTIME : {d.get('reason')}"})
        elif typ == "message.lost" and A:
            A["ev"].append({"t": hm(t), "k": "obs", "txt": f"message non transmis à {', '.join(d.get('to', []))} ({d.get('reason')})"})
        elif typ == "house.damage":
            for x in d.get("agents", []):
                if x in ag:
                    ag[x]["maison"] = d.get("level")
                    ag[x]["ev"].append({"t": hm(t), "k": "obs", "txt": f"maison {d.get('house')} : dégâts {d.get('level')} ({round((d.get('depth') or 0) * 100)} cm)"})
        elif typ == "llm.incident" and A:
            A["ev"].append({"t": hm(t), "k": "danger", "txt": f"incident LLM ({d.get('kind')}) : {court(d.get('detail'), 160)}" + ("" if d.get("kind") in ("llm_retard", "unsupported_belief", "danger_ignored") else " → décision par les règles")})
    fins = {x["id"]: x for x in (end["data"]["agents"] if end else [])}
    for k, A in ag.items():
        f = fins.get(k, {}); A["fin"] = f
        A["issue"], A["pourquoi"] = issue(A, f)
    return start, end, ag


def issue(A, f):
    """Sort final d'un habitant (refuge, abri, chez lui, victime…) et la raison, même si le run n'est pas fini."""
    st = f.get("state")
    if not st:                                                  # run pas encore fini : état d'après ses derniers événements
        st = ("victim" if A["victime"] else "arrived" if A["t_arr"] else "sheltered" if A["abri"] else
              "walking" if A["t_dep"] else "home")
    nom = A["p"]["name"]
    dep = A["depart"] or {}
    dernier = next((x for x in reversed(A["ev"]) if x["k"] == "think"), None)
    raison = f" Sa dernière justification : « {court(dernier['why'], 200)} »" if dernier and dernier.get("why") else ""
    if st == "victim" or A["victime"]:
        t, r = A["victime"] or (None, "")
        return "victime", f"{nom} n'a pas survécu : {r} (à {hm(t)}).{raison}"
    if st == "arrived":
        return "refuge", (f"{nom} a survécu : parti à {hm(A['t_dep'])} vers {dep.get('refuge', f.get('refuge'))} par {dep.get('via')}, "
                          f"arrivé à {hm(A['t_arr'])}." + (f" Il a dû changer {A['reroutes']} fois de chemin." if A["reroutes"] else "") + raison)
    if st == "sheltered":
        t, r = A["abri"] or (None, "à l'abri")
        return "abri", (f"{nom} a survécu à l'abri ({r}, à {hm(t)})" + (f", après être parti à {hm(A['t_dep'])}" if A["t_dep"] else "") +
                        f". Eau vue au plus : {round(A['eau_max'] * 100)} cm." + raison)
    if st == "home":
        if not f.get("state"):
            return "maison", f"{nom} est encore chez lui pour l'instant (run en cours). Eau vue au plus : {round(A['eau_max'] * 100)} cm." + raison
        return "maison", (f"{nom} n'est jamais parti et a survécu chez lui (étage ou eau trop basse). Eau vue au plus : {round(A['eau_max'] * 100)} cm." + raison)
    if st == "walking":
        return "route", f"{nom} est encore en route" + (" (run en cours)" if not f.get("state") else " à la fin du run") + f", vers {(A['depart'] or {}).get('refuge', f.get('refuge'))}." + raison
        return "route", f"{nom} était encore en route à la fin du run, vers {f.get('refuge')}." + raison
    return st or "?", f"État final : {st}." + raison


def page(chemin_run, sortie):
    """Écrit la page HTML des résultats du run à partir du modèle resultats_modele.html."""
    start, end, ag = charger(chemin_run)
    S = start["data"]; E = end["data"] if end else {}
    if not end:
        ind, met = indicateurs_en_direct(chemin_run)
        E = {**met, "indicators": ind}
    agents = []
    for k, A in ag.items():
        p = A["p"]; f = A["fin"] or {}
        agents.append({"id": k, "nom": p["name"], "moteur": p.get("engine"), "model": p.get("model"), "situation": p.get("situation"),
                       "famille": p.get("famille"), "dependants": p.get("dependants"), "canaux": p.get("canaux"), "contacts": p.get("contacts"),
                       "regles": {x: p.get(x) for x in ("trust_off", "trust_nb", "mob", "threshold", "prep", "needs_conf", "no_stairs", "local_obs", "knows_detour", "relay", "verifier")},
                       "issue": A["issue"], "pourquoi": A["pourquoi"], "etat": f.get("state"), "refuge": f.get("refuge") or (A["depart"] or {}).get("refuge") or (A["croyance"] or {}).get("refuge"), "via": f.get("via"),
                       "t_prep": hm(A["t_prep"]), "t_dep": hm(A["t_dep"]), "t_arr": hm(A["t_arr"]), "mouille": f.get("wet"),
                       "eau_max": round(A["eau_max"] * 100), "n_think": A["n_think"], "n_llm": A["n_llm"], "n_say": A["n_say"], "n_recus": len(A["recus"]),
                       "croyance": A["croyance"], "maison": A["maison"], "ev": A["ev"], "recus": A["recus"], "prompts": A["prompts"]})
    info = {"run": start["run_id"], "scenario": S.get("scenario"), "mode": S.get("mode"), "seed": S.get("seed"), "n": S.get("n_agents"),
            "time_scale": S.get("time_scale"), "crue": (S.get("crue") or {}).get("nom"), "models": S.get("models"),
            "llm_agents": S.get("llm_agents"), "apis": [b.get("name") + " (" + b.get("provider", "") + ")" for b in S.get("apis", [])],
            "bridge_close": hm(S.get("bridge_close_at")), "rumor_at": hm(S.get("rumor_at")), "update_at": hm(S.get("update_at")),
            "ind": E.get("indicators", {}),
            "llm": {k: E.get(k) for k in ("calls", "calls_total", "tokens_in", "tokens_out", "incidents", "incidents_by_kind", "temporal_violations", "avg_latency_ms", "p95_latency_ms", "memoire",
                                       "calls_by_api", "supervision", "avg_decision_ms", "p95_decision_ms")}, "supervision": S.get("supervision"),
            "fin": bool(end), "fichier": os.path.basename(chemin_run), "genere": time.strftime("%H:%M:%S")}
    data = json.dumps({"info": info, "agents": agents}, ensure_ascii=False).replace("</", "<\\/")
    html = open(MODELE, encoding="utf-8").read().replace("/*DONNEES*/null", data)
    tmp = sortie + ".tmp"                                       # écrit à côté puis remplace : le navigateur ne lit jamais une page à moitié écrite
    open(tmp, "w", encoding="utf-8").write(html); os.replace(tmp, sortie)
    return sortie, len(agents), bool(end)


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    run = os.path.join(RUNS, args[0] + ".jsonl") if args else dernier_run()
    if not os.path.exists(run): sys.exit(f"run introuvable : {run}")
    os.makedirs(SORTIES, exist_ok=True)
    sortie = os.path.join(SORTIES, os.path.splitext(os.path.basename(run))[0] + ".html")
    s, n, fini = page(run, sortie); print(f"{n} habitants -> {s}", flush=True)
    if "--suivre" in sys.argv:                                  # run en cours : refaire la page quand le fichier avance, jusqu'à run.end
        vu, calme = os.path.getmtime(run), 0
        while not fini and calme < 60:                          # 60 × 10 s sans nouvel événement : run abandonné, on s'arrête
            time.sleep(10)
            m = os.path.getmtime(run)
            if m == vu: calme += 1; continue
            vu, calme = m, 0
            try: s, n, fini = page(run, sortie)
            except Exception as ex: print("réessai :", repr(ex)[:100], flush=True)
