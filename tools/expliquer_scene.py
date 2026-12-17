"""Explique une scène enregistrée : pour un habitant, chaque décision avec ce qu'il savait, pourquoi il a fait ça,
et pourquoi pas une autre action.

Enregistrer une scène : lancer un run avec SCENE=A04,A06 (ou SCENE=all) dans .env. Chaque agent.think de ces habitants
porte alors un champ « scene » : sa situation avant de décider, ses messages, le calcul des règles (sources du risque,
conditions de départ, actions écartées) et, pour un agent LLM, le prompt exact et la réponse brute du modèle.
Sans SCENE, l'outil marche quand même sur les anciens runs, avec moins de détails (justification, risque, RAG).

    python tools/expliquer_scene.py data/runs/<run>.jsonl A04            # un habitant
    python tools/expliquer_scene.py data/runs/<run>.jsonl A04 A09 -o docs/scene_A04.md
    python tools/expliquer_scene.py data/runs/<run>.jsonl --liste         # habitants du run, et lesquels sont suivis
    options : --tout (aussi les tours où rien ne change), --prompt (prompt LLM complet)"""
import argparse, json, os, sys

ACTION_FR = {"rester": "rester", "preparer_depart": "préparer son départ", "partir": "partir", "changer_itineraire": "changer d'itinéraire",
             "relayer": "relayer un message", "verifier": "vérifier auprès du poste municipal", "corriger": "corriger une erreur"}
DECIDEUR_FR = {"rule": "règles", "big": "LLM (grand modèle)", "small": "LLM (petit modèle)"}
SOURCE_FR = {"officiel": "l'alerte officielle", "messages": "les messages des voisins", "eau_vue": "l'eau qu'il voit", "voisins_partis": "les voisins déjà partis"}
CANAL_FR = {"face_a_face": "de vive voix", "telephone": "téléphone", "groupe": "groupe du quartier", "radio": "radio", "sirene": "sirène", "officiel": "alerte mobile"}
ETAT_FR = {"home": "chez soi", "preparing": "se prépare", "walking": "en route", "blocked": "bloqué(e)", "arrived": "au refuge", "sheltered": "à l'abri", "victim": "victime"}
# actions qui ne font quelque chose que dans certains états (Agent.apply, sim/agents.py)
SANS_EFFET = {"changer_itineraire": (("walking", "blocked"), "seulement en route ou bloqué"),
              "preparer_depart": (("home",), "seulement depuis chez soi"),
              "verifier": (("home", "preparing"), "seulement avant de partir")}
EVTS = {"agent.prepare": "commence à préparer son départ", "agent.depart": "part", "agent.reroute": "change de chemin", "agent.arrive": "arrive au refuge",
        "agent.observe": "observe", "agent.verify": "appelle le poste municipal", "agent.verify_result": "réponse du poste", "agent.blocked": "est bloqué(e)",
        "agent.shelter": "se met à l'abri", "agent.distress": "est en danger", "agent.victim": "devient victime", "agent.say": "écrit", "llm.incident": "incident LLM"}

def hm(t):
    """Minutes depuis minuit → « 09:20 »."""
    t = int(round(t)); return f"{t // 60:02d}:{t % 60:02d}"

def lire(chemin):
    """Lit un run JSONL en liste d'événements."""
    with open(chemin, encoding="utf-8") as f: return [json.loads(l) for l in f if l.strip()]

def profils(evs):
    """Profils des habitants, habitants suivis (SCENE) et événement run.start d'un run."""
    st = next((e for e in evs if e["type"] == "run.start"), None)
    return ({a["id"]: a for a in st["data"]["agents"]} if st else {}), (st["data"].get("scene", []) if st else []), st

