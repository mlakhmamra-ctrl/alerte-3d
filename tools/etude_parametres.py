"""Étude des paramètres et des comportements (règles : 5 graines par configuration ; LLM : 3 graines, 4 habitants LLM).
  python tools/etude_parametres.py run       -> lance les lots (docker compose, sans Kafka ni Godot), runs dans data/etude/<config>/
  python tools/etude_parametres.py rapport   -> tableaux Markdown (effet des paramètres, comportements par profil, règles / LLM)
  python tools/etude_parametres.py compare   -> seulement la comparaison règles / LLM
  python tools/etude_parametres.py presque   -> situations presque identiques : 20 graines, puis la même chose avec l'alerte 1 min plus tard
  python tools/etude_parametres.py presque_llm -> la même étude avec 20 agents LLM (même graine rejouée 4 fois, 5 graines, alerte 1 min plus tard)
  python tools/etude_parametres.py controle [run] -> règles / LLM contrôlé : 10 graines appariées, les 20 mêmes habitants en LLM ou en règles ;
                                               « run » lance les runs manquants (runs dans data/etude_controle/), sans « run » : le tableau
Les réglages de la page Villageois sont ignorés (VILLAGEOIS_FILE inexistant) : seuls les paramètres de la grille changent."""
import glob, json, os, statistics, subprocess, sys

SEEDS = 5
REF = {"SCENARIO": "pont_ferme", "CRUE": "rapide", "UPDATE_AT": "09:05", "RUMOR_AT": "09:20", "PANNE_RESEAU": "none", "N_AGENTS": "100"}
GRID = {}
for crue in ("lente", "rapide", "eclair"):                         # 1. vitesse de la crue x heure de l'alerte d'évacuation
    for maj in ("09:01", "09:05", "09:10", "09:20", "09:30"):
        GRID[f"crue_{crue}__alerte_{maj.replace(':', 'h')}"] = {"CRUE": crue, "UPDATE_AT": maj}
GRID["sans_rumeur"] = {"RUMOR_AT": "none"}                        # 2. un facteur à la fois, autour de la référence
GRID["rumeur_tot_09h03"] = {"RUMOR_AT": "09:03"}
GRID["reseau_coupe_09h03"] = {"PANNE_RESEAU": "09:03"}
GRID["pont_ouvert"] = {"SCENARIO": "pont_ouvert"}
GRID["population_50"] = {"N_AGENTS": "50"}
GRID["population_200"] = {"N_AGENTS": "200"}
SEUILS = {"danger_dehors_20cm": {"OUT_DANGER": ".2"}, "danger_dehors_40cm": {"OUT_DANGER": ".4"},   # 3. sensibilité aux seuils de maquette
          "danger_rdc_30cm": {"IN_DANGER": ".3"}, "danger_rdc_70cm": {"IN_DANGER": ".7"},
          "victime_apres_5min": {"VICTIM_MIN": "5"}, "victime_apres_30min": {"VICTIM_MIN": "30"}}
GRID.update(SEUILS)
COMPARE = {"CRUE": "lente", "UPDATE_AT": "09:10"}                 # 4. règles / LLM : situation non jouée d'avance (66 % au refuge en règles)
GRID["regles__rumeur_09h03"] = {**COMPARE, "RUMOR_AT": "09:03"}
GRID["regles__sans_rumeur"] = {**COMPARE, "RUMOR_AT": "none"}
GRID["llm__rumeur_09h03"] = {**COMPARE, "RUMOR_AT": "09:03"}       # les 4 habitants LLM de la fiche (A04, A05, A06, A11) ; A06 reçoit la rumeur
GRID["llm__sans_rumeur"] = {**COMPARE, "RUMOR_AT": "none"}
LLM_SEEDS = 3                                                     # environ 8 min par run LLM (Ollama + Groq)
OUT = "data/etude"

def run():
    """Lance chaque lot de la grille (5 graines par configuration à règles, 3 pour les LLM) dans le conteneur sim, sans Kafka ni Godot ; un lot déjà fait est sauté."""
    for name, over in GRID.items():
        if glob.glob(f"{OUT}/{name}/*.jsonl"): print("déjà fait :", name); continue
        cfg = {**REF, **over}; llm = name.startswith("llm__")
        env = ["-e", "KAFKA=", "-e", f"BATCH={LLM_SEEDS if llm else SEEDS}", "-e", "TIME_SCALE=0", "-e", "MODE=sync", "-e", "LLM_EXTRA=0",
               "-e", f"LLM_AGENTS={'A04,A05,A06,A11' if llm else 'none'}", "-e", "VILLAGEOIS_FILE=/nonexistent", "-e", f"RUNS_DIR=/data/etude/{name}"] + [x for k, v in cfg.items() for x in ("-e", f"{k}={v}")]
        print("lot :", name, flush=True)
        subprocess.run(["docker", "compose", "run", "--rm", "--no-deps", *env, "sim"], check=True, env={**os.environ, "MSYS_NO_PATHCONV": "1"})

