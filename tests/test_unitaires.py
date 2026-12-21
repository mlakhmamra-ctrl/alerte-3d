"""Tests unitaires des briques sans effet de bord : crue, rues, indicateurs, profils, RAG lexical, garde-fous du LLM, contrat d'événements."""
import asyncio
import importlib.util
import os
import random

import pytest
import world
from conftest import RACINE
from indicators import Indicators
import agents
from agents import danger_ignore
from llm import CAUTIOUS, DRIFT
from profiles import FICHE, add_batch, apply_overrides, extra_llm_ids, population
from rag import RAG, stem, toks
from corpus import DOCS


# ---------- monde ----------
def test_heures():
    """Les conversions d'heure (« 09:20 » ↔ 560 minutes) sont justes, et une heure négative devient 00:00."""
    assert world.t_of("09:20") == 560
    assert world.hm(560.9) == "09:20"
    assert world.hm(-5) == "00:00"


@pytest.mark.parametrize("crue", list(world.CRUES))
def test_crue_monte_sans_redescendre_jusqu_au_pic(crue):
    """Pour chaque type de crue, l'eau ne redescend jamais après le débordement et atteint exactement le pic."""
    f = world.Flood(0.75, crue)
    niveaux = [f.level(t) for t in range(540, 600)]
    apres_debordement = [n for t, n in zip(range(540, 600), niveaux, strict=True) if t >= f.t_bank]
    assert apres_debordement == sorted(apres_debordement)
    assert max(niveaux) == pytest.approx(f.peak)


def test_crue_inconnue_devient_rapide():
    """Un type de crue inconnu dans les réglages est remplacé par la crue rapide, sans planter."""
    assert world.Flood(0.75, "tsunami").kind == "rapide"


def test_crue_eclair_plus_rapide_que_lente():
    """La crue éclair monte plus vite que la crue lente."""
    assert world.Flood(0.75, "eclair").info()["rate_max_cm_min"] > world.Flood(0.75, "lente").info()["rate_max_cm_min"]


def test_on_marche_au_sec_sur_le_pont():
    """Sur le tablier du pont, il n'y a jamais d'eau, même au pic."""
    f = world.Flood(0.75, "rapide")
    assert f.depth(0, world.RIVER_Z, 600) == 0.0


@pytest.mark.parametrize(("profondeur", "facteur"), [(0, 1.0), (0.1, 0.7), (0.3, 0.45), (0.4, 0.25), (0.5, 0.0), (2, 0.0)])
def test_ralentissement_dans_l_eau(profondeur, facteur):
    """La marche ralentit avec la hauteur d'eau, et devient impossible à partir de 50 cm."""
    assert world.speed_factor(profondeur) == facteur


def test_chemin_par_le_pont_puis_detour_quand_il_est_ferme():
    """Le plus court chemin vers le gymnase passe par le pont ; s'il est fermé, le chemin passe par le Passage des Hauteurs, plus long."""
    rues = world.Streets()
    p, d = rues.path("PLACE", "GYM")
    assert world.via_of(p) == "pont_central"
    p2, d2 = rues.path("PLACE", "GYM", {world.ekey(*world.BRIDGE)})
    assert world.via_of(p2) == "passage_hauteurs" and d2 > d


def test_sans_escalier_ni_pont_aucun_chemin_vers_le_gymnase():
    """Pour qui ne prend pas d'escaliers, sans le pont il n'existe aucun chemin vers le gymnase."""
    p, d = world.Streets().path("PLACE", "GYM", {world.ekey(*world.BRIDGE)}, avoid_stairs=True)
    assert p is None and d == float("inf")


def test_maison_reliee_au_reseau_de_rues():
    """Une maison ajoutée est reliée aux rues et permet d'atteindre l'école."""
    rues = world.Streets()
    maison = rues.add_home("A99", -44, 36)
    assert rues.path(maison, "ECOLE")[0] is not None


# ---------- profils ----------
def test_population_de_la_fiche():
    """Avec 12 habitants, on obtient exactement A01 à A12, et seuls ceux demandés pensent avec un LLM."""
    pop = population(12, {"A04"}, random.Random(1))
    assert [p["id"] for p in pop] == [f"A{i:02d}" for i in range(1, 13)]
    assert {p["id"] for p in pop if p["engine"] != "rule"} == {"A04"}


