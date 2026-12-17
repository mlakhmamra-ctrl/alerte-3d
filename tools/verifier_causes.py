"""Vérifie POURQUOI un habitant a décidé ainsi, en changeant une seule chose à la fois (contrefactuels).
Complète expliquer_scene.py : lui montre les raisons, ici on teste si elles sont vraiment la cause.

    python tools/verifier_causes.py regles     # Yassine (A02) : rejoue la même simulation avec un profil modifié
    python tools/verifier_causes.py llm        # Adam (A06) : renvoie son prompt enregistré, modifié, à qwen2.5:7b (Ollama local)
    options : --essais 5 (llm : essais par variante, graines 1 à 5)
    autre enregistrement (fait avec SCENE) : llm --run data/runs/<run>.jsonl --agent A05 --heures 09:05,09:06
    --heures toutes : toutes ses décisions ; --json fichier.json : enregistre les résultats (rejouer_3d.py --tests les affiche)"""
import argparse, collections, glob, json, os, re, subprocess, sys, tempfile

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SIM = os.path.join(RACINE, "sim")
RUN_LLM = os.path.join(RACINE, "data", "runs", "scene_rumeur.jsonl")
REGLAGES = {"KAFKA": "", "BATCH": "1", "TIME_SCALE": "0", "MODE": "sync", "LLM_AGENTS": "none", "MEMOIRE": "ram", "RAG_MODE": "lexical",
            "VILLAGEOIS_FILE": "/nonexistent", "MONDE": "etendu", "WORLD_SCALE": "1", "SCENARIO": "pont_ferme", "CRUE": "rapide",
            "UPDATE_AT": "09:05", "RUMOR_AT": "09:20", "N_AGENTS": "100", "SEED": "1", "PANNE_RESEAU": "none", "SCENE": "A02",
            "PYTHONIOENCODING": "utf-8", "PYTHONHASHSEED": "0"}
PROFILS = {"réel (seuil 65, 2 conf., 4 min)": {}, "seuil 64": {"threshold": 64}, "1 confirmation": {"needs_conf": 1},
           "seuil 64 + 1 confirmation": {"threshold": 64, "needs_conf": 1}, "confiance mairie 4/5": {"trust_off": 4},
           "préparation 3 min": {"prep": 3}, "préparation 2 min": {"prep": 2}, "préparation 1 min": {"prep": 1}}
# lance sim/main.py en modifiant seulement le profil de A02, sans toucher aux fichiers du projet
LANCEUR = ("import sys, json, runpy; sys.path.insert(0, '.'); import profiles; base = profiles.apply_overrides; x = json.loads(sys.argv.pop(1)); "
           "profiles.apply_overrides = lambda p, c: base(base(p, c), {'A02': x}); runpy.run_path('main.py', run_name='__main__')")
SUIVIS = {"agent.prepare": "se prépare", "agent.depart": "part", "agent.reroute": "change de chemin", "agent.arrive": "ARRIVE AU REFUGE",
          "agent.shelter": "s'abrite", "agent.blocked": "bloqué", "agent.victim": "victime"}

def hms(t):
    """Minutes depuis minuit → « 09:20:30 »."""
    s = round(t * 60); return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}"

def regles():
    """Test des causes pour un habitant à règles (A02) : relance le run en changeant un seul trait de son profil et affiche ce qu'il fait à chaque fois."""
    for nom, x in PROFILS.items():
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run([sys.executable, "-c", LANCEUR, json.dumps(x)], cwd=SIM, env={**os.environ, **REGLAGES, "RUNS_DIR": d},
                               capture_output=True, text=True, encoding="utf-8")
            if r.returncode: sys.exit(r.stderr[-1500:])
            with open(glob.glob(os.path.join(d, "*.jsonl"))[0], encoding="utf-8") as f: evs = [json.loads(l) for l in f]
        suite = [f"{hms(e['t_sim'])} {SUIVIS[e['type']]}" + (f" ({e['data']['reason']})" if e["data"].get("reason") else "")
                 for e in evs if e.get("agent") == "A02" and e["type"] in SUIVIS]
        print(f"{nom:<32} " + " → ".join(suite), flush=True)

def sans_2019(s, u):
    """Variante du prompt : retire le souvenir de la crue (fictive) de 2019."""
    return s.replace(" A déjà vécu une crue ; se souvient d'une rue inondée tôt.", ""), "\n".join(l for l in u.split("\n") if "2019" not in l)
def sans_rumeur(s, u):                                       # le message anonyme, et le souvenir que le RAG en retrouve
    """Variante du prompt : retire le message anonyme et ce que le RAG en retrouve."""
    return s, "\n".join(l for l in u.split("\n") if "un message anonyme sans source" not in l)
def sans_echos(textes):
    """Retire les messages (et les souvenirs) dont le texte avait déjà été envoyé par l'habitant lui-même."""
    return lambda s, u: (s, "\n".join(l for l in u.split("\n") if not (l.startswith("- ") and any(f"« {t} »" in l for t in textes))))
def sans_eau(s, u):
    """Variante du prompt : l'habitant ne voit pas d'eau près de chez lui."""
    return s, re.sub(r"Observation : .*", "Observation : pas d'eau visible près de toi.", u, count=1)
def sans_mairie(s, u):
    """Variante du prompt : retire les messages de la mairie."""
    return s, "\n".join(l for l in u.split("\n") if not (l.startswith("- ") and ("la mairie (bulletin officiel)" in l or "« Mairie," in l)))