def detail_evt(e):
    """Résumé lisible d'un événement d'habitant (départ, changement de chemin, arrivée, observation, message…) pour le récit."""
    d = e["data"]; t = e["type"]
    if t == "agent.depart": return f"vers {d.get('refuge')} par {str(d.get('via', '')).replace('_', ' ')}"
    if t == "agent.reroute": return f"{d.get('reason')} → {d.get('refuge') or 'chez soi'}"
    if t == "agent.arrive": return f"{d.get('refuge')} ({d.get('load')}/{d.get('cap')})"
    if t == "agent.observe": return f"{d.get('what')}" + (f", {int(d['depth'] * 100)} cm" if d.get("depth") else "")
    if t == "agent.say": return f"« {d.get('text', '')[:120]} » ({d.get('kind')}, à {', '.join(d.get('to', []))})"
    if t == "agent.verify_result": return d.get("result", "")
    if t == "llm.incident": return f"{d.get('kind')} — {str(d.get('detail', ''))[:100]} → l'habitant repasse sur ses règles"
    return d.get("reason") or d.get("refuge") or ""

def signature(th):
    """Ce qui rend une décision « nouvelle » : action, décideur, risque, croyances, nombre de messages, état."""
    d = th["data"]; sc = d.get("scene") or {}
    return (d["action"], d["decider"], d.get("risk"), sc.get("n_messages"), sc.get("etat"), sc.get("eau_vue_cm"), (sc.get("regles") or {}).get("action"))

def bloc_regles(rg, choisi, est_llm, ecartees_avant=None):
    """Explique le raisonnement des règles : sources du risque, chaque condition de départ remplie ou non, action choisie et actions écartées avec leur raison."""
    L = []
    src = rg["sources_risque"]
    parts = ", ".join(f"{SOURCE_FR[k]} {v:g}" for k, v in sorted(src.items(), key=lambda x: -x[1]) if v > 0) or "aucune"
    L.append(f"- **Risque perçu par les règles : {rg['risque']}/100.** Sources : {parts}."
             + (f" La plus forte ({SOURCE_FR[rg['source_dominante']]}) compte entière, les autres pour 30 %." if rg.get("source_dominante") else ""))
    L.append("- **Conditions pour partir :**")
    for c in rg["conditions"]:
        v = c["valeur"]; v = ("oui" if v else "non") if isinstance(v, bool) else v
        s = c["seuil"]; s = ("oui" if s else "non") if isinstance(s, bool) else s
        extra = f" (sources : {', '.join(c['sources'])})" if c.get("sources") else ""
        L.append(f"  - {'✅' if c['ok'] else '❌'} {c['test']} : {v} (il faut {s}){extra}")
    if rg.get("refuge"): L.append(f"- Refuge que les règles viseraient : **{rg['refuge']}**, par {str(rg.get('via_prevu') or '?').replace('_', ' ')} (croyance sur le pont : {rg['croyance_pont']}).")
    if est_llm:
        same = rg["action"] == choisi
        L.append(f"- **Contrefactuel : un habitant à règles avec ce profil aurait choisi « {ACTION_FR.get(rg['action'], rg['action'])} »**"
                 + (" : le LLM fait la même chose." if same else f" alors que le LLM a choisi « {ACTION_FR.get(choisi, choisi)} ». C'est ici que le LLM s'écarte des règles."))
    titre = "- **Pourquoi pas les autres actions :**" if not est_llm else "- **Ce qui, selon les règles, écartait les autres actions :**"
    if ecartees_avant == (choisi, rg["ecartees"]): L.append(titre + " mêmes raisons qu'au tour précédent."); return L
    L.append(titre)
    for a, raison in rg["ecartees"].items():
        if a != choisi: L.append(f"  - {ACTION_FR.get(a, a)} : {raison}")
    return L

