"""Page HTML de comparaison des runs : tous les runs de data/runs (d'hier, d'aujourd'hui, de demain…), avec leurs réglages
et leurs résultats ; on coche ceux qu'on veut comparer et la page les met côte à côte (habitants au refuge, victimes,
dégâts, contexte commun, tokens, latence…), avec l'écart au run de référence et la meilleure valeur de chaque ligne.
La page est autonome (s'ouvre dans un navigateur, sans serveur). Bouton « Comparer les runs (Y) » de Godot.
  python tools/comparer.py                    -> data/resultats/comparaison.html
  python tools/comparer.py --courant <run_id> -> idem, avec ce run coché d'office (le run affiché dans Godot)
Pour aller vite, seuls la première ligne (run.start) et la dernière (run.end) de chaque fichier sont lues ;
un run pas encore fini n'a ses indicateurs recalculés que s'il est le run courant."""
import glob, json, os, sys, time

ICI = os.path.dirname(os.path.abspath(__file__))
RACINE = os.path.dirname(ICI)
RUNS = os.path.join(RACINE, "data", "runs")
SORTIES = os.path.join(RACINE, "data", "resultats")
MODELE = os.path.join(ICI, "comparer_modele.html")


def hm(t):
    """Minutes simulées depuis minuit -> « HH:MM » (une heure déjà écrite reste telle quelle)."""
    if t is None or isinstance(t, str): return t
    t = float(t); return f"{int(t) // 60:02d}:{int(t) % 60:02d}"


def bouts(chemin):
    """Premier et dernier événement JSON du fichier, sans lire le milieu (un run fait jusqu'à 50 Mo)."""
    with open(chemin, "rb") as f:
        try: debut = json.loads(f.readline())
        except ValueError: return None, None
        f.seek(0, os.SEEK_END); taille = f.tell(); n = 1 << 16
        while True:                                              # remonte jusqu'à avoir la dernière ligne complète
            f.seek(max(0, taille - n)); bloc = f.read()
            lignes = [x for x in bloc.split(b"\n") if x.strip()]
            if n < taille: lignes = lignes[1:]                   # la première ligne du bloc est coupée
            for x in reversed(lignes):
                try: return debut, json.loads(x)
                except ValueError: continue                      # dernière ligne d'un run en cours, pas encore finie
            if n >= taille: return debut, None
            n *= 4


