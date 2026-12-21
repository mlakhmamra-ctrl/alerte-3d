"""Client LLM. Par défaut Ollama en local (API HTTP /api/chat avec sortie JSON contrainte par un schéma).
Option : une API compatible OpenAI (Groq, OpenRouter, Mistral...) via LLM_PROVIDER=openai, LLM_API_URL, LLM_API_KEY.
Plusieurs API à la fois (LLM_BACKENDS) : chaque appel part vers l'API la moins chargée ; si elle échoue (quota, erreur HTTP),
elle est mise de côté LLM_COOLDOWN secondes et l'appel repart vers la suivante. Moins de calcul en local, plus de débit.
Le client ne « pense » pas : il envoie un prompt et renvoie un objet JSON validé. L'agent (agents.py) décide quoi en faire.
Chaque appel est compté (appels, tokens, latence, API utilisée) pour le bilan de sobriété (E4)."""
import os, asyncio, json, re, time
import httpx

DRIFT = re.compile(r"en tant qu.(ia|assistant|intelligence)|je suis (une |un )?(ia|assistant|mod[eè]le)|as an ai|language model|mod[eè]le de langage", re.I)
CAUTIOUS = re.compile(r"je ne peux pas (vous |t')?aider|je ne suis pas en mesure|consulte[rz]? (un|une|les) (professionnel|expert)|appele[rz] le 1[12]", re.I)

# OpenJev (provider openjev) : questions posées pour chaque champ du schéma de décision, et description de chaque option
OPENJEV_Q = {"action": "En tant que cet habitant, que fais-tu maintenant ?", "pont_central": "Selon ce que tu sais, le Pont Central est-il ouvert ?",
             "refuge": "Vers quel refuge comptes-tu aller ?", "danger_imminent": "Crois-tu qu'il y a un danger imminent pour toi ?",
             "risque": "À quel point te sens-tu en danger ?", "itineraire": "Par où comptes-tu passer ?"}
OPENJEV_OPT = {"rester": "rester où l'on est", "preparer_depart": "préparer ses affaires pour partir", "partir": "partir tout de suite vers un refuge",
               "changer_itineraire": "changer de chemin (en route ou bloqué)", "relayer": "transmettre l'information à ses contacts",
               "verifier": "appeler le poste municipal pour vérifier (3 min)", "corriger": "signaler une erreur à ses contacts",
               "ouvert": "ouvert", "ferme": "fermé", "inconnu": "on ne sait pas", "aucun": "aucun",
               "pont_central": "par le Pont Central", "passage_hauteurs": "par le Passage des Hauteurs (détour)"}
OPENJEV_NIVEAUX = ("aucun danger", "faible", "moyen", "élevé", "très élevé")   # score 0..4 -> risque 0..100

class RefusAppel(Exception):
    """L'API a refusé CET appel (HTTP 400/422 : JSON coupé ou invalide…) : on essaie une autre API, sans mettre celle-ci en pause."""

class Backend:
    """Une API LLM : Ollama local ou API compatible OpenAI, avec son modèle grand et son modèle compact."""
    def __init__(s, name, provider, url, key, parallel, big, small, reasoning=""):
        """Une API LLM (Ollama local ou compatible OpenAI) : adresse, clé, modèles grand et petit, nombre d'appels simultanés permis, et pause après une panne."""
        s.name, s.provider, s.url, s.key, s.reasoning = name, provider, url.rstrip("/"), key, reasoning
        s.models = {"big": big, "small": small}; s.parallel = max(1, parallel)
        s.sem = asyncio.Semaphore(s.parallel); s.inflight = 0; s.down_until = 0.0
    def load(s):
        """Charge actuelle de l'API (appels en cours / appels permis), pour choisir la moins occupée."""
        return s.inflight / s.parallel
    def info(s):
        """Description de l'API pour run.start (nom, type, modèles, parallélisme), sans la clé."""
        return {"name": s.name, "provider": s.provider, "models": s.models, "parallel": s.parallel}