def raconter(evs, aid, tout=False, prompt=False):
    """Récit complet d'un habitant : profil, puis chaque décision avec ce qu'il savait, ce qu'il a choisi, pourquoi, et ce que les règles auraient fait."""
    P, suivis, st = profils(evs)
    p = P.get(aid, {})
    mine = [e for e in evs if e.get("agent") == aid]
    out = [f"## {p.get('name', aid)} ({aid}) — {DECIDEUR_FR.get(p.get('engine'), p.get('engine', '?'))}", ""]
    if p:
        out.append(f"> {p.get('situation', '')}")
        out.append(f"> Profil : seuil de départ {p.get('threshold')}, {p.get('needs_conf')} confirmation(s), confiance mairie {p.get('trust_off')}/5, "
                   f"voisins {p.get('trust_nb')}/5, vérifie : {'oui' if p.get('verifier') else 'non'}, observation locale exigée : {'oui' if p.get('local_obs') else 'non'}, "
                   f"préparation {p.get('prep')} min, contacts {', '.join(p.get('contacts', []))}.")
        out.append("")
    if aid not in suivis:
        out += ["*Cet habitant n'était pas suivi (SCENE) dans ce run : on n'a que la justification, le risque et le RAG. "
                "Relancez avec SCENE=" + aid + " pour voir ce qu'il savait et pourquoi les autres actions ont été écartées.*", ""]
    prev = None; saut = 0; vus = set(); ecartees_avant = None
    for e in mine:
        if e["type"] != "agent.think":
            if e["type"] in EVTS and e["type"] != "agent.belief":
                out.append(f"**{hm(e['t_sim'])} — ➜ {EVTS[e['type']]}** {detail_evt(e)}"); out.append("")
            continue
        sig = signature(e)
        if not tout and sig == prev: saut += 1; continue
        if saut: out.append(f"*(… {saut} tour(s) identique(s) : rien de nouveau, même décision)*"); out.append(""); saut = 0
        prev = sig
        d = e["data"]; sc = d.get("scene"); est_llm = d["decider"] in ("big", "small") or bool(sc and sc.get("llm"))
        out.append(f"### {hm(e['t_sim'])} — décide : **{ACTION_FR.get(d['action'], d['action'])}**  ·  par {DECIDEUR_FR.get(d['decider'], d['decider'])}"
                   + (f" ({d.get('model')}, {d.get('latency_ms')} ms)" if d.get("model") else ""))
        out.append("")
        out.append(f"- Chemin dans le graphe : {' → '.join(d.get('chemin') or [])}")
        if sc and sc.get("llm") and not sc["llm"].get("valide"): out.append("- ⚠️ La réponse du LLM a été rejetée (invalide ou hors rôle) : ce sont les règles qui ont décidé.")
        sans_effet = sc and SANS_EFFET.get(d["action"]) and sc["etat"] not in SANS_EFFET[d["action"]][0]
        if sans_effet: out.append(f"- ⚠️ **Action sans effet** : « {ACTION_FR[d['action']]} » ne fait rien quand on est {ETAT_FR.get(sc['etat'], sc['etat'])} "
                                  f"({SANS_EFFET[d['action']][1]}). La simulation l'ignore : l'habitant ne bouge pas.")
        out.append(f"- **Pourquoi (sa justification)** : « {d.get('why', '')} » — risque déclaré {d.get('risk')}/100")
        if sc:
            cb = sc["croyance_avant"]
            fam = ", ".join(f"{k} {v}" for k, v in sc["famille"].items()) or "seul(e)"
            out.append(f"- **Ce que l'habitant savait à {hm(d['t_info'])}** : {ETAT_FR.get(sc['etat'], sc['etat'])}, eau vue {sc['eau_vue_cm']} cm"
                       + (f" (monte de {sc['montee_cm_min']} cm/min)" if sc["eau_vue_cm"] else "") + f", réseau {'oui' if sc['reseau'] else 'coupé'}, famille : {fam}, "
                       f"contacts partis : {', '.join(sc['contacts_partis']) or 'aucun'}. Croyait avant : pont {cb['pont']}, refuge {cb['refuge']}, danger {'oui' if cb['danger'] else 'non'}.")
            neufs = [m for m in sc["messages"] if m["id"] not in vus]; vus.update(m["id"] for m in sc["messages"])
            if neufs:
                out.append(f"- **Nouveaux messages depuis la décision précédente** ({sc['n_messages']} lus en tout) :")
                for m in neufs:
                    orig = f", source d'origine {m['origine']}" if m["origine"] != m["de"] else ""
                    out.append(f"  - {m['heure']} de {m['de']} ({CANAL_FR.get(m['canal'], m['canal'])}{orig}, confiance {m['confiance']}/5"
                               + (", vérifié" if m["verifie"] else "") + f") : « {m['texte'][:140]} »")
            else: out.append(f"- **Messages** : rien de nouveau ({sc['n_messages']} lus en tout)")
            out += bloc_regles(sc["regles"], d["action"], est_llm, ecartees_avant); ecartees_avant = (d["action"], sc["regles"]["ecartees"])
            if sc.get("llm"):
                rep = sc["llm"].get("reponse")
                if rep: out.append(f"- **Réponse brute du LLM** : `{json.dumps(rep, ensure_ascii=False)}`")
                if prompt: out += ["", "<details><summary>Prompt complet envoyé au LLM</summary>", "", "```text", sc["llm"]["systeme"], "", sc["llm"]["prompt"], "```", "</details>"]
        if d.get("retrieved"):
            out.append("- **Ce que le RAG lui a rappelé** :")
            for r in d["retrieved"]: out.append(f"  - {r[:160]}")
        out.append("")
    if saut: out += [f"*(… {saut} tour(s) identique(s) jusqu'à la fin)*", ""]
    return out