def test_population_generee_contacts_valides():
    """Avec 100 habitants, tous les contacts existent, personne n'est son propre contact, et aucun voisin généré n'est isolé."""
    pop = population(100, set(), random.Random(1))
    ids = {p["id"] for p in pop}
    assert len(pop) == 100
    assert all(c in ids and c != p["id"] for p in pop for c in p["contacts"])
    assert all(p["contacts"] for p in pop[12:])                    # personne n'est isolé parmi les voisins générés


def test_population_meme_graine_meme_resultat():
    """La même graine donne exactement la même population."""
    assert population(80, set(), random.Random(3)) == population(80, set(), random.Random(3))


def test_extra_llm_ids():
    """Le choix des voisins LLM supplémentaires : le bon nombre, sans doublon, un sur deux avec le grand modèle ; aucun quand il n'y a que les 12 de la fiche."""
    ids, big = extra_llm_ids(100, 16)
    assert len(ids) == 16 and len(set(ids)) == 16 and big == ids[::2]
    assert extra_llm_ids(12, 5) == ([], [])


def test_reglages_bornes_et_champs_inconnus_ignores():
    """Les réglages de la page admin sont bornés et nettoyés : valeurs hors limites ramenées, champs inconnus et contacts invalides ignorés."""
    pop = population(12, set(), random.Random(1))
    apply_overrides(pop, {"A01": {"trust_off": 9, "mob": "x", "pirate": 1, "engine": "gpt", "contacts": ["A02", "A01", "Z9"], "relay": 3}})
    a = pop[0]
    assert a["trust_off"] == 5 and a["mob"] == FICHE[0]["mob"] and "pirate" not in a and a["engine"] == "rule"
    assert a["contacts"] == ["A02"] and a["relay"] == 1.0


def test_ajout_par_lot():
    """L'ajout d'habitants par lot crée le bon nombre d'identifiants uniques, et un lot invalide ne change rien."""
    pop = population(12, set(), random.Random(1))
    add_batch(pop, {"nombre": 10, "taille_foyer": 3, "moteur": "rule"}, random.Random(2), 1)
    assert len(pop) == 22 and len({p["id"] for p in pop}) == 22
    assert add_batch(pop, {"nombre": "beaucoup"}, random.Random(2), 2) is pop and len(pop) == 22


# ---------- indicateurs ----------
def ev(typ, agent=None, t=545.0, **data):
    """Fabrique un petit événement de test (type, habitant, heure, données)."""
    return {"type": typ, "agent": agent, "t_sim": t, "data": data}


def test_contexte_commun_et_arrivees():
    """Contexte commun, exactitude sur le pont, arrivées, délai de départ et charge du refuge sont calculés comme attendu."""
    ind = Indicators()
    ind.feed(ev("run.start", n_agents=2, refuges=[{"id": "gymnase", "cap": 12}], agents=[{"famille": "F1"}, {"famille": "F2"}]))
    ind.feed(ev("world.truth", bridge="ferme", danger=True, refuges=["gymnase"]))
    out = ind.feed(ev("agent.belief", "A01", bridge="ferme", refuge="gymnase", danger=True, risk=90))
    assert out["common_context"] == 0.5 and out["exact_bridge"] == 0.5
    ind.feed(ev("agent.depart", "A01", t=550.0, refuge="gymnase", via="passage_hauteurs", path=[]))
    out = ind.feed(ev("agent.arrive", "A01", t=556.0, refuge="gymnase"))
    assert out["safe"] == 1 and out["depart_delay_avg"] == 10.0 and out["refuge_load"]["gymnase"] == [1, 12]


def test_world_tick_ne_publie_pas_d_indicateur():
    """Un world.tick (positions) ne déclenche pas de nouvel indicateur, pour ne pas inonder Godot."""
    ind = Indicators()
    assert ind.feed(ev("world.tick", level=0, agents=[{"id": "A01", "wet": 2.0}])) is None