def sans_docs(s, u):
    """Variante du prompt : retire les documents retrouvés par le RAG."""
    return s, chr(10).join(x for x in u.split(chr(10)) if not x.startswith("- ["))
def libelles(s, u):
    """Variante du prompt : les actions sont mieux décrites (préparer, partir, changer d'itinéraire seulement en route)."""
    return s, u.replace("preparer_depart, partir, changer_itineraire,", "preparer_depart (faire ton sac chez toi, puis partir), "
                        "partir (quitter ton domicile maintenant), changer_itineraire (seulement si tu es déjà en route),")
PROMPTS = {"prompt original": lambda s, u: (s, u), "sans la crue de 2019": sans_2019, "sans la rumeur anonyme": sans_rumeur,
           "sans l'eau qu'il voit": sans_eau, "libellés d'actions précisés": libelles,
           "sans messages de la mairie": sans_mairie, "sans les documents du RAG": sans_docs}

def moments(th, heures):
    """Décisions à ces heures (HH:MM ou HH:MM:SS) pour lesquelles le prompt envoyé au LLM a été enregistré."""
    avec = [e for e in th if (e["data"].get("scene") or {}).get("llm")]
    if heures == ["toutes"]: return avec
    out = []
    for h in (x.strip() for x in heures):
        h = h if h.count(":") == 2 else h + ":00"
        e = next((e for e in avec if hms(e["t_sim"]) == h), None)
        if e is None: sys.exit(f"pas de prompt LLM enregistré à {h}. Heures possibles : " + (", ".join(hms(e["t_sim"]) for e in avec) or "aucune"))
        out.append(e)
    return out

def demander(httpx, url, corps, tentatives=4):
    """Appelle Ollama. Sans réponse au bout de 60 s, refait le même appel (même prompt, même graine) : une panne n'est pas un résultat."""
    for k in range(1, tentatives + 1):
        try: return httpx.post(url, timeout=60, json=corps)
        except httpx.TimeoutException:
            print(f"  Ollama n'a pas répondu (graine {corps['options']['seed']}, tentative {k}/{tentatives})", flush=True)
            if k == tentatives: raise

def llm(essais, run, agent, heures, sortie=None):
    """Test des causes pour un agent LLM : reconstruit le prompt de chaque décision choisie, l'envoie plusieurs fois au LLM tel quel et avec chaque variante, puis compte les actions et croyances obtenues."""
    import httpx
    sys.path.insert(0, SIM)
    from agents import Agent
    from suivi import echo
    url = os.getenv("OLLAMA_LOCAL", "http://localhost:11434")
    with open(run or RUN_LLM, encoding="utf-8") as f: evs = [json.loads(l) for l in f]
    th = [e for e in evs if e.get("agent") == agent and e["type"] == "agent.think"]
    say = {e["data"]["msg_id"]: e for e in evs if e["type"] == "agent.say"}
    bilan = {"run": evs[0]["run_id"], "agent": agent, "modele": "qwen2.5:7b", "essais": essais, "temperature": .7, "moments": {}}
    for e in moments(th, heures):
        p = e["data"]["scene"]["llm"]; print(f"\n== {agent}, {hms(e['t_sim'])}, {essais} essai(s) par variante ; choix dans la simulation : {e['data']['action']} ==")
        echos = {say[m]["data"]["text"] for m in say if say[m]["t_sim"] <= e["t_sim"] and agent in say[m]["data"]["to"] and echo(say, m, agent)}
        for nom, f in {**PROMPTS, "sans ses échos": sans_echos(echos)}.items():
            s, u = f(p["systeme"], p["prompt"])
            if nom != "prompt original" and (s, u) == (p["systeme"], p["prompt"]): 
                print(f"{nom:<28} (absent de ce prompt : rien à tester)"); continue
            actions, ponts, risques = collections.Counter(), collections.Counter(), []
            for graine in range(1, essais + 1):
                r = demander(httpx, f"{url}/api/chat", {
                    "model": "qwen2.5:7b", "stream": False, "keep_alive": "30m", "format": Agent.schema(),
                    "options": {"temperature": .7, "num_predict": 260, "seed": graine},      # température de la simulation
                    "messages": [{"role": "system", "content": s}, {"role": "user", "content": u}]})
                r.raise_for_status()
                try: o = json.loads(r.json()["message"]["content"]); actions[o["action"]] += 1; risques.append(o["risque"]); ponts[o["croyance"]["pont_central"]] += 1
                except (ValueError, KeyError): actions["réponse invalide"] += 1
            print(f"{nom:<28} {dict(actions)}  pont {dict(ponts)}  risques {risques}", flush=True)
            m = bilan["moments"].setdefault(hms(e["t_sim"]), {"choix": e["data"]["action"], "variantes": {}})
            m["variantes"][nom] = {"actions": dict(actions), "pont": dict(ponts), "risques": risques}
            if sortie:                                                   # après chaque variante : rien n'est perdu si on arrête avant la fin
                with open(sortie, "w", encoding="utf-8") as fic: json.dump(bilan, fic, ensure_ascii=False, indent=1)

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Teste les causes d'une décision, une modification à la fois.")
    ap.add_argument("test", choices=["regles", "llm"]); ap.add_argument("--essais", type=int, default=5)
    ap.add_argument("--run"); ap.add_argument("--agent", default="A06"); ap.add_argument("--heures", default="09:04,09:07,09:10,09:12,09:28"); ap.add_argument("--json")
    a = ap.parse_args()
    regles() if a.test == "regles" else llm(a.essais, a.run, a.agent, a.heures.split(","), a.json)
