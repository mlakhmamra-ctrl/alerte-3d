"""Narrateur (sim/narrateur.py) : il ne raconte que des faits publiés par la simulation, et refuse un chiffre inventé par le LLM."""
import asyncio

from narrateur import Narrateur


class FauxLLM:
    """LLM de test : renvoie toujours la même phrase."""
    def __init__(self, texte):
        """Retient la phrase à renvoyer."""
        self.texte = texte

    async def ask(self, agent, tier, system, user, schema, check_fields=()):
        """Répond comme llm.LLM.ask : un dict avec le texte et le modèle utilisé."""
        return {"texte": self.texte, "_model": "faux", "_latency_ms": 1}


def ev(typ, agent=None, **data):
    """Un événement minimal, comme la simulation les publie."""
    return {"type": typ, "agent": agent, "data": data}


def narrateur(llm=None):
    """Un narrateur qui a vu le début d'un run, une rumeur et deux départs."""
    n = Narrateur(llm=llm)
    n.feed(ev("run.start", n_agents=100, llm_agents=["A04"], t_start=540,
              agents=[{"id": "A04", "name": "Hugo"}, {"id": "A06", "name": "Léa"}], refuges=[{"id": "ecole", "name": "École des Tilleuls", "cap": 7}]))
    n.feed(ev("rumor", text="Le Pont Central est fermé", true=False))
    n.feed(ev("agent.depart", "A04", refuge="ecole"))
    n.feed(ev("agent.depart", "A06", refuge="ecole"))
    return n


def test_sans_llm_phrase_modele_avec_les_faits():
    """Sans LLM : la phrase du modèle reprend les faits et les chiffres réels."""
    n = narrateur()
    assert n.pret(550)                                   # la rumeur est un fait marquant
    d = asyncio.run(n.raconter(550))
    assert d["source"] == "modele" and "rumeur" in d["text"]          # le fait le plus important d'abord, en une phrase
    assert "2 habitants sont partis" in d["faits"][-1]                 # le bilan reste dans les faits enregistrés
    n.feed(ev("bridge.closed"))
    assert not n.pret(552) and n.pret(555)                             # un moment fort attend : au plus une narration toutes les 5 minutes
    asyncio.run(n.raconter(555))
    assert not n.pret(564) and n.pret(565)                             # rien de nouveau : on reparle 10 minutes plus tard


def test_llm_fidele_accepte():
    """Une phrase du LLM qui n'emploie que des chiffres présents dans les faits est gardée."""
    d = asyncio.run(narrateur(FauxLLM("Une rumeur anonyme, et fausse, se répand dans le quartier.")).raconter(550))
    assert d["source"] == "llm" and d["model"] == "faux"


def test_llm_chiffre_invente_refuse():
    """Un chiffre absent des faits (ici 37) : la phrase du LLM est rejetée, on garde la phrase du modèle."""
    n = narrateur(FauxLLM("37 habitants fuient déjà vers l'école."))
    d = asyncio.run(n.raconter(550))
    assert d["source"] == "modele" and "37" not in d["text"] and n.repli == 1