def test_relais_de_rumeur_compte_jusqu_a_la_correction():
    """Les relais de la rumeur sont comptés jusqu'à sa correction, et la correction est détectée."""
    ind = Indicators()
    ind.feed(ev("run.start", n_agents=1, refuges=[], agents=[]))
    ind.feed(ev("rumor", text="", claim="ferme", targets=["A01"], msg_ids=["m1"]))
    ind.feed(ev("agent.say", "A01", kind="relais", msg_id="m2", parent="m1", origin="anonyme", canaux={}))
    ind.feed(ev("agent.say", "A02", kind="correction", msg_id="m3", parent="m2", origin="mairie", canaux={}))
    out = ind.feed(ev("agent.say", "A03", kind="relais", msg_id="m4", parent="m2", origin="anonyme", canaux={}))
    assert out["rumor_relays_before_correction"] == 2 and out["rumor_corrected"]


def test_en_danger_compte_ceux_qui_s_en_sont_sortis():
    """Un habitant sorti du danger n'est plus « en danger », mais reste compté parmi les exposés."""
    ind = Indicators()
    ind.feed(ev("run.start", n_agents=2, refuges=[], agents=[]))
    ind.feed(ev("agent.distress", "A01", reason="dehors dans 31 cm d'eau", depth=0.31))
    out = ind.feed(ev("agent.distress_end", "A01"))
    assert out["distress"] == 0 and out["exposed"] == 1


# ---------- RAG lexical ----------
def test_normalisation():
    """La racine des mots et le découpage du RAG lexical fonctionnent (accents, majuscules, mots vides)."""
    assert stem("inondations") == "inond"
    assert "pont" in toks("Le Pont est FERMÉ") and "le" not in toks("le pont")


def test_rag_lexical_trouve_le_pont():
    """La question sur le pont retrouve d'abord un document sur le pont, et la deuxième fois la réponse vient du cache."""
    kb = RAG(DOCS, mode="lexical")
    res = asyncio.run(kb.search("le pont central est-il fermé ?", 3))
    assert res and res[0]["doc"]["site"] == "pont"
    asyncio.run(kb.search("le pont central est-il fermé ?", 3))
    assert kb.hits == 1                                             # deuxième fois : depuis le cache


# ---------- garde-fous du LLM ----------
@pytest.mark.parametrize("txt", ["En tant qu'IA je ne peux pas", "As an AI language model", "je suis un assistant"])
def test_sortie_de_role_detectee(txt):
    """Les sorties de rôle du LLM (« en tant qu'IA… ») sont détectées, en français et en anglais."""
    assert DRIFT.search(txt)


def test_posture_d_assistant_detectee():
    """Une posture d'assistant prudent est détectée, mais une vraie réponse d'habitant ne l'est pas."""
    assert CAUTIOUS.search("Je ne suis pas en mesure de répondre, appelez le 112")
    assert not DRIFT.search("Je pars au gymnase par le passage, la mairie l'a dit à 09:05.")


@pytest.mark.parametrize("danger, eau, signale", [
    (False, 0.30, True),     # 30 cm d'eau et « pas de danger » : signalé (cas de Voisin 79 dans la scène à 100)
    (False, 0.60, True),
    (False, 0.29, False),    # sous le seuil : pas de signalement
    (True, 0.60, False),     # il croit au danger : cohérent
    (False, 0.0, False),
])
def test_danger_ignore_signale(danger, eau, signale):
    """Le garde-fou danger_ignored signale « pas de danger » avec 30 cm d'eau ou plus, et seulement dans ce cas."""
    assert danger_ignore(danger, eau) is signale


# ---------- réflexes face à l'eau ----------
def habitant(id_="A01", danger=False):
    """Fabrique un habitant minimal pour tester les réflexes face à l'eau, sans créer de monde."""
    a = agents.Agent.__new__(agents.Agent)
    a.id, a.danger, a.node, a.state, a.going_home = id_, danger, "N1", "walking", True
    a.temeraire = agents.REGLES_EAU == "realiste" and agents.trait(id_ + ":temeraire", agents.TEMERAIRE_PCT)
    return a