def resume(chemin, courant):
    """Réglages et résultats d'un run, à plat, pour la page."""
    start, fin = bouts(chemin)
    if not start or start.get("type") != "run.start": return None
    S = start["data"]; rid = start.get("run_id") or os.path.splitext(os.path.basename(chemin))[0]
    E = fin["data"] if fin and fin.get("type") == "run.end" else None
    if E is None and rid == courant:                             # run courant pas fini : indicateurs recalculés (même code que la simulation)
        sys.path.insert(0, ICI)
        from resultats import indicateurs_en_direct
        ind, met = indicateurs_en_direct(chemin)
        E = {**met, "indicators": ind, "_en_cours": True}
    ind = (E or {}).get("indicators", {})
    etats = {}
    for a in (E or {}).get("agents", []): etats[a.get("state")] = etats.get(a.get("state"), 0) + 1
    msgs = ind.get("messages", {}) or {}
    dmg = ind.get("damage", {}) or {}
    llm = S.get("llm_agents") or []
    engines = {}
    for a in S.get("agents", []): engines[a.get("engine") or a.get("kind")] = engines.get(a.get("engine") or a.get("kind"), 0) + 1
    tin, tout = (E or {}).get("tokens_in"), (E or {}).get("tokens_out")
    return {
        "id": rid, "fichier": os.path.basename(chemin), "date": int(start.get("t_proc") or os.path.getmtime(chemin) * 1000),
        "fini": bool(E) and not E.get("_en_cours"), "en_cours": bool(E and E.get("_en_cours")), "a_resultats": bool(E),
        # durée simulée : un run relancé tout de suite (touche R) a un run.end, mais au bout de quelques minutes seulement
        "duree": round((fin or {}).get("t_sim", S.get("t_start", 0)) - S.get("t_start", 0), 1) if fin else None,
        "complet": bool(fin) and fin.get("type") == "run.end" and fin.get("t_sim", 0) >= (S.get("t_end") or 600) - 1,
        # réglages
        "scenario": S.get("scenario"), "mode": S.get("mode"), "crue": (S.get("crue") or {}).get("type") if isinstance(S.get("crue"), dict) else S.get("crue"),
        "seed": S.get("seed"), "n": S.get("n_agents"), "n_llm": len(llm), "n_big": engines.get("big", 0), "n_small": engines.get("small", 0),
        "models": S.get("models") or {}, "apis": [b.get("name") for b in S.get("apis", [])], "time_scale": S.get("time_scale"),
        "rumeur": S.get("rumor_at") if isinstance(S.get("rumor_at"), str) else hm(S.get("rumor_at")), "evacuation": hm(S.get("update_at")),
        "pont_ferme": hm(S.get("bridge_close_at")), "panne": S.get("panne_reseau"), "lots": len(S.get("lots") or []), "perso": bool(S.get("overrides")),
        # résultats : le sort des habitants
        "refuge": ind.get("safe"), "abri": ind.get("sheltered", etats.get("sheltered")), "maison": etats.get("home") if E and not E.get("_en_cours") else None,
        "route": etats.get("walking") if E and not E.get("_en_cours") else None, "victimes": ind.get("victims"), "exposes": ind.get("exposed"),
        "partis": ind.get("departed"), "delai": ind.get("depart_delay_avg"), "bloques": ind.get("blocked"), "mouille": ind.get("wet_avg_min"),
        "sinistrees": dmg.get("sinistree"), "graves": dmg.get("graves"), "legers": dmg.get("legers"), "maisons": ind.get("houses"),
        # information
        "contexte": ind.get("common_context_avg"), "ex_pont": ind.get("exact_bridge"), "ex_refuge": ind.get("exact_refuge"), "ex_danger": ind.get("exact_danger"),
        "rumeur_relais": ind.get("rumor_relays_before_correction"), "rumeur_corrigee": ind.get("rumor_corrected"),
        "messages": sum(v for k, v in msgs.items() if k not in ("officiel",)) if msgs else None, "verifies": ind.get("verified"), "perdus": ind.get("messages_lost"),
        # coût LLM
        "appels": (E or {}).get("calls_total"), "tokens_in": tin, "tokens_out": tout, "tokens": (tin or 0) + (tout or 0) if tin is not None else None,
        "latence": (E or {}).get("avg_latency_ms"), "p95": (E or {}).get("p95_latency_ms"), "incidents": (E or {}).get("incidents"),
        "bascules": (E or {}).get("api_fallbacks"), "par_api": (E or {}).get("calls_by_api") or {},
        # correction des réponses LLM (LLM_CORRECTION) et incidents par type
        "correction": bool(S.get("llm_correction")), "relances": (E or {}).get("llm_corrections", 0 if E and llm else None),
        "relances_ok": (E or {}).get("llm_corrected", 0 if E and llm else None),
        **{"inc_" + k: ((E or {}).get("incidents_by_kind") or {}).get(k, 0) if E and llm else None for k in INCIDENTS},
        "inc_autres": sum(v for k, v in ((E or {}).get("incidents_by_kind") or {}).items() if k not in INCIDENTS) if E and llm else None,
    }


INCIDENTS = ("unsupported_belief", "danger_ignored", "invalid_output", "unparsable", "timeout")


def page(courant=None):
    """Lit tous les runs et écrit data/resultats/comparaison.html ; renvoie (chemin, nombre de runs)."""
    runs = []
    for chemin in glob.glob(os.path.join(RUNS, "*.jsonl")):
        try: r = resume(chemin, courant)
        except Exception as ex: print("ignoré :", os.path.basename(chemin), repr(ex)[:100], flush=True); continue
        if r: runs.append(r)
    runs.sort(key=lambda r: -r["date"])
    data = json.dumps({"runs": runs, "courant": courant, "genere": time.strftime("%d/%m/%Y %H:%M:%S")}, ensure_ascii=False).replace("</", "<\\/")
    html = open(MODELE, encoding="utf-8").read().replace("/*DONNEES*/null", data)
    os.makedirs(SORTIES, exist_ok=True)
    sortie = os.path.join(SORTIES, "comparaison.html"); tmp = sortie + ".tmp"   # écrit à côté puis remplace : jamais de page à moitié écrite
    open(tmp, "w", encoding="utf-8").write(html); os.replace(tmp, sortie)
    return sortie, len(runs)


if __name__ == "__main__":
    a = sys.argv[1:]
    courant = a[a.index("--courant") + 1] if "--courant" in a and a.index("--courant") + 1 < len(a) else None
    s, n = page(courant); print(f"{n} runs -> {s}", flush=True)
