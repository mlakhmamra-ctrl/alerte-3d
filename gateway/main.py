"""Passerelle : Kafka -> WebSocket (Godot), et Godot -> Kafka (commandes).
- valide chaque événement contre le contrat alerte.event/1 (F4) ; un événement non conforme part dans alerte.dlq sans rien arrêter ;
- calcule les indicateurs en flux (indicators.py, le même code que la simulation) et les publie dans alerte.indicators (B2) ;
- chaque indicateur garde l'événement brut qui l'a produit (F6) et le décalage événement -> indicateur (C7) ;
- donne une voix au narrateur et à la mairie : chaque « narration » et chaque bulletin officiel est lu
  par Piper (voix française « siwis », locale, sans Internet ni LLM ; une seule voix) et envoyé aux Godot connectés en WAV (messages « narration.audio »
  et « alerte.audio », WebSocket seulement : rien de plus dans Kafka ni le JSONL)."""
import asyncio, base64, io, json, os, re, time, wave
import websockets
from aiokafka import AIOKafkaConsumer, AIOKafkaProducer
from indicators import Indicators

KAFKA = os.getenv("KAFKA", "kafka:9092")
SCHEMAS = ("alerte.event/1",)
REQ = ("schema", "run_id", "seq", "type", "t_sim", "t_proc", "data")
DATA = {                                         # champs obligatoires de data, par type (docs/evenements.md)
    "run.start": ("n_agents", "agents", "refuges", "streets", "heightmap", "map"), "world.truth": ("bridge", "danger", "refuges"),
    "world.tick": ("level", "agents"), "flood.update": ("level", "cells"), "official.bulletin": ("level", "text"),
    "rumor": ("text", "claim", "targets"), "bridge.closed": (), "agent.think": ("action", "why", "decider"),
    "agent.belief": ("bridge", "refuge", "danger", "risk"), "agent.say": ("to", "text", "kind", "origin", "msg_id"),
    "agent.prepare": ("ready_at",), "agent.depart": ("refuge", "via", "path"), "agent.reroute": ("reason", "path"),
    "agent.arrive": ("refuge",), "agent.blocked": ("reason",), "agent.shelter": ("reason",), "agent.distress": ("reason",), "agent.distress_end": (), "agent.victim": ("reason",),
    "house.damage": ("house", "agents", "level"), "agent.observe": ("what",), "agent.verify": ("until",),
    "agent.verify_result": ("result",), "refuge.full": ("refuge",), "llm.incident": ("kind",), "metrics": (), "tick": ("step",),
    "message.lost": ("to", "reason"), "network.down": ("at",), "run.speed": ("scale",),
    "run.end": ("indicators",), "narration": ("text", "source"), "run.paused": (), "run.resumed": (), "command.ack": ("cmd",),
}
VOIX = {"narration": os.getenv("TTS_VOIX", "/app/voix/fr_FR-siwis-medium.onnx"),          # vide : pas de voix (Godot prend alors
        "official.bulletin": os.getenv("TTS_VOIX_MAIRIE", "/app/voix/fr_FR-siwis-medium.onnx")}  # celle de l'ordinateur pour le narrateur)
SORTIE = {"narration": "narration.audio", "official.bulletin": "alerte.audio"}
clients, buf, prod, voix, taches = set(), [], None, {}, set()
ind = Indicators()
last_tick = {}

def valid(ev):
    """Vérifie qu'un événement respecte le contrat alerte.event/1 : schéma connu, champs de l'enveloppe présents, type connu, et champs obligatoires de ce type dans data."""
    if ev.get("schema") not in SCHEMAS or not all(k in ev for k in REQ) or not isinstance(ev["data"], dict): return False
    if ev["type"] not in DATA: return False
    return all(k in ev["data"] for k in DATA[ev["type"]])

def charger_voix():
    """Charge les voix Piper (narrateur, mairie) ; sans elles, la passerelle marche comme avant (pas de message audio)."""
    for typ, chemin in VOIX.items():
        if not chemin or not os.path.exists(chemin): print("voix", typ, ": aucune", flush=True); continue
        try:
            from piper import PiperVoice
            voix[typ] = PiperVoice.load(chemin); print("voix", typ, ":", os.path.basename(chemin), flush=True)
        except Exception as ex: print("voix", typ, "indisponible :", repr(ex)[:120], flush=True)