def load(name):
    """Lit les runs d'un lot : configuration, bilan final et liste des victimes de chaque run."""
    out = []
    for f in sorted(glob.glob(f"{OUT}/{name}/*.jsonl")):
        start = end = None; victims = set()
        for l in open(f, encoding="utf-8"):
            e = json.loads(l)
            if e["type"] == "run.start": start = e["data"]
            elif e["type"] == "run.end": end = e["data"]
            elif e["type"] == "agent.victim": victims.add(e["agent"])
        if start and end: out.append((start, end, victims))
    return out

def ms(v, fmt="{:.1f}"):
    """Formate « moyenne ± écart-type » d'une liste de valeurs (les valeurs manquantes sont ignorées)."""
    v = [x for x in v if x is not None]
    if not v: return "—"
    return (fmt + " ± " + fmt).format(statistics.mean(v), statistics.stdev(v)) if len(v) > 1 else fmt.format(v[0])

def pct(a, b):
    """Formate une part en pourcentage (tiret si le total est nul)."""
    return f"{100 * a / b:.0f} %" if b else "—"

def run_row(name, runs):
    """Une ligne du tableau de résultats pour un lot : refuge, étage, victimes, maisons sinistrées, départ, contexte commun, pont, temps dans l'eau."""
    n = [len(s["agents"]) for s, _, _ in runs]; i = [e["indicators"] for _, e, _ in runs]
    return (f"| {name} | {len(runs)} | {ms([x['safe'] / k * 100 for x, k in zip(i, n)], '{:.0f}')} | {ms([x['sheltered'] / k * 100 for x, k in zip(i, n)], '{:.0f}')} "
            f"| {ms([x.get('victims', 0) for x in i])} | {ms([x.get('damage', {}).get('sinistree', 0) for x in i])} | {ms([x['depart_delay_avg'] for x in i])} "
            f"| {ms([x['common_context_avg'] * 100 for x in i], '{:.0f}')} | {ms([x['exact_bridge'] * 100 for x in i], '{:.0f}')} | {ms([x['wet_avg_min'] for x in i])} |")

HEAD = ("| configuration | runs | à l'abri au refuge (%) | à l'étage chez soi (%) | victimes | maisons sinistrées | départ moyen (min après 09:00) "
        "| contexte commun moyen (%) | lecture juste du pont (%) | min dans l'eau |\n|---|---|---|---|---|---|---|---|---|---|")

def behaviours(names):
    """Une ligne par habitant et par run : traits du profil (run.start) -> ce qui lui est arrivé (run.end)."""
    rows = []
    for name in names:
        for s, e, victims in load(name):
            fin = {a["id"]: a for a in e["agents"]}
            for a in s["agents"]:
                f = fin[a["id"]]
                rows.append({**a, "out": "victime" if a["id"] in victims else f["state"], "delay": None if f["t_depart"] is None else f["t_depart"] - 540, "wet": f["wet"]})
    return rows

def group(rows, label, key):
    """Tableau des comportements selon un trait de profil (part partie, départ, refuge, étage, victimes, temps dans l'eau)."""
    print(f"\n**{label}**\n\n| valeur | habitants-runs | part partie | départ moyen (min) | au refuge | à l'étage | victimes | min dans l'eau |\n|---|---|---|---|---|---|---|---|")
    for v in sorted({key(r) for r in rows}, key=str):
        g = [r for r in rows if key(r) == v]; d = [r["delay"] for r in g if r["delay"] is not None]
        print(f"| {v} | {len(g)} | {pct(len(d), len(g))} | {statistics.mean(d):.1f} | {pct(sum(r['out'] == 'arrived' for r in g), len(g))} "
              f"| {pct(sum(r['out'] == 'sheltered' for r in g), len(g))} | {sum(r['out'] == 'victime' for r in g)} | {statistics.mean(r['wet'] for r in g):.1f} |" if d else f"| {v} | {len(g)} | 0 % | — | — | — | — | — |")

