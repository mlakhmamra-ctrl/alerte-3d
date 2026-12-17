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


def ev(typ, agent=None, t_sim=545.0, **data):
    """Un événement minimal, comme la simulation les publie (à 9 h 05 par défaut)."""
    return {"type": typ, "agent": agent, "t_sim": t_sim, "data": data}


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
    """Sans LLM : la phrase du modèle reprend les faits ; rythme des narrations."""
    n = narrateur()
    assert n.pret(550)                                   # la rumeur est un fait marquant
    d = asyncio.run(n.raconter(550))
    assert d["source"] == "modele" and "rumeur" in d["text"]          # le fait le plus important d'abord, en une phrase
    assert "2 habitants sont partis" in d["faits"][-1]                 # le bilan reste dans les faits enregistrés
    n.feed(ev("bridge.closed"))
    assert not n.pret(551) and n.pret(552)                             # un moment fort attend : au plus une narration toutes les 2 minutes
    n.derniere_reel = 100.0
    assert not n.pret(552, reel=110.0) and n.pret(552, reel=121.0)  # et au moins 20 s réelles entre deux phrases
    asyncio.run(n.raconter(552))
    assert not n.pret(561) and n.pret(562)                             # rien de nouveau : on reparle 10 minutes plus tard


def test_llm_fidele_accepte():
    """Une phrase du LLM qui n'emploie que des chiffres présents dans les faits est gardée."""
    d = asyncio.run(narrateur(FauxLLM("Une rumeur anonyme, et fausse, se répand dans le quartier.")).raconter(550))
    assert d["source"] == "llm" and d["model"] == "faux"


def test_llm_chiffre_invente_refuse():
    """Un chiffre absent des faits (ici 37) : la phrase du LLM est rejetée, on garde la phrase du modèle."""
    n = narrateur(FauxLLM("37 habitants fuient déjà vers l'école."))
    d = asyncio.run(n.raconter(550))
    assert d["source"] == "modele" and "37" not in d["text"] and n.repli == 1


def test_regard_annonce_par_les_yeux_de_qui():
    """Vue par les yeux (touche V) : la phrase reprend l'état réel de l'habitant."""
    class A:
        """Un habitant minimal."""
        id, name, kind, state, refuge, bridge = "A10", "Omar", "rule", "walking", "gymnase", "ouvert"
    d = Narrateur().regard(A(), {"gymnase": {"name": "Gymnase des Hauteurs"}})
    assert d["regard"] == "A10" and d["text"].startswith("Nous voyons maintenant par les yeux d'Omar")
    assert "en route vers Gymnase des Hauteurs" in d["text"] and "croit le Pont Central ouvert" in d["text"]


def test_presentation_fiche_indicateurs_conclusion():
    """Présentation du run (paramètres, run réel), fiche d'un habitant citée mot pour mot, paliers des indicateurs, conclusion chiffrée."""
    n = Narrateur()
    n.feed(ev("run.start", n_agents=3, mode="async", t_start=540, refuges=[{"id": "ecole", "name": "École des Tilleuls", "cap": 7}],
              agents=[{"id": "A04", "name": "Hugo", "kind": "big", "model": "qwen2.5:7b"}, {"id": "A05", "name": "Léa", "kind": "rule"},
                      {"id": "A06", "name": "Noé", "kind": "rule"}]))
    assert n.intro.startswith("Run réel, pas un rejeu. 3 habitants, dont 1 qui raisonnent avec un LLM, Qwen 2.5 de 7 milliards")
    assert "2 qui suivent des règles" in n.intro and "mode asynchrone" in n.intro
    n.feed(ev("agent.think", "A04", action="partir", why="La mairie demande d'évacuer", decider="big"))

    class A:
        """Un habitant minimal."""
        id, name, kind, why = "A04", "Hugo", "big", "?"
        mem = [(540, "bulletin de la mairie", set()), (541, "reçoit de Léa : « je pars »", set())]
    d = n.fiche(A())
    assert d["fiche"] == "A04" and "2 souvenirs" in d["text"] and "« reçoit de Léa : « je pars » »" in d["text"]
    assert "partir, prise par le grand modèle" in d["text"] and "« La mairie demande d'évacuer »" in d["text"]
    ind = {"common_context": .6, "convergence_refuge": .2, "common_context_avg": .41, "safe": 1, "exact_bridge": .21, "truth": {"bridge": "ferme"}}
    n.indic = lambda: ind
    n.paliers_indic(); n.paliers_indic()
    assert [f[1] for f in n.faits if "contexte commun atteint 60 %" in f[1]] and len(n.faits) == 1     # un palier n'est dit qu'une fois
    n.feed(ev("agent.arrive", "A04", refuge="ecole"))
    c = n.conclusion()["text"]
    assert "1 habitants sur 3" in c and "sans aucune victime" in c and "41 %" in c and "100 % des habitants LLM et 0 % des habitants à règles" in c
    assert "Le Pont Central est fermé, mais seuls 21 % des habitants le savent" in c


def test_fait_perime_pas_raconte():
    """En accéléré : un fait vieux de plus de 10 min simulées n'est plus dit (« le pont vient de fermer » à 9 h 57 serait faux)."""
    n = narrateur()
    n.feed(ev("bridge.closed", t_sim=560.0))
    assert n.pret(565) and asyncio.run(n.raconter(565, sans_llm=True))["text"].startswith("À 9 h 20, le Pont Central ferme")
    n.feed(ev("bridge.closed", t_sim=560.0))
    n.faits = [(i, f, t, r - 60) for i, f, t, r in n.faits]           # 60 s réelles et 37 min simulées plus tard : périmé
    assert not [f for f in asyncio.run(n.raconter(597))["faits"] if "Pont Central" in f]
