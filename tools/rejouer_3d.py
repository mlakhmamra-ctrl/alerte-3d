"""Rejoue un run enregistré dans la scène 3D, sans Docker, sans Kafka et sans LLM.

Ce programme remplace la passerelle : il envoie à Godot (ws://127.0.0.1:8765) les événements du fichier, au rythme de
l'horloge simulée, avec les indicateurs (même code que la passerelle). Rien n'est recalculé : on voit le run enregistré.

    python tools/rejouer_3d.py data/runs/<run>.jsonl --vitesse 10 --pauses 09:05:30,09:06 --godot chemin/Godot.exe --select A02
    --pauses  : arrête la scène à ces heures (Espace dans Godot pour continuer)
    --godot   : ouvre aussi la scène 3D ; --select : habitant dont la fiche est ouverte
    --suivre  : suit un seul habitant, par ses yeux (A04) : pause et explication à chacune de ses décisions (suivi.py)
    --tests   : avec --suivre, les résultats de verifier_causes.py llm --json pour cet habitant et ce run
    --explications : vue générale expliquée ; fichier JSON {"run": ..., "moments": [{"heure", "agent", "texte"}]}. Chaque texte
                s'affiche à son heure (pause, ou temps de lecture dans un film), puis disparaît quand on continue
    --fin     : arrête le rejeu à cette heure (09:15 par exemple)
    --avance  : avec --film, passe en vitesse x30 jusqu'à cette heure (le temps de lecture des explications ne change pas)
    --lecture : avec --film, multiplie le temps de lecture des explications (3 = trois fois plus long)
    --plan    : avec --film, plan de caméra JSON (heures du film en secondes : cadrage, habitant suivi, vue par ses yeux, panneaux)
    --taille  : avec --film, taille de l'image (1920x1080 par exemple)
    --film    : enregistre la scène dans ce fichier .avi (Godot Movie Maker), puis ferme Godot à la fin. Godot calcule les images
                moins vite que le temps réel : ici c'est donc chaque image qui fait avancer le rejeu, pas l'horloge du PC.
Dans Godot : Espace = pause, + / - = vitesse, R = recommencer. Les autres commandes sont ignorées : le run est déjà écrit."""
import argparse, asyncio, json, os, subprocess, sys, time
import websockets

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(RACINE, "sim"))
from indicators import Indicators  # noqa: E402
from suivi import preparer  # noqa: E402

IMAGES_S = 30                                                # images par seconde du film
VITESSE_AVANCE = 30.0                                        # --avance : 1 s simulée par image

LECTURE_FILM = (6, 25)                                       # film avec --suivre : secondes (min, max) pour lire une explication, selon sa longueur

def heure(txt):
    """« 09:05:30 » -> 545.5 (minutes depuis minuit, comme t_sim)."""
    p = [int(x) for x in txt.strip().split(":")] + [0]
    return p[0] * 60 + p[1] + p[2] / 60

def hms(t):
    """Minutes depuis minuit → « 09:20:30 »."""
    s = round(t * 60); return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}"

def commenter(evs, notes):
    """Vue générale : ajoute chaque explication juste après tout ce qui s'est passé jusqu'à son heure (comprise)."""
    if notes.get("run") != evs[0]["run_id"]: raise ValueError(f"ces explications concernent le run {notes.get('run')}, pas {evs[0]['run_id']}")
    out, reste = [], sorted(notes["moments"], key=lambda m: heure(m["heure"]))
    def ajouter():
        """Insère la prochaine explication de la vue générale comme un événement « explication », à son heure."""
        m = reste.pop(0)
        out.append({"schema": evs[0]["schema"], "type": "explication", "run_id": evs[0]["run_id"], "seq": -1, "t_sim": heure(m["heure"]),
                    "t_proc": evs[0]["t_proc"], "agent": m["agent"], "replay": True, "data": {"texte": m["texte"], "general": True}})
    for ev in evs:
        while reste and ev["t_sim"] > heure(reste[0]["heure"]) + 1e-3: ajouter()      # t_sim est arrondi à 0,001 min
        out.append(ev)
    while reste: ajouter()
    return out