def rapport():
    """Écrit les tableaux Markdown de l'étude : crue × heure de l'alerte, un paramètre à la fois, comportements par profil, puis règles / LLM."""
    print("## 1. Crue x heure de l'alerte d'évacuation\n\nRéférence : pont fermé à 09:20, rumeur à 09:20, réseau OK, 100 habitants, 100 % règles, 5 graines (moyenne ± écart-type).\n")
    print(HEAD)
    for name in GRID:
        if name.startswith("crue_"): print(run_row(name.replace("__", " · "), load(name)))
    print("\n## 2. Un paramètre à la fois\n\nAutour de la référence : crue rapide, alerte à 09:05.\n")
    print(HEAD); print(run_row("référence (crue rapide, alerte 09:05)", load("crue_rapide__alerte_09h05")))
    for name in GRID:
        if not name.startswith(("crue_", "regles__", "llm__")): print(run_row(name, load(name)))
    mid = [n for n in GRID if n.startswith("crue_rapide__")]
    rows = behaviours(mid)
    print(f"\n## 3. Comportements par profil\n\nCrue rapide, toutes heures d'alerte confondues : {len(rows)} habitants-runs. "
          "« part partie » = a quitté la maison ; un habitant parti peut finir à l'étage s'il n'a plus de chemin sûr.")
    group(rows, "Seuil de risque pour partir (threshold)", lambda r: "a. < 45" if r["threshold"] < 45 else "b. 45-54" if r["threshold"] < 55 else "c. 55-64" if r["threshold"] < 65 else "d. >= 65")
    group(rows, "Temps de préparation (prep, min)", lambda r: r["prep"])
    group(rows, "Confirmations demandées (needs_conf)", lambda r: r["needs_conf"])
    group(rows, "Ne peut pas prendre d'escaliers (no_stairs)", lambda r: r["no_stairs"])
    group(rows, "Personnes à charge", lambda r: "oui" if r["dependants"] else "non")
    group(rows, "Écoute la radio", lambda r: "radio" in r["canaux"])
    group(rows, "Vérifie auprès de la mairie (verifier)", lambda r: r["verifier"])
    group(rows, "Mobilité (mob)", lambda r: "lente (< 0,8)" if r["mob"] < .8 else "normale")
    compare()

def compare():
    """Tableau règles / LLM, avec le détail des 4 habitants LLM (départ, arrivée, croyance sur le pont, relais de la rumeur) et le coût des runs LLM."""
    names = [n for n in GRID if n.startswith(("regles__", "llm__"))]
    print("\n## 4. Règles / LLM\n\nCrue lente, alerte 09:10. Dans les runs « llm », A04 et A05 pensent avec le grand modèle, A06 et A11 avec le compact ; "
          "les 96 autres habitants suivent leurs règles.\n")
    print(HEAD)
    for n in names: print(run_row(n, load(n)))
    print("\n**Les 4 habitants concernés** (moyenne sur les runs)\n\n| configuration | habitant | départ (min après 09:00) | au refuge | croit le pont fermé à un moment | relaie la rumeur |\n|---|---|---|---|---|---|")
    for n in names:
        runs = glob.glob(f"{OUT}/{n}/*.jsonl")
        for aid in ("A04", "A05", "A06", "A11"):
            dep, arr, closed, relay = [], 0, 0, 0
            for f in runs:
                rumor_ids, c, r = set(), False, False
                for l in open(f, encoding="utf-8"):
                    e = json.loads(l); d = e["data"]
                    if e["type"] == "rumor": rumor_ids.update(d.get("msg_ids", []))
                    if e["agent"] != aid: continue
                    if e["type"] == "agent.depart": dep.append(e["t_sim"] - 540)
                    if e["type"] == "agent.arrive": arr += 1
                    if e["type"] == "agent.belief" and d.get("bridge") == "ferme": c = True
                    if e["type"] == "agent.say" and (d.get("parent") in rumor_ids or d.get("origin") == "anonyme"): r = True
                closed += c; relay += r
            print(f"| {n} | {aid} | {statistics.mean(dep):.1f} | {arr}/{len(runs)} | {closed}/{len(runs)} | {relay}/{len(runs)} |" if dep else f"| {n} | {aid} | — | {arr}/{len(runs)} | {closed}/{len(runs)} | {relay}/{len(runs)} |")
    llm = [e for n in names if n.startswith("llm__") for _, e, _ in load(n)]
    if llm:
        inc = {}
        for e in llm:
            for k, v in e.get("incidents_by_kind", {}).items(): inc[k] = inc.get(k, 0) + v
        print(f"\nCoût des runs LLM : {statistics.mean(e['calls_total'] for e in llm):.0f} appels par run, latence moyenne "
              f"{statistics.mean(e['avg_latency_ms'] for e in llm) / 1000:.0f} s, incidents : {inc}")