def test_qui_ne_croit_pas_au_danger_entre_plus_loin_dans_l_eau(monkeypatch):
    """Avec REGLES_EAU=realiste, un habitant prudent qui ne croit pas au danger s'avance jusqu'aux seuils de déni ; s'il y croit, il garde les seuils prudents."""
    monkeypatch.setattr(agents, "REGLES_EAU", "realiste")
    prudent = next(i for i in range(1, 100) if not agents.trait(f"A{i:02d}:temeraire", agents.TEMERAIRE_PCT))
    assert habitant(f"A{prudent:02d}", danger=True).water_limits() == (agents.SAFE_DEPTH, agents.DANGER_DEPTH)
    assert habitant(f"A{prudent:02d}", danger=False).water_limits() == (agents.DENIAL_DEPTH, agents.DENIAL_SHELTER)


def test_temeraire_entre_dans_l_eau_meme_en_croyant_au_danger(monkeypatch):
    """Environ 10 % des habitants sont téméraires, et un téméraire s'avance dans l'eau même s'il croit au danger."""
    monkeypatch.setattr(agents, "REGLES_EAU", "realiste")
    ids = [f"A{i:02d}" for i in range(1, 101)]
    temeraires = [i for i in ids if agents.trait(i + ":temeraire", agents.TEMERAIRE_PCT)]
    assert 3 <= len(temeraires) <= 20                                # environ 10 % des habitants
    assert habitant(temeraires[0], danger=True).water_limits() == (agents.DENIAL_DEPTH, agents.DENIAL_SHELTER)


def test_reflexes_prudents_comme_avant(monkeypatch):
    """Avec REGLES_EAU=prudent, on retrouve exactement l'ancien comportement (seuils prudents, toujours un étage)."""
    monkeypatch.setattr(agents, "REGLES_EAU", "prudent")
    a = habitant(danger=False)
    assert a.water_limits() == (agents.SAFE_DEPTH, agents.DANGER_DEPTH)
    assert a.shelter_nearby() == "" and not a.flat_shelter and a.state == "sheltered"


def test_batiment_de_plain_pied_tirage_fixe(monkeypatch):
    """Le tirage des bâtiments de plain-pied est le même à chaque run, et touche environ 30 % des bâtiments."""
    monkeypatch.setattr(agents, "REGLES_EAU", "realiste")
    tirages = [habitant(f"A{i:02d}").shelter_nearby() != "" for i in range(1, 101)]
    assert tirages == [habitant(f"A{i:02d}").shelter_nearby() != "" for i in range(1, 101)]   # même résultat à chaque run
    assert 15 <= sum(tirages) <= 45                                  # environ 30 % des bâtiments


# ---------- contrat d'événements (passerelle) ----------
def test_contrat_evenements():
    """La passerelle accepte un événement conforme au contrat et refuse un champ manquant, un type inconnu ou une autre version du schéma."""
    pytest.importorskip("websockets")
    pytest.importorskip("aiokafka")
    spec = importlib.util.spec_from_file_location("passerelle", os.path.join(RACINE, "gateway", "main.py"))
    passerelle = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(passerelle)
    valid = passerelle.valid
    bon = {"schema": "alerte.event/1", "run_id": "r", "seq": 1, "type": "agent.arrive", "t_sim": 560, "t_proc": 0, "data": {"refuge": "gymnase"}}
    assert valid(bon)
    assert not valid({**bon, "data": {}})
    assert not valid({**bon, "type": "agent.teleport"})
    assert not valid({**bon, "schema": "alerte.event/2"})


# ---------- supervision OpenJev ----------
REPONSE = {"croyance": {"pont_central": "inconnu", "refuge": "ecole", "danger_imminent": True}, "risque": 60, "action": "partir",
           "itineraire": "aucun", "justification": "l'eau monte", "message": ""}


class FauxLLM:
    """Client LLM factice : un superviseur OpenJev qui répond tout de suite, et un LLM d'habitant qui répond après `lent` secondes."""
    def __init__(s, confiance, lent=0.0, action_llm="rester"):
        """Confiance d'OpenJev, retard du LLM (s) et action qu'il choisit."""
        from llm import Stats
        s.sup, s.seuil, s.delai, s.stats = True, .35, .2, Stats()
        s.confiance, s.lent, s.action_llm = confiance, lent, action_llm

    async def superviser(s, tier, state, schema):
        """Réponse immédiate d'OpenJev, avec sa confiance."""
        return {**REPONSE, "_confiance": s.confiance, "_api": "openjev", "_model": "laya-1.0"}

    async def ask(s, agent, tier, system, user, schema):
        """Réponse du LLM de l'habitant après `lent` secondes."""
        await asyncio.sleep(s.lent)
        return {**REPONSE, "action": s.action_llm, "_api": "local", "_model": "qwen2.5:7b"}