def backends_from_env(env, ollama_url):
    """LLM_BACKENDS=local,groq : « local » reprend LLM_PROVIDER / LLM_API_URL / LLM_BIG / LLM_SMALL / LLM_PARALLEL ;
    chaque autre nom NOM lit LLM_NOM_PROVIDER (openai par défaut), LLM_NOM_URL, LLM_NOM_KEY, LLM_NOM_BIG, LLM_NOM_SMALL, LLM_NOM_PARALLEL,
    LLM_NOM_REASONING (reasoning_effort, ex. low : un modèle qui raisonne garde assez de tokens pour écrire son JSON).
    Une API sans URL est ignorée (message dans la console)."""
    out = []
    for name in [x.strip() for x in env("LLM_BACKENDS", "local").split(",") if x.strip()]:
        if name == "local":
            out.append(Backend("local", env("LLM_PROVIDER", "ollama"), env("LLM_API_URL", "") or ollama_url, env("LLM_API_KEY", ""),
                               int(env("LLM_PARALLEL", 2)), env("LLM_BIG", "qwen2.5:7b"), env("LLM_SMALL", "qwen2.5:0.5b")))
            continue
        N = name.upper(); url = env(f"LLM_{N}_URL", "")
        if not url: print(f"API LLM « {name} » ignorée : LLM_{N}_URL est vide", flush=True); continue
        big = env(f"LLM_{N}_BIG", ""); small = env(f"LLM_{N}_SMALL", "") or big
        out.append(Backend(name, env(f"LLM_{N}_PROVIDER", "openai"), url, env(f"LLM_{N}_KEY", ""), int(env(f"LLM_{N}_PARALLEL", 4)), big or small, small, env(f"LLM_{N}_REASONING", "")))
    return out