PRESQUE = {"ref": "09:05", "alerte_1min_plus_tard": "09:06"}         # 5. situations presque identiques (rapport, section 6.6)
PRESQUE_SEEDS = 20

def lire_presque(dossier):
    """Les runs terminés d'un dossier de l'étude « presque identique » : graine, indicateurs finaux, victimes, exposés,
    devenir de chaque habitant, agents LLM et incidents."""
    out = []
    for f in sorted(glob.glob(f"{dossier}/*.jsonl")):
        s = e = None; vic, exp = set(), set()
        for l in open(f, encoding="utf-8"):
            ev = json.loads(l); t = ev["type"]
            if t == "run.start": s = ev["data"]
            elif t == "run.end": e = ev["data"]
            elif t == "agent.victim": vic.add(ev["agent"])
            elif t == "agent.distress": exp.add(ev["agent"])
        if s and e: out.append({"fichier": f, "seed": s["seed"], "i": e["indicators"], "vic": vic, "exp": exp, "llm": set(e.get("llm_agents", [])),
                                "inc": e.get("incidents_by_kind", {}), "fin": {a["id"]: "victime" if a["id"] in vic else a["state"] for a in e["agents"]}})
    return out

def mm(v):
    """Formate « moyenne ± écart-type (min à max) »."""
    return f"{statistics.mean(v):.1f} ± {statistics.stdev(v):.1f} ({min(v)} à {max(v)})" if len(v) > 1 else str(v[0])

def tableau_presque(series):
    """Tableau Markdown des séries : au refuge, à l'abri ailleurs, victimes, exposés, départ moyen."""
    print("| mesure | " + " | ".join(series) + " |\n|---|" + "---|" * len(series))
    for lab, f in (("au refuge", lambda r: r["i"]["safe"]), ("à l'abri ailleurs", lambda r: r["i"]["sheltered"]), ("victimes", lambda r: len(r["vic"])),
                   ("exposés à l'eau", lambda r: len(r["exp"])), ("départ moyen (min après 09:00)", lambda r: r["i"]["depart_delay_avg"])):
        print(f"| {lab} | " + " | ".join(mm([f(r) for r in v]) for v in series.values()) + " |")

def changements(a, b):
    """Nombre d'habitants dont le devenir final (au refuge, à l'abri, victime…) diffère entre deux runs."""
    return sum(a["fin"][k] != b["fin"].get(k) for k in a["fin"])

def presque_llm():
    """La même étude avec 20 agents LLM (A04, A05, A06, A11 et 16 voisins) : la même graine rejouée 4 fois (seul le LLM
    varie), 5 graines avec l'alerte à 09:05, puis les mêmes avec l'alerte à 09:06. Environ 6 à 12 min par run sur GPU."""
    out = "data/etude_presque_llm"
    base = {**REF, "REGLES_EAU": "realiste"}
    commun = ["-e", "KAFKA=", "-e", "TIME_SCALE=0", "-e", "MODE=sync", "-e", "LLM_AGENTS=A04,A05,A06,A11", "-e", "LLM_EXTRA=16", "-e", "LLM_BACKENDS=local",
              "-e", "MEMOIRE=ram", "-e", "VILLAGEOIS_FILE=/nonexistent"]
    def lancer(nom, seed, batch, maj):
        """Lance un lot de runs LLM dans le conteneur sim."""
        env = [*commun, "-e", f"BATCH={batch}", "-e", f"SEED={seed}", "-e", f"RUNS_DIR=/{out}/{nom}"] + [x for k, v in {**base, "UPDATE_AT": maj}.items() for x in ("-e", f"{k}={v}")]
        subprocess.run(["docker", "compose", "run", "--rm", "--no-deps", *env, "sim"], check=True, env={**os.environ, "MSYS_NO_PATHCONV": "1"})
    while len(lire_presque(f"{out}/meme_graine")) < 4: lancer("meme_graine", 1, 1, "09:05")
    if not lire_presque(f"{out}/ref"): lancer("ref", 2, 4, "09:05")
    if not lire_presque(f"{out}/alerte_1min_plus_tard"): lancer("alerte_1min_plus_tard", 1, 5, "09:06")
    meme = lire_presque(f"{out}/meme_graine")
    ref = {r["seed"]: r for r in lire_presque(f"{out}/ref")}; ref[1] = meme[0]
    tard = {r["seed"]: r for r in lire_presque(f"{out}/alerte_1min_plus_tard")}
    tableau_presque({"même graine, 4 fois (09:05)": meme, "graines 1 à 5 (09:05)": list(ref.values()), "graines 1 à 5 (09:06)": list(tard.values())})
    paires = [(a, b) for i, a in enumerate(meme) for b in meme[i + 1:]]
    llm = meme[0]["llm"]; varie = [k for k in meme[0]["fin"] if len({r["fin"][k] for r in meme}) > 1]
    print(f"\n**Même graine rejouée** : habitants dont le devenir change entre deux répétitions : {mm([changements(a, b) for a, b in paires])} ; "
          f"sur les 4 répétitions, {len(varie)} habitants n'ont pas toujours le même sort, dont {sum(k in llm for k in varie)} agents LLM "
          f"et {sum(k not in llm for k in varie)} habitants à règles.")
    seeds = sorted(set(ref) & set(tard))
    print(f"\n**Même graine, alerte 1 min plus tard** : moins d'arrivées au refuge dans {sum(tard[s]['i']['safe'] < ref[s]['i']['safe'] for s in seeds)} "
          f"runs sur {len(seeds)} ; habitants dont le devenir change : {mm([changements(ref[s], tard[s]) for s in seeds])}")
    inc = {}
    for r in {r["fichier"]: r for r in [*meme, *ref.values(), *tard.values()]}.values():   # chaque run une seule fois
        for k, v in r["inc"].items(): inc[k] = inc.get(k, 0) + v
    print("\nIncidents LLM (tous les runs) :", inc)