def charger(chemin, fin=None, suivre=None, tests=None, notes=None):
    """Les événements, plus un événement « indicator » après chacun de ceux qui changent les indicateurs."""
    with open(chemin, encoding="utf-8") as f: evs = [{**json.loads(x), "replay": True} for x in f if x.strip()]
    if suivre: evs = preparer(evs, suivre, tests)            # avant de couper à --fin : il faut la position suivante
    if notes: evs = commenter(evs, notes)
    ind, out = Indicators(), []
    for ev in evs:
        if fin is not None and ev["t_sim"] > fin: break
        ev["data"].pop("scene", None)                    # détail déjà résumé par suivi.py : Godot ne l'affiche pas
        out.append(ev)
        r = ind.feed(ev) if ev["type"] != "explication" and ev["seq"] != -1 else None
        if r is not None:
            out.append({"schema": ev["schema"], "type": "indicator", "run_id": ev["run_id"], "t_sim": ev["t_sim"], "t_proc": ev["t_proc"],
                        "agent": None, "data": {**r, "source_seq": ev["seq"], "source_type": ev["type"], "lag_ms": 0}})
    return out

class Lecteur:
    """Le lecteur du rejeu : envoie les événements du run à Godot au rythme de l'horloge simulée, gère pauses, vitesse, accéléré du film et redémarrage."""
    def __init__(s, evs, vitesse, pauses, film=False, avance=None, lecture=1.0):
        """Prépare le rejeu : événements, vitesse, pauses demandées, mode film (une image de Godot fait avancer le temps), avance rapide et temps de lecture."""
        s.lecture = lecture                                     # film : multiplie le temps de lecture des explications
        s.normale, s.avance = vitesse, avance                   # film : vitesse x30 avant l'heure « avance »
        s.evs, s.vitesse, s.pauses0, s.film = evs, vitesse, sorted(pauses), film
        s.credit = 0.0; s.image = asyncio.Event()               # film : secondes simulées gagnées à chaque image de Godot
        s.marche = asyncio.Event(); s.marche.set(); s.recommencer = asyncio.Event()
        s.occupe = False                                        # une seule scène à la fois (sinon deux fenêtres se partagent la lecture)

    async def envoyer(s, ws, ev):
        """Envoie un événement à Godot en JSON."""
        await ws.send(json.dumps(ev, ensure_ascii=False))

    async def info(s, ws, typ, t, **data):
        """Envoie à Godot un événement de contrôle du rejeu (pause, reprise, vitesse)."""
        await s.envoyer(ws, {"schema": "alerte.event/1", "type": typ, "run_id": s.evs[0]["run_id"], "seq": -1, "t_sim": t,
                             "t_proc": int(time.time() * 1000), "agent": None, "replay": True, "data": data})

    async def lire(s, ws):
        """Boucle du rejeu : envoie chaque événement à son heure, s'arrête aux pauses demandées et aux explications, recommence si Godot le demande."""
        while True:
            s.recommencer.clear(); s.marche.set(); pauses = list(s.pauses0); t = None
            print(f"lecture : run {s.evs[0]['run_id']}, vitesse x{s.vitesse:g}", flush=True)
            for ev in s.evs:
                if s.recommencer.is_set(): break
                te = ev["t_sim"]
                if t is None: t = te
                if s.avance is not None: s.vitesse = max(s.normale, VITESSE_AVANCE) if t < s.avance else s.normale
                while pauses and te > pauses[0]:               # tout ce qui précède l'heure demandée (comprise) est déjà affiché
                    p = pauses.pop(0)
                    await s.attendre(p - t); t = max(t, p)
                    if s.recommencer.is_set(): break
                    s.marche.clear(); await s.info(ws, "run.paused", t)
                    print(f"pause à {hms(p)} : Espace dans Godot pour continuer", flush=True)
                    await s.attendre(0)
                if te > t: await s.attendre(te - t); t = te
                if s.recommencer.is_set(): break
                if ev["type"] == "run.start": ev = {**ev, "data": {**ev["data"], "time_scale": s.vitesse}}
                await s.envoyer(ws, ev)
                if ev["type"] == "explication":
                    await s.pause_explication(ws, t, len(ev["data"]["texte"]))
                    if ev["data"].get("general") and not s.recommencer.is_set():
                        await s.envoyer(ws, {**ev, "data": {"texte": "", "general": True}})     # on continue : le panneau disparaît
            else:
                if s.film:
                    await s.attendre(3 * s.vitesse / 60)            # 3 s de film sur la dernière image
                    await s.info(ws, "film.fin", -1)                # Godot se ferme lui-même et termine le fichier
                print("fin du rejeu" + ("" if s.film else " (R dans Godot pour recommencer)"), flush=True)
                await s.recommencer.wait()

    async def pause_explication(s, ws, t, longueur):
        """Une explication vient de s'afficher : pause (Espace pour continuer), ou quelques secondes pour la lire dans un film."""
        if s.film:
            mini, maxi = LECTURE_FILM
            await s.attendre(max(mini, min(maxi, longueur / 70)) * s.lecture * s.vitesse / 60); return
        s.marche.clear(); await s.info(ws, "run.paused", t)
        print(f"décision ou événement à {hms(t)} : Espace dans Godot pour continuer", flush=True)
        await s.attendre(0)

    async def attendre(s, minutes):
        """Attend cette durée simulée ; s'arrête pendant une pause, suit la vitesse, et rend la main si on recommence."""
        reste = minutes * 60
        if s.film:
            while s.credit < reste: s.image.clear(); await s.image.wait()
            s.credit -= max(0, reste); return
        while (reste > 0 or not s.marche.is_set()) and not s.recommencer.is_set():
            if not s.marche.is_set(): await asyncio.sleep(.05); continue
            t0 = time.monotonic(); await asyncio.sleep(min(.05, reste / s.vitesse)); reste -= (time.monotonic() - t0) * s.vitesse

    async def commandes(s, ws):
        """Reçoit les commandes de Godot pendant le rejeu : image (mode film), pause, reprise, recommencer, vitesse ; les autres sont ignorées car le run est déjà écrit."""
        async for msg in ws:
            try: c = json.loads(msg)
            except ValueError: continue
            if not isinstance(c, dict): continue
            typ = c.get("type")
            if typ == "image": s.credit += s.vitesse / IMAGES_S; s.image.set()
            elif s.film: continue                                   # pas de commande pendant l'enregistrement du film
            elif typ == "pause": s.marche.clear(); await s.info(ws, "run.paused", -1)
            elif typ == "resume": s.marche.set(); await s.info(ws, "run.resumed", -1)
            elif typ == "restart": s.recommencer.set()
            elif typ == "set_speed":
                try: s.vitesse = max(.5, min(60.0, float(c.get("scale", s.vitesse))))
                except (TypeError, ValueError): continue
                await s.info(ws, "run.speed", -1, scale=s.vitesse)
            else: print(f"commande ignorée pendant un rejeu : {typ}", flush=True)

    async def client(s, ws):
        """Une scène Godot se connecte : lance la lecture et l'écoute des commandes ; une seule scène à la fois."""
        if s.occupe: print("une autre scène est déjà connectée : connexion refusée", flush=True); return
        s.occupe = True
        taches = [asyncio.create_task(s.lire(ws)), asyncio.create_task(s.commandes(ws))]
        try:
            fini, _ = await asyncio.wait(taches, return_when=asyncio.FIRST_COMPLETED)
            for x in fini:
                if x.exception() and not isinstance(x.exception(), websockets.ConnectionClosed): raise x.exception()
        finally:
            s.occupe = False
            for x in taches: x.cancel()