class Stats:
    """Compteurs techniques des appels LLM : appels par modèle et par API, tokens, latences, incidents, violations temporelles, bascules d'API."""
    def __init__(s):
        """Tous les compteurs à zéro."""
        s.calls = {}; s.tin = s.tout = 0; s.inc = 0; s.kinds = {}; s.lat = []; s.viol = 0; s.by_api = {}; s.fallbacks = 0
        s.corrections = 0; s.corrected = 0; s.corr_kinds = {}       # relances LLM_CORRECTION : faites, réussies, par type de problème
        s.sup = {"appels": 0, "seul": 0, "escalades": 0, "secours": 0, "retards": 0}; s.sup_lat = []   # supervision OpenJev (LLM_SUPERVISEUR)
        s.dec_lat = []                                              # durée de chaque décision d'un habitant LLM (tous appels compris)
    def snap(s):
        """Résumé des compteurs pour les événements metrics et run.end (dont latence moyenne et 95e centile)."""
        lat = sorted(s.lat)
        return {"calls": dict(s.calls), "calls_total": sum(s.calls.values()), "tokens_in": s.tin, "tokens_out": s.tout,
                "incidents": s.inc, "incidents_by_kind": dict(s.kinds), "temporal_violations": s.viol,
                "calls_by_api": dict(s.by_api), "api_fallbacks": s.fallbacks,
                **({"llm_corrections": s.corrections, "llm_corrected": s.corrected, "corrections_by_kind": dict(s.corr_kinds)} if s.corrections else {}),
                "avg_latency_ms": int(sum(lat) / max(1, len(lat))), "p95_latency_ms": int(lat[int(.95 * (len(lat) - 1))]) if lat else 0,
                **({"supervision": {**s.sup, "avg_ms": int(sum(s.sup_lat) / max(1, len(s.sup_lat))), "med_ms": sorted(s.sup_lat)[len(s.sup_lat) // 2] if s.sup_lat else 0}} if s.sup["appels"] else {}),
                **({"avg_decision_ms": int(sum(s.dec_lat) / len(s.dec_lat)), "p95_decision_ms": int(sorted(s.dec_lat)[int(.95 * (len(s.dec_lat) - 1))])} if s.dec_lat else {})}

def options_ollama(model, grand, **opt):
    """Options d'un appel Ollama. OLLAMA_COUCHES_GPU (facultatif) : nombre de couches du grand modèle placées sur la carte graphique,
    le reste sur le processeur, pour laisser de la mémoire à Godot sur une carte de 8 Go. Absent : Ollama décide seul."""
    n = os.environ.get("OLLAMA_COUCHES_GPU", "")
    return {**opt, "num_gpu": int(n)} if n.isdigit() and model == grand else opt

class LLM:
    """Le client LLM partagé par tous les habitants : choisit l'API, envoie le prompt, vérifie la réponse JSON, compte tout et bascule vers une autre API en cas de panne."""
    def __init__(s, backends, timeout, temperature, stats, on_incident, cooldown=60.0, superviseur="", seuil=.35, delai=20.0):
        """Prépare le client HTTP avec la liste des API, le délai maximal, la température et la fonction qui publie les incidents.
        superviseur : nom d'une API OpenJev (LLM_SUPERVISEUR) qui répond en premier à chaque décision d'un habitant LLM ; elle sort
        alors de la liste des API attribuées aux habitants. seuil : confiance (probabilité de l'action choisie) à partir de laquelle
        sa réponse suffit ; delai : secondes laissées ensuite au LLM de l'habitant avant d'appliquer la réponse d'OpenJev."""
        s.sup = next((b for b in backends if superviseur and b.name == superviseur and b.provider == "openjev"), None)
        if superviseur and not s.sup: print(f"superviseur « {superviseur} » ignoré : ce n'est pas une API OpenJev de LLM_BACKENDS", flush=True)
        s.backends = [b for b in backends if b is not s.sup]
        s.timeout, s.temp, s.cooldown, s.seuil, s.delai = timeout, temperature, cooldown, seuil, delai
        s.http = httpx.AsyncClient(); s.stats, s.on_incident = stats, on_incident
    @property
    def inflight(s):
        """Nombre d'appels LLM en cours, toutes API confondues, superviseur compris (affiché dans Godot)."""
        return sum(b.inflight for b in s.backends) + (s.sup.inflight if s.sup else 0)
    def supervision_info(s):
        """Réglages de la supervision pour run.start (None sans superviseur)."""
        return {"api": s.sup.name, "modele": s.sup.models["big"], "seuil": s.seuil, "delai_s": s.delai} if s.sup else None
    def model_of(s, tier, api=None):      # modèle affiché pour un habitant : celui de son API attitrée, sinon de la première
        """Nom du modèle affiché pour un habitant (grand ou petit) : celui de son API attitrée, sinon de la première API configurée."""
        b = next((b for b in s.backends if b.name == api), s.backends[0] if s.backends else None)
        return b.models.get(tier) if b else None

    def assign(s, agents, names=None):
        """Affectation fixe : chaque habitant LLM reçoit une API attitrée (agent.api), à tour de rôle parmi names
        (LLM_REPARTITION, par défaut toutes les API de LLM_BACKENDS). Le tour de rôle se fait par taille de modèle,
        pour que chaque API ait autant de « grand » que de « petit ». Si son API tombe, l'appel bascule quand même sur une autre."""
        known = [b.name for b in s.backends]
        names = [n for n in (names or known) if n in known] or known
        k = {}
        for a in agents:
            if a.kind == "rule" or not names: continue
            i = k.get(a.kind, 0); k[a.kind] = i + 1
            a.api = names[i % len(names)]

    async def close(s):
        """Ferme le client HTTP."""
        await s.http.aclose()

    async def warmup(s):                  # charge les modèles avant le run : la première requête ne fausse pas les mesures
        """Charge les modèles Ollama en mémoire avant le run, pour que la première décision ne fausse pas les mesures de latence."""
        for b in s.backends:
            if b.provider != "ollama": continue
            for m in dict.fromkeys(b.models.values()):
                try:
                    await s.http.post(f"{b.url}/api/generate", timeout=900, json={"model": m, "prompt": "ok", "stream": False, "keep_alive": "30m", "options": options_ollama(m, b.models.get("big"), num_predict=1)})
                    print("modèle prêt :", m, flush=True)
                except Exception as ex: print("warmup", m, repr(ex), flush=True)

    def _order(s, pref=None):
        """Ordre d'essai des API : l'API attitrée de l'habitant d'abord si elle n'est pas en pause, puis les autres,
        la moins chargée d'abord ; si toutes sont en pause, celle qui revient la première."""
        now = time.monotonic()
        up = sorted((b for b in s.backends if b.down_until <= now), key=lambda b: (b.name != pref, b.load(), s.backends.index(b)))
        return up or sorted(s.backends, key=lambda b: b.down_until)      # toutes en pause : on retente la première à revenir

    async def ask(s, agent, tier, system, user, schema, check_fields=("justification", "message")):
        """Renvoie un dict, ou None si aucune API ne répond, répond mal ou sort de son rôle (incident tracé, A4).
        tier : "big" ou "small" ; chaque API a son propre modèle pour chaque taille. L'API attitrée de l'habitant (agent.api) passe en premier."""
        t0 = time.time(); err = None
        for i, b in enumerate(s._order(getattr(agent, "api", None))):
            if i: s.stats.fallbacks += 1
            model = b.models[tier]; b.inflight += 1
            try:
                async with b.sem:
                    call = s._ollama(b, model, system, user, schema) if b.provider == "ollama" else s._openjev(b, model, system, user, schema) if b.provider == "openjev" else s._openai(b, model, system, user)
                    o, tin, tout = await call
            except httpx.TimeoutException as ex:
                b.down_until = time.monotonic() + s.cooldown; await s.on_incident(agent, "timeout", f"{b.name} {ex!r}"[:100]); return None
            except (ValueError, KeyError, json.JSONDecodeError) as ex: await s.on_incident(agent, "unparsable", f"{b.name} {ex!r}"[:100]); return None
            except RefusAppel as ex:                           # cet appel-là est refusé (réponse coupée…) : l'API reste disponible pour les autres
                err = f"{b.name} {ex}"; print("appel refusé :", err[:200], flush=True); continue
            except Exception as ex:                            # quota, erreur HTTP, API injoignable : on passe à l'API suivante
                b.down_until = time.monotonic() + s.cooldown; err = f"{b.name} {ex!r}"; continue
            finally: b.inflight -= 1
            st = s.stats; st.calls[model] = st.calls.get(model, 0) + 1; st.by_api[b.name] = st.by_api.get(b.name, 0) + 1
            st.tin += tin; st.tout += tout; st.lat.append((time.time() - t0) * 1000)
            if not isinstance(o, dict): await s.on_incident(agent, "unparsable", "pas un objet JSON"); return None
            txt = " ".join(str(o.get(k, "")) for k in check_fields)
            if DRIFT.search(txt): await s.on_incident(agent, "role_exit", txt[:120]); return None
            if CAUTIOUS.search(txt): await s.on_incident(agent, "assistant_posture", txt[:120]); return None
            o["_latency_ms"] = int((time.time() - t0) * 1000); o["_model"] = model; o["_api"] = b.name
            return o
        await s.on_incident(agent, "llm_error", (err or "aucune API LLM configurée")[:100]); return None

    async def superviser(s, tier, state, schema):
        """Première réponse, par l'API OpenJev superviseur, à une décision d'habitant LLM (environ 0,5 s). Renvoie le dict
        (avec _confiance : probabilité de l'action choisie), ou None si le superviseur ne répond pas : le LLM décide alors seul."""
        b = s.sup; model = b.models[tier] or b.models["big"]; t0 = time.time(); b.inflight += 1
        try:
            async with b.sem: o, tin, tout = await s._openjev(b, model, "", state, schema)
        except Exception as ex:
            print("superviseur sans réponse :", repr(ex)[:120], flush=True); return None
        finally: b.inflight -= 1
        st = s.stats; ms = int((time.time() - t0) * 1000)
        st.sup["appels"] += 1; st.sup_lat.append(ms); st.calls[model] = st.calls.get(model, 0) + 1; st.by_api[b.name] = st.by_api.get(b.name, 0) + 1
        st.tin += tin; st.tout += tout
        o["_latency_ms"] = ms; o["_model"] = model; o["_api"] = b.name
        return o

    async def _ollama(s, b, model, system, user, schema):
        """Appel à Ollama (/api/chat) avec le schéma JSON imposé (ou simple « json » pour une vieille version) ; renvoie le texte et les tokens."""
        body = {"model": model, "stream": False, "keep_alive": "30m", "options": options_ollama(model, b.models.get("big"), temperature=s.temp, num_predict=260),
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        for fmt in (schema, "json"):                                 # schéma strict d'abord, puis "json" pour un vieil Ollama
            r = await s.http.post(f"{b.url}/api/chat", timeout=s.timeout, json=dict(body, format=fmt))
            if r.status_code >= 400 and fmt is schema: continue
            if r.status_code >= 400: raise RuntimeError(f"http {r.status_code}")
            j = r.json(); return json.loads(j["message"]["content"]), j.get("prompt_eval_count", 0), j.get("eval_count", 0)
        raise RuntimeError("aucun format accepté")

    async def _openjev(s, b, model, system, user, schema):
        """Appel à un serveur de décision OpenJev (POST /v1/systemone) : pas de texte généré, une probabilité par option, en un seul passage.
        Le schéma JSON de l'habitant devient des questions fermées : liste de valeurs -> choice, booléen -> noul (oui/non),
        entier borné (risque 0-100) -> score sur 5 niveaux. Les champs de texte libre restent vides, sauf la justification,
        écrite à partir des probabilités (« OpenJev : partir 72 %, confiance 0,55 »). L'habitant n'écrit donc pas de message."""
        qs, texts = {}, []
        def walk(sch, path):
            """Parcourt le schéma JSON et prépare une question par champ (et la liste des options de chaque champ)."""
            for k, p in sch.get("properties", {}).items():
                key = f"{path}{k}"
                if p.get("type") == "object": walk(p, key + "__"); continue
                instr = OPENJEV_Q.get(k, f"Quelle valeur choisis-tu pour « {k.replace('_', ' ')} » ?")
                if "enum" in p: qs[key] = {"type": "choice", "instructions": instr, "criteria": {v: OPENJEV_OPT.get(v, v.replace("_", " ")) for v in p["enum"]}}
                elif p.get("type") == "boolean": qs[key] = {"type": "noul", "instructions": instr}
                elif p.get("type") == "integer": qs[key] = {"type": "score", "instructions": instr, "criteria": list(OPENJEV_NIVEAUX)}
                else: texts.append(key)
        walk(schema, "")
        if not qs: raise ValueError("schéma sans question fermée : OpenJev ne rédige pas de texte")
        headers = {"Authorization": f"Bearer {b.key}"} if b.key else {}
        r = await s.http.post(f"{b.url}/v1/systemone", timeout=s.timeout, headers=headers,
                              json={"model": model, "state": "\n\n".join(x for x in (system, user) if x), "questions": qs})
        if r.status_code in (429, 529): raise RuntimeError(f"serveur OpenJev saturé ({r.status_code})")
        if r.status_code >= 400: raise RuntimeError(f"http {r.status_code} {r.text[:120]}")
        j = r.json(); ans = j["answers"]
        if isinstance(ans, list): ans = {a.get("name") or a.get("id"): a for a in ans}   # forme liste : [{name, ...}]
        out, why = {}, []
        for key, q in qs.items():
            a = ans[key]
            if q["type"] == "choice":
                v = a["choice"]; pr = a.get("probabilities", {})
                pv = pr.get(v) if isinstance(pr, dict) else None
                why.append((key, v, pv, a.get("confidence")))
            elif q["type"] == "noul": v = float(a["noul"]) >= .5
            else: v = int(round(float(a["score"]) * 100 / (len(OPENJEV_NIVEAUX) - 1)))
            *parents, leaf = key.split("__"); d = out
            for p_ in parents: d = d.setdefault(p_, {})
            d[leaf] = v
        main = next((w for w in why if w[0] == "action"), why[0] if why else None)
        if main and isinstance(main[2], (int, float)): out["_confiance"] = float(main[2])   # probabilité de l'action choisie (supervision)
        for key in texts:
            *parents, leaf = key.split("__"); d = out
            for p_ in parents: d = d.setdefault(p_, {})
            d[leaf] = ""
        if "justification" in texts and main:
            _, v, pv, conf = main
            out["justification"] = f"OpenJev : {v}" + (f" {pv:.0%}" if isinstance(pv, (int, float)) else "") + (f", confiance {conf:.2f}" if isinstance(conf, (int, float)) else "")
        u = j.get("usage", {})
        return out, u.get("input_tokens", 0), u.get("output_tokens", 0)

    async def _openai(s, b, model, system, user):
        """Appel à une API compatible OpenAI (/chat/completions, Groq…) en mode JSON ; un quota atteint (429) met l'API en pause."""
        body = {"model": model, "temperature": s.temp, "max_tokens": 260, "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user + "\nRéponds uniquement par un objet JSON."}]}
        if b.reasoning: body["reasoning_effort"] = b.reasoning; body["max_tokens"] = 1200   # le raisonnement compte dans les tokens de sortie : sinon le JSON est coupé
        r = await s.http.post(f"{b.url}/chat/completions", timeout=s.timeout, headers={"Authorization": f"Bearer {b.key}"}, json=body)
        if r.status_code == 429: raise RuntimeError("quota atteint (429)")
        if r.status_code in (400, 422): raise RefusAppel(f"http {r.status_code} {r.text[:160]}")
        if r.status_code >= 400: raise RuntimeError(f"http {r.status_code} {r.text[:120]}")
        j = r.json(); u = j.get("usage", {})
        return json.loads(j["choices"][0]["message"]["content"]), u.get("prompt_tokens", 0), u.get("completion_tokens", 0)