def presque():
    """Mêmes règles, même quartier, mêmes 12 habitants de la fiche : seule la graine change (20 runs), puis les mêmes graines
    avec l'alerte une minute plus tard. Mesure ce qui varie d'un run à l'autre, et ce qu'une minute change, graine par graine."""
    out = "data/etude_presque"
    for name, maj in PRESQUE.items():
        if glob.glob(f"{out}/{name}/*.jsonl"): continue
        cfg = {**REF, "UPDATE_AT": maj, "REGLES_EAU": "realiste"}
        env = ["-e", "KAFKA=", "-e", f"BATCH={PRESQUE_SEEDS}", "-e", "SEED=1", "-e", "TIME_SCALE=0", "-e", "MODE=sync", "-e", "LLM_EXTRA=0", "-e", "LLM_AGENTS=none",
               "-e", "MEMOIRE=ram", "-e", "VILLAGEOIS_FILE=/nonexistent", "-e", f"RUNS_DIR=/{out}/{name}"] + [x for k, v in cfg.items() for x in ("-e", f"{k}={v}")]
        subprocess.run(["docker", "compose", "run", "--rm", "--no-deps", *env, "sim"], check=True, env={**os.environ, "MSYS_NO_PATHCONV": "1"})
    runs = {name: {r["seed"]: r for r in lire_presque(f"{out}/{name}")} for name in PRESQUE}
    tableau_presque({n: list(runs[n].values()) for n in PRESQUE})
    ref = runs["ref"]
    print("\n**Le même habitant de la fiche, selon la graine** (ref) : arrivées au refuge sur", len(ref), "runs")
    print(", ".join(f"{a} {sum(r['fin'].get(a) == 'arrived' for r in ref.values())}" for a in sorted({a for r in ref.values() for a in r["fin"] if a[1:].isdigit() and int(a[1:]) <= 12})))
    a, b = ref, runs["alerte_1min_plus_tard"]; seeds = sorted(set(a) & set(b))
    if seeds:
        chg = [sum(a[s]["fin"][k] != b[s]["fin"].get(k) for k in a[s]["fin"]) for s in seeds]
        moins = sum(b[s]["i"]["safe"] < a[s]["i"]["safe"] for s in seeds)
        print(f"\n**Même graine, alerte 1 min plus tard** : moins d'arrivées au refuge dans {moins} runs sur {len(seeds)} ; "
              f"habitants dont le devenir change : {mm(chg)}")

CONTROLE = {**REF, "CRUE": "lente", "UPDATE_AT": "09:10", "RUMOR_AT": "09:03", "REGLES_EAU": "strict"}   # 6. règles / LLM contrôlé
CONTROLE_SEEDS = 10
CONTROLE_OUT = "data/etude_controle"
# contrôle de la comparaison : les 20 mêmes habitants restent en règles, mais des règles plus réactives (dose croissante)
REGLES_RAPIDES = {"regles_sans_confirmation": {"needs_conf": 0, "local_obs": False},
                  "regles_rapides": {"needs_conf": 0, "local_obs": False, "threshold": 20},
                  "regles_immediates": {"needs_conf": 0, "local_obs": False, "threshold": 0}}