class FauxMonde:
    """Monde factice : juste le client LLM, la scène et la liste des incidents publiés."""
    def __init__(s, llm):
        """Monde vide autour du client LLM factice."""
        s.llm, s.scene, s.incidents = llm, set(), []

    async def incident(s, a, kind, detail):
        """Garde le type de chaque incident publié."""
        s.incidents.append(kind)


def decider(llm):
    """Fait décider un habitant LLM (A20) avec ce client factice ; renvoie la décision et les incidents."""
    a = agents.Agent.__new__(agents.Agent)
    a.id, a.kind, a.inbox_read, a.bridge_seen, a.water_seen = "A20", "big", [], False, 0.0
    a.system_prompt = lambda w: "Tu es Voisin 20. Ta confiance dans les alertes officielles est de 3/5."
    w = FauxMonde(llm)
    return asyncio.run(a.decider_llm(w, "Il est 09:10.\nTa famille : personne.")), w


@pytest.mark.parametrize("confiance, lent, mode, action", [
    (.6, 0.0, "openjev_seul", "partir"),        # OpenJev sûr de lui : le LLM n'est pas appelé
    (.2, 0.0, "escalade", "rester"),            # pas assez sûr : le LLM de l'habitant décide
    (.2, 1.0, "secours_openjev", "partir"),     # LLM en retard : la réponse d'OpenJev est appliquée, sans attendre
])
def test_supervision_openjev(confiance, lent, mode, action):
    """Supervision OpenJev : décide seul s'il est sûr, passe la main au LLM sinon, et remplace un LLM en retard."""
    d, w = decider(FauxLLM(confiance, lent))
    assert d["supervision"]["mode"] == mode and d["action"] == action
    assert len(w.llm.stats.dec_lat) == 1 and w.llm.stats.dec_lat[0] < 900      # jamais plus que le délai (0,2 s) + marge
    assert ("llm_retard" in w.incidents) == (mode == "secours_openjev")


def test_regle_stricte_personne_ne_marche_dans_l_eau(monkeypatch):
    """REGLES_EAU=strict : même sans croire au danger, un habitant refuse une rue à 5 cm d'eau et s'abrite dès 5 cm."""
    monkeypatch.setattr(agents, "REGLES_EAU", "strict")
    assert habitant(danger=False).water_limits() == (agents.STRICT_DEPTH, agents.STRICT_SHELTER) == (0.05, 0.05)


# ---------- étude contrôlée règles / LLM ----------
def test_test_apparie_exact():
    """Le test des signes apparié de tools/etude_parametres.py donne les p exacts : 10 graines toutes dans le même sens -> 2/1024 ;
    aucun écart -> 1 ; écarts qui se compensent -> 1."""
    spec = importlib.util.spec_from_file_location("etude", os.path.join(RACINE, "tools", "etude_parametres.py"))
    etude = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(etude)
    assert etude.test_apparie([0] * 10, [1] * 10) == pytest.approx(2 / 1024)
    assert etude.test_apparie([3, 4, 5], [3, 4, 5]) == 1.0
    assert etude.test_apparie([0, 0], [1, -1]) == 1.0
    assert 0.05 < etude.test_apparie([0, 0, 0, 0, 0], [1, 2, -1, 3, 1]) < 1


def test_ic95_et_holm():
    """Intervalle de Student à 95 % (cas calculable à la main) et correction de Holm (exemple classique, ordre d'origine gardé)."""
    spec = importlib.util.spec_from_file_location("etude", os.path.join(RACINE, "tools", "etude_parametres.py"))
    etude = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(etude)
    assert etude.ic95([1, 3]) == "+2.00 [-10.71 ; +14.71]"            # moyenne 2, écart-type √2, t(1) = 12,706 : 12,706 × √2 / √2
    assert etude.ic95([5, 5, 5]) == "+5.00 [+5.00 ; +5.00]"
    corr = [round(c, 3) for _, c in etude.holm([0.01, 0.04, 0.03, 0.005])]
    assert corr == [0.03, 0.06, 0.06, 0.02]