async def main():
    """Ligne de commande : lit le run (et les explications ou le suivi d'un habitant), démarre le serveur WebSocket à la place de la passerelle, ouvre Godot si demandé, et ferme tout à la fin du film."""
    ap = argparse.ArgumentParser(description="Rejoue un run enregistré dans la scène 3D.")
    ap.add_argument("run"); ap.add_argument("--vitesse", type=float, default=10); ap.add_argument("--pauses", default="")
    ap.add_argument("--suivre"); ap.add_argument("--tests"); ap.add_argument("--explications"); ap.add_argument("--fin"); ap.add_argument("--godot"); ap.add_argument("--select"); ap.add_argument("--film"); ap.add_argument("--avance"); ap.add_argument("--lecture", type=float, default=1.0)
    ap.add_argument("--plan"); ap.add_argument("--taille")
    a = ap.parse_args()
    if (a.plan or a.taille) and not a.film: ap.error("--plan et --taille demandent aussi --film")
    if not .5 <= a.vitesse <= 60: ap.error("--vitesse doit être entre 0.5 et 60")
    if a.film and not a.godot: ap.error("--film demande aussi --godot")
    if a.avance and not a.film: ap.error("--avance demande aussi --film")
    if not .5 <= a.lecture <= 5: ap.error("--lecture doit être entre 0.5 et 5")
    if a.film and a.pauses: ap.error("--film et --pauses ne vont pas ensemble : le film resterait bloqué sur la pause")
    if a.film and os.path.exists(a.film): ap.error(f"{a.film} existe déjà : choisissez un autre nom")
    if a.tests and not a.suivre: ap.error("--tests demande aussi --suivre")
    if a.explications and a.suivre: ap.error("--explications est pour la vue générale, pas avec --suivre")
    notes = None
    if a.explications:
        with open(a.explications, encoding="utf-8") as f: notes = json.load(f)
    tests = None
    if a.tests and os.path.exists(a.tests):
        with open(a.tests, encoding="utf-8") as f: tests = json.load(f)
    elif a.tests: print(f"{a.tests} introuvable : les décisions seront affichées sans résultats de tests", flush=True)
    try: evs = charger(a.run, heure(a.fin) if a.fin else None, a.suivre, tests, notes)
    except ValueError as ex: ap.error(str(ex))
    if not evs: ap.error("rien à rejouer (fichier vide, ou --fin trop tôt)")
    lecteur = Lecteur(evs, a.vitesse, [heure(x) for x in a.pauses.split(",") if x.strip()], bool(a.film), heure(a.avance) if a.avance else None, a.lecture)
    async with websockets.serve(lecteur.client, "127.0.0.1", 8765, max_size=8_000_000):    # ce PC seulement
        print("prêt : ws://127.0.0.1:8765", flush=True)
        if not a.godot: await asyncio.Future()
        cmd = [a.godot, "--path", os.path.join(RACINE, "godot")]
        if a.film: cmd += ["--write-movie", os.path.abspath(a.film), "--fixed-fps", str(IMAGES_S)] + (["--resolution", a.taille] if a.taille else [])
        options = ([f"--select={a.select}"] if a.select else []) + ([f"--suivre={a.suivre}"] if a.suivre else []) + (["--film=1"] if a.film else []) + ([f"--plan={os.path.abspath(a.plan)}"] if a.plan else [])
        if options: cmd += ["--", *options]
        jeu = lancer(cmd)
        try:
            while jeu.poll() is None: await asyncio.sleep(.5)  # noqa: ASYNC110
        finally:
            if jeu.poll() is None: fermer(jeu)

def lancer(cmd):
    """Lance un programme (Godot) sans attendre qu'il se termine."""
    return subprocess.Popen(cmd)

def fermer(jeu):
    """Rejeu interrompu (Ctrl+C) : demande d'abord à Godot de se fermer normalement."""
    if os.name == "nt": subprocess.run(["taskkill", "/PID", str(jeu.pid)], capture_output=True)
    else: jeu.terminate()
    try: jeu.wait(timeout=20)
    except subprocess.TimeoutExpired: jeu.kill()

if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try: asyncio.run(main())
    except KeyboardInterrupt: pass