def a_lire(typ, d):
    """Le texte à dire : la narration telle quelle ; un bulletin sans son en-tête « Mairie, 09:00 : »."""
    if typ == "official.bulletin": return "Message de la mairie de Rive-Claire. " + re.sub(r"^Mairie, [\d:]+ : ", "", d["text"])
    return d["text"]

def dire(typ, texte):
    """Texte -> WAV (octets) avec la voix du type ; heures et mots en capitales réécrits pour être bien lus."""
    texte = re.sub(r"\b0?(\d+) ?[h:] ?(\d\d)\b", lambda m: f"{m[1]} heures" + ("" if m[2] == "00" else f" {m[2]}"), texte)
    texte = re.sub(r"\b[A-ZÉÈÀ]{3,}\b", lambda m: m[0].lower(), texte)             # « FERMÉ » se lit, ne s'épelle pas
    out = io.BytesIO()
    with wave.open(out, "wb") as w: voix[typ].synthesize_wav(texte, w)
    return out.getvalue()

async def narrer(ev):
    """Fait lire une narration ou un bulletin par Piper (dans un fil à part : la passerelle ne s'arrête pas) et l'envoie aux Godot connectés."""
    try: wav = await asyncio.to_thread(dire, ev["type"], a_lire(ev["type"], ev["data"]))
    except Exception as ex: print("texte non lu :", repr(ex)[:120], flush=True); return
    await broadcast({"type": SORTIE[ev["type"]], "run_id": ev["run_id"], "seq": ev["seq"], "wav": base64.b64encode(wav).decode()})

async def broadcast(msg):
    """Envoie un message à tous les Godot connectés ; un client qui ne répond plus est retiré."""
    txt = json.dumps(msg, ensure_ascii=False)
    for c in list(clients):
        try: await c.send(txt)
        except Exception: clients.discard(c)

async def consume():
    """Lit Kafka en continu : un événement invalide part dans alerte.dlq ; sinon il est gardé en mémoire (pour un Godot qui se connecte en cours de run), envoyé aux clients, et les indicateurs recalculés sont publiés (Godot et topic alerte.indicators)."""
    c = AIOKafkaConsumer("alerte.events", bootstrap_servers=KAFKA, group_id=None, auto_offset_reset="earliest", metadata_max_age_ms=5000)
    await c.start()
    async for m in c:
        try:
            ev = json.loads(m.value); assert valid(ev)
        except Exception:
            await prod.send("alerte.dlq", m.value); continue
        if ev["type"] == "run.start": buf.clear(); last_tick.clear()
        if ev["type"] in ("world.tick", "flood.update", "metrics", "tick"): last_tick[ev["type"]] = ev   # un nouveau client n'a besoin que du dernier
        elif ev["type"] != "command.ack": buf.append(ev); del buf[:-4000]
        await broadcast(ev)
        if ev["type"] in voix:
            tk = asyncio.create_task(narrer(ev)); taches.add(tk); tk.add_done_callback(taches.discard)
        out = ind.feed(ev)
        if out is not None:
            msg = {"schema": ev["schema"], "type": "indicator", "run_id": ev["run_id"], "t_sim": ev["t_sim"], "t_proc": int(time.time() * 1000), "agent": None,
                   "data": {**out, "source_seq": ev["seq"], "source_type": ev["type"], "lag_ms": int(time.time() * 1000) - ev["t_proc"]}}
            buf.append(msg); last_tick["indicator"] = msg
            await broadcast(msg); await prod.send("alerte.indicators", json.dumps(msg, ensure_ascii=False).encode(), key=str(ev["run_id"]).encode())

async def handler(ws):
    """Un client Godot se connecte : il reçoit d'abord le run en cours (événements gardés et derniers états), puis chacune de ses commandes est transmise à la simulation sur alerte.commands."""
    clients.add(ws)
    try:
        for ev in list(buf) + [v for k, v in last_tick.items() if k != "indicator"]: await ws.send(json.dumps(ev, ensure_ascii=False))
        async for msg in ws: await prod.send("alerte.commands", msg.encode() if isinstance(msg, str) else msg)
    except Exception: pass
    finally: clients.discard(ws)

async def main():
    """Démarre la passerelle : producteur Kafka, serveur WebSocket sur le port 8765, puis lecture des événements."""
    global prod
    charger_voix()
    prod = AIOKafkaProducer(bootstrap_servers=KAFKA); await prod.start()
    async with websockets.serve(handler, "0.0.0.0", 8765, max_size=8_000_000):
        print("passerelle prête : ws://0.0.0.0:8765", flush=True)
        await consume()

if __name__ == "__main__":
    asyncio.run(main())