def extra_ids(cfg, k=16):
    """Les k habitants générés qui ont un LLM dans le bras « LLM » (même calcul que profiles.extra_llm_ids : répartis régulièrement)."""
    gen = int(cfg["N_AGENTS"]) - 12
    return [f"A{12 + int(i * gen / min(k, gen)) + 1:02d}" for i in range(min(k, gen))]

def lire_controle(dossier):
    """Les runs d'un bras de l'étude contrôlée : graine -> indicateurs, victimes, devenir et départ de chaque habitant,
    croyance « pont fermé », relais de la rumeur, agents LLM, coût."""
    out = {}
    for f in sorted(glob.glob(f"{dossier}/*.jsonl")):
        s = e = None; vic, dep, ferme, relais, rumeur = set(), {}, set(), set(), set()
        for l in open(f, encoding="utf-8"):
            ev = json.loads(l); t = ev["type"]; d = ev.get("data") or {}; a = ev.get("agent")
            if t == "run.start": s = d; familles = d.get("families", {})
            elif t == "run.end": e = d
            elif t == "agent.victim": vic.add(a)
            elif t == "agent.depart": dep.setdefault(a, ev["t_sim"] - 540)
            elif t == "rumor": rumeur.update(d.get("msg_ids", []))
            elif t == "agent.belief" and d.get("bridge") == "ferme": ferme.add(a)
            elif t == "agent.say" and (d.get("parent") in rumeur or d.get("origin") == "anonyme"): relais.add(a)
        if s and e: out[s["seed"]] = {"seed": s["seed"], "familles": familles, "i": e["indicators"], "vic": vic, "dep": dep, "ferme": ferme, "relais": relais, "llm": set(e.get("llm_agents", [])),
                                      "fin": {x["id"]: "victime" if x["id"] in vic else x["state"] for x in e["agents"]},
                                      "appels": e.get("calls_total", 0), "latence": e.get("avg_latency_ms", 0), "inc": e.get("incidents_by_kind", {})}
    return out

def test_apparie(a, b):
    """Test exact des signes, apparié (permutation des 2^n échanges a <-> b) : p bilatéral de l'écart moyen b - a."""
    d = [y - x for x, y in zip(a, b)]; n = len(d); obs = abs(sum(d))
    if n == 0 or not any(d): return 1.0
    return sum(abs(sum(v if (m >> i) & 1 else -v for i, v in enumerate(d))) >= obs - 1e-9 for m in range(2 ** n)) / 2 ** n

T975 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228, 11: 2.201, 12: 2.179,
        13: 2.160, 14: 2.145, 15: 2.131, 16: 2.120, 17: 2.110, 18: 2.101, 19: 2.093, 20: 2.086}   # quantile 97,5 % de Student, par degré de liberté

def ic95(d):
    """« +m [bas ; haut] » : moyenne des écarts appariés et son intervalle de confiance à 95 % (loi de Student, n − 1 degrés de liberté)."""
    m = statistics.mean(d)
    if len(d) < 2: return f"{m:+.2f}"
    h = T975.get(len(d) - 1, 1.96) * statistics.stdev(d) / len(d) ** .5
    return f"{m:+.2f} [{m - h:+.2f} ; {m + h:+.2f}]"

def holm(ps):
    """Correction de Holm-Bonferroni : [(p, p corrigé)] dans l'ordre reçu ; contrôle le risque de déclarer à tort au moins un effet."""
    ordre = sorted(range(len(ps)), key=lambda i: ps[i]); corr = [0.0] * len(ps); mx = 0.0
    for rang, i in enumerate(ordre):
        mx = max(mx, min(1.0, (len(ps) - rang) * ps[i])); corr[i] = mx
    return list(zip(ps, corr))

