"""Écrit docs/corpus.md : le corpus fictif du monde de Rive-Claire, lu dans le code de la simulation.
Les documents viennent de sim/corpus.py (base du RAG), les habitants de sim/profiles.py (la fiche ALERTE).
Le fichier est généré : on modifie le code, puis on relance   python tools/exporter_corpus.py"""
import os
import sys

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(RACINE, "sim"))
os.environ["MONDE"] = "etendu"                     # le monde par défaut : la fiche + les quartiers Ouest et Est

from corpus import DOCS  # noqa: E402
from profiles import CANAUX_FICHE, DEPENDANTS_FICHE, FICHE  # noqa: E402

ETENDU = {"plan-05", "refuge-05", "refuge-06", "refuge-07"}   # ajoutés par sim/corpus.py quand MONDE=etendu
MOTEUR = {"rule": "règles", "big": "grand LLM", "small": "petit LLM"}


def cellule(texte):
    """Rend un texte sûr dans une case de tableau Markdown (« | » échappé, pas de retour à la ligne)."""
    return str(texte).replace("|", "\\|").replace("\n", " ")


def main():
    """Écrit docs/corpus.md : les documents du quartier (dont les faux), les douze habitants de la fiche et les événements scénarisés."""
    base = [d for d in DOCS if d["id"] not in ETENDU]
    faux = [d for d in DOCS if not d["reliable"]]
    lignes = [
        "# Corpus fictif de Rive-Claire",
        "",
        "> Fichier généré par `python tools/exporter_corpus.py` à partir de [sim/corpus.py](../sim/corpus.py) et",
        "> [sim/profiles.py](../sim/profiles.py). Ne pas le modifier à la main : modifier le code, puis relancer le script.",
        "",
        "Rive-Claire est un quartier **inventé**. Tout ce qui suit est fictif : lieux, habitants, bulletins, archives. Ce corpus",
        "est le monde que connaissent les habitants : les agents LLM le consultent par le RAG (nœud `se_souvenir` du graphe),",
        "dans PostgreSQL (`memoire.document`, recherche plein texte et pgvector) ou en mémoire (`sim/rag.py`).",
        "",
        f"- **{len(DOCS)} documents** ({len(base)} pour le plan de la fiche, {len(DOCS) - len(base)} de plus pour le monde étendu, "
        "réglage `MONDE=etendu` par défaut) ;",
        f"- **{len(faux)} documents volontairement faux ou périmés** (`fiable = non`) : un bon agent vérifie la source et la date ;",
        "- le champ `sujet` sert seulement à évaluer la recherche (`sim/eval_rag.py`), jamais à filtrer.",
        "",
        "## 1. Les documents du quartier",
        "",
        "| id | lieu | sujet | année | source | fiable | texte |",
        "|---|---|---|---|---|---|---|",
    ]
    for d in DOCS:
        lignes.append(f"| `{d['id']}` | {d['site']} | {d['topic']} | {d['year']} | {cellule(d['source'])} | "
                      f"{'oui' if d['reliable'] else '**non**'} | {cellule(d['text'])} |")
    lignes += [
        "",
        "## 2. Les douze habitants de la fiche",
        "",
        "Chaque phrase « situation » de la fiche est traduite en paramètres explicites (choix de maquette, discutables et",
        "réglables dans `admin/index.html`). Au-delà de 12 (`N_AGENTS`), des voisins sont générés par `sim/profiles.py`.",
        "",
        "| id | nom | situation | moteur | seuil de risque | confirmations | préparation (min) | confiance mairie / voisins | contacts | canaux | à charge | souvenir initial |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for p in FICHE:
        lignes.append(
            f"| {p['id']} | {p['name']} | {cellule(p['situation'])} | {MOTEUR[p['engine']]} | {p['threshold']} | {p['needs_conf']} | "
            f"{p['prep']} | {p['trust_off']}/5 · {p['trust_nb']}/5 | {', '.join(p['contacts'])} | "
            f"{', '.join(CANAUX_FICHE.get(p['id'], []))} | {', '.join(DEPENDANTS_FICHE.get(p['id'], [])) or '·'} | "
            f"{cellule(' '.join(p.get('memory', []))) or '·'} |")
    lignes += [
        "",
        "## 3. Les événements scénarisés",
        "",
        "Les messages qui entrent dans le monde pendant un run, en plus de ceux que s'écrivent les habitants :",
        "",
        "| événement | heure par défaut | réglage | contenu |",
        "|---|---|---|---|",
        "| bulletin de vigilance de la mairie | 09:00 | · | « vigilance crue. La rivière va monter ce matin. Préparez-vous à partir vers un refuge. » |",
        "| bulletin d'évacuation de la mairie | 09:30 | `UPDATE_AT` | évacuation des Quais, état réel du pont à cette heure, refuges à rejoindre |",
        "| rumeur anonyme | 09:20 | `RUMOR_AT`, `RUMOR_TO` | « Le Pont Central est fermé, il ne faut plus passer par là ! » si le pont est ouvert, « … rouvert » sinon ; fausse ou vraie selon l'heure et le `SCENARIO` |",
        "| fermeture du pont | 09:20 en `pont_ferme` | `SCENARIO` | le Pont Central devient infranchissable |",
        "| panne du réseau mobile | aucune | `PANNE_RESEAU` | le téléphone et le groupe du quartier ne passent plus ; la radio et la voix restent |",
        "",
        "Ces événements peuvent aussi être injectés en direct depuis Godot (touches A, U, B, K) : voir [evenements.md](evenements.md).",
        "",
    ]
    chemin = os.path.join(RACINE, "docs", "corpus.md")
    with open(chemin, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lignes))
    print(f"{chemin} : {len(DOCS)} documents, {len(FICHE)} habitants")


if __name__ == "__main__":
    main()