def synthese(evs, aid):
    """Bilan LLM / règles d'un habitant : combien de décisions du LLM sont celles des règles, et le détail des écarts."""
    th = [e for e in evs if e.get("agent") == aid and e["type"] == "agent.think" and e["data"].get("scene")]
    llm = [e for e in th if e["data"]["decider"] in ("big", "small")]
    if not llm: return []
    ecarts = [e for e in llm if e["data"]["action"] != e["data"]["scene"]["regles"]["action"]]
    L = [f"**Bilan LLM / règles** : sur {len(llm)} décisions du LLM, {len(llm) - len(ecarts)} sont celles qu'auraient prises les règles, {len(ecarts)} s'en écartent."]
    for e in ecarts[:10]:
        L.append(f"- {hm(e['t_sim'])} : LLM « {ACTION_FR.get(e['data']['action'])} », règles « {ACTION_FR.get(e['data']['scene']['regles']['action'])} » — « {e['data']['why']} »")
    return L + [""]

def main():
    """Ligne de commande : liste les habitants suivis, ou écrit le récit des habitants demandés (à l'écran ou dans un fichier)."""
    ap = argparse.ArgumentParser(description="Explique les décisions d'un ou plusieurs habitants dans un run enregistré.")
    ap.add_argument("run"); ap.add_argument("agents", nargs="*")
    ap.add_argument("-o", "--sortie"); ap.add_argument("--tout", action="store_true"); ap.add_argument("--prompt", action="store_true"); ap.add_argument("--liste", action="store_true")
    a = ap.parse_args()
    evs = lire(a.run); P, suivis, st = profils(evs)
    if a.liste or not a.agents:
        print(f"run {st['run_id'] if st else '?'} : {len(P)} habitants ; suivis en détail (SCENE) : {', '.join(suivis) or 'aucun'}")
        for i, p in P.items(): print(f"  {i}  {p.get('name', ''):<14} {DECIDEUR_FR.get(p.get('engine'), p.get('engine'))}{'  [suivi]' if i in suivis else ''}")
        return
    d = st["data"] if st else {}
    out = [f"# Scène du run {st['run_id'] if st else '?'} — pourquoi ces décisions", "",
           f"Scénario {d.get('scenario')}, crue {(d.get('crue') or {}).get('type', '?')}, graine {d.get('seed')}, mise à jour de la mairie à {hm(d['update_at']) if d.get('update_at') else '?'}, "
           f"rumeur à {d.get('rumor_at')}, pont fermé à {hm(d['bridge_close_at']) if d.get('bridge_close_at') else 'jamais'}.", ""]
    for aid in a.agents:
        if aid not in P: print(f"habitant inconnu : {aid}", file=sys.stderr); continue
        out += raconter(evs, aid, a.tout, a.prompt) + synthese(evs, aid)
    txt = "\n".join(out)
    if a.sortie:
        os.makedirs(os.path.dirname(os.path.abspath(a.sortie)), exist_ok=True)
        with open(a.sortie, "w", encoding="utf-8") as f: f.write(txt)
        print(f"écrit : {a.sortie}")
    else:
        sys.stdout.reconfigure(encoding="utf-8"); print(txt)

if __name__ == "__main__":
    main()