def controle():
    """Comparaison contrôlée règles / LLM : mêmes graines (1 à 10), même scénario, même population. Les 20 mêmes habitants
    (A04, A05, A06, A11 et 16 voisins) pensent avec un LLM (Ollama local, qwen2.5 7b / 0.5b, sans supervision) ou suivent
    leurs règles ; les 80 autres suivent toujours leurs règles. Seul le « cerveau » des 20 change. Environ 10 min par run LLM sur GPU."""
    commun = ["-e", "KAFKA=", "-e", "TIME_SCALE=0", "-e", "MODE=sync", "-e", "MEMOIRE=ram", "-e", "SEED=1",
              "-e", "LLM_BACKENDS=local", "-e", "LLM_SUPERVISEUR=", "-e", "LLM_REPARTITION=", "-e", "NARRATEUR=0", "-e", "LLM_PARALLEL=3"] + [x for k, v in CONTROLE.items() for x in ("-e", f"{k}={v}")]
    regles = ["-e", "LLM_AGENTS=none", "-e", "LLM_EXTRA=0"]
    sans = ["-e", "VILLAGEOIS_FILE=/nonexistent"]
    bras = {"regles": [*regles, *sans], "llm": ["-e", "LLM_AGENTS=A04,A05,A06,A11", "-e", "LLM_EXTRA=16", *sans]}
    cible_ids = ["A04", "A05", "A06", "A11", *extra_ids(CONTROLE)]
    for nom, profil in REGLES_RAPIDES.items():                   # contrôle : les 20 mêmes habitants, en règles plus réactives
        os.makedirs(CONTROLE_OUT, exist_ok=True)
        with open(f"{CONTROLE_OUT}/{nom}.json", "w", encoding="utf-8") as f: json.dump({"profiles": {x: profil for x in cible_ids}}, f)
        bras[nom] = [*regles, "-e", f"VILLAGEOIS_FILE=/{CONTROLE_OUT}/{nom}.json"]
    if len(sys.argv) > 2 and sys.argv[2] == "run":
        for nom, env in bras.items():
            fait = lire_controle(f"{CONTROLE_OUT}/{nom}")
            for seed in range(1, CONTROLE_SEEDS + 1):
                if seed in fait: continue
                print(f"bras {nom}, graine {seed}", flush=True)
                subprocess.run(["docker", "compose", "run", "--rm", "--no-deps", *commun, *env, "-e", "BATCH=1", "-e", f"SEED={seed}",
                                "-e", f"RUNS_DIR=/{CONTROLE_OUT}/{nom}", "sim"], check=True, env={**os.environ, "MSYS_NO_PATHCONV": "1"})
    R, L = lire_controle(f"{CONTROLE_OUT}/regles"), lire_controle(f"{CONTROLE_OUT}/llm")
    seeds = sorted(set(R) & set(L))
    if not seeds: print("aucune graine jouée dans les deux bras"); return
    cible = sorted(set().union(*(L[s]["llm"] for s in seeds)), key=lambda x: int(x[1:]))
    foyer = {s: {m for ms in L[s]["familles"].values() if set(ms) & L[s]["llm"] for m in ms} - L[s]["llm"] for s in seeds}   # vivent avec un agent LLM
    au_refuge = lambda r, ids: sum(r["fin"].get(x) == "arrived" for x in ids)
    autres = lambda r: [k for k in r["fin"] if k not in cible]
    print(f"## Règles / LLM, comparaison contrôlée ({len(seeds)} graines appariées)\n\n"
          f"Crue lente, alerte 09:10, rumeur 09:03, 100 habitants, règle de l'eau `strict`, mode sync. Bras « LLM » : {len(cible)} habitants "
          f"({', '.join(cible)}) pensent avec `qwen2.5` 7b (un sur deux) ou 0.5b, Ollama local, sans supervision ; bras « règles » : les mêmes suivent leurs règles. "
          "Écart : moyenne des écarts par graine (LLM − règles), avec son intervalle de confiance à 95 % (loi de Student, appariée). "
          "p : test exact des signes apparié (permutation sur les graines) ; p Holm : corrigé pour les tests multiples du tableau.\n")
    MESURES = [("**toute la population** : au refuge (/100)", lambda r: r["i"]["safe"], "{:.1f}"),
               ("à l'abri hors refuge", lambda r: r["i"]["sheltered"], "{:.1f}"),
               ("victimes", lambda r: len(r["vic"]), "{:.2f}"),
               ("exposés à l'eau", lambda r: r["i"].get("exposed", 0), "{:.1f}"),
               ("départ moyen (min après 09:00)", lambda r: r["i"]["depart_delay_avg"], "{:.1f}"),
               ("contexte commun moyen", lambda r: r["i"]["common_context_avg"], "{:.3f}"),
               (f"**les {len(cible)} habitants concernés** : au refuge", lambda r: au_refuge(r, cible), "{:.1f}"),
               ("partis avant la fin", lambda r: sum(x in r["dep"] for x in cible), "{:.1f}"),
               ("départ moyen des partis (min)", lambda r: statistics.mean([r["dep"][x] for x in cible if x in r["dep"]] or [60]), "{:.1f}"),
               ("ont cru le pont fermé", lambda r: sum(x in r["ferme"] for x in cible), "{:.1f}"),
               ("ont relayé la rumeur", lambda r: sum(x in r["relais"] for x in cible), "{:.1f}"),
               ("victimes", lambda r: sum(x in r["vic"] for x in cible), "{:.2f}"),
               ("**les 80 autres** : au refuge", lambda r: au_refuge(r, autres(r)), "{:.1f}"),
               ("dont ceux qui vivent avec un agent LLM", lambda r: au_refuge(r, foyer[r["seed"]]), "{:.1f}"),
               ("dont ceux sans lien de foyer", lambda r: au_refuge(r, [k for k in autres(r) if k not in foyer[r["seed"]]]), "{:.1f}")]
    lignes = [(lab, [f(R[s]) for s in seeds], [f(L[s]) for s in seeds], fmt) for lab, f, fmt in MESURES]
    ps = holm([test_apparie(a, b) for _, a, b, _ in lignes])
    print("| mesure (moyenne par run) | règles | LLM | écart [IC 95 %] | graines LLM > / < règles | p | p Holm |\n|---|---|---|---|---|---|---|")
    for (lab, a, b, fmt), (p, ph) in zip(lignes, ps):
        print(f"| {lab} | {fmt.format(statistics.mean(a))} | {fmt.format(statistics.mean(b))} | {ic95([y - x for x, y in zip(a, b)])} | "
              f"{sum(y > x for x, y in zip(a, b))} / {sum(y < x for x, y in zip(a, b))} | {p:.3f} | {ph:.3f} |")
    print(f"\n(en moyenne {statistics.mean(len(foyer[s]) for s in seeds):.0f} des 80 vivent avec un agent LLM)")
    chg = [sum(R[s]["fin"].get(x) != L[s]["fin"].get(x) for x in R[s]["fin"]) for s in seeds]
    chg_autres = [sum(R[s]["fin"].get(x) != L[s]["fin"].get(x) for x in R[s]["fin"] if x not in cible) for s in seeds]
    print(f"\nHabitants dont le devenir final change entre les deux bras (même graine) : {mm(chg)}, dont {mm(chg_autres)} parmi les 80 qui suivent "
          "toujours leurs règles (effet indirect des 20 LLM : messages, places prises dans les refuges).")
    inc = {}
    for s in seeds:
        for k, v in L[s]["inc"].items(): inc[k] = inc.get(k, 0) + v
    print(f"\nCoût du bras LLM : {statistics.mean(L[s]['appels'] for s in seeds):.0f} appels par run, latence moyenne "
          f"{statistics.mean(L[s]['latence'] for s in seeds) / 1000:.1f} s ; incidents (tous les runs) : {inc}")
    rapides = {nom: lire_controle(f"{CONTROLE_OUT}/{nom}") for nom in REGLES_RAPIDES}
    rapides = {nom: b for nom, b in rapides.items() if set(seeds) <= set(b)}
    if not rapides: return
    print("\n### Contrôle : des règles aussi rapides que le LLM ?\n\nLes 20 mêmes habitants restent en règles, mais plus réactives : "
          "`regles_sans_confirmation` (aucune confirmation ni observation locale exigée), `regles_rapides` (et seuil de risque à 20), "
          "`regles_immediates` (seuil 0 : départ dès la première évaluation). Les 80 autres ne changent pas.\n")
    tous = {"regles": R, **rapides, "llm": L}
    COURT = [("au refuge (/100)", lambda r: r["i"]["safe"]), ("départ moyen des 20 (min)", MESURES[8][1]),
             ("les 20 : au refuge", MESURES[6][1]), ("les 80 autres : au refuge", MESURES[12][1]), ("victimes", MESURES[2][1])]
    print("| bras | " + " | ".join(lab for lab, _ in COURT) + " | LLM − bras, au refuge [IC 95 %] | p | LLM − bras, les 80 autres [IC 95 %] | p |\n|---|" + "---|" * (len(COURT) + 4))
    for nom, b in tous.items():
        cols = " | ".join(f"{statistics.mean(f(b[s]) for s in seeds):.1f}" for _, f in COURT)
        if nom == "llm": print(f"| **{nom}** | {cols} | | | | |"); continue
        d1 = [L[s]["i"]["safe"] - b[s]["i"]["safe"] for s in seeds]; d2 = [MESURES[12][1](L[s]) - MESURES[12][1](b[s]) for s in seeds]
        print(f"| {nom} | {cols} | {ic95(d1)} | {test_apparie([0] * len(d1), d1):.3f} | {ic95(d2)} | {test_apparie([0] * len(d2), d2):.3f} |")

if __name__ == "__main__":
    if sys.argv[1:2] == ["controle"]: controle(); sys.exit()
    if sys.argv[1:] == ["compare"]: compare(); sys.exit()
    {"run": run, "rapport": rapport, "presque": presque, "presque_llm": presque_llm}[sys.argv[1] if len(sys.argv) > 1 else "rapport"]()
