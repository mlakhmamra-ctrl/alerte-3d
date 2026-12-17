# Enregistrer une scène et comprendre les décisions d'un agent

Objectif : observer un habitant pendant toute la crue et pouvoir dire, pour chaque décision, **pourquoi il a fait
ça et pas autre chose**. Le JSONL normal garde l'action et une justification courte. Il ne garde ni ce que l'habitant
savait, ni le calcul qui a mené à la décision, ni les actions qu'il a écartées. L'enregistrement de scène ajoute tout cela.

## 1. Enregistrer

Dans `.env`, nommez les habitants à suivre, puis lancez un run comme d'habitude :

```
SCENE=A04,A06,A09          # ou SCENE=all (tous les habitants : fichier beaucoup plus lourd)
```

Chaque `agent.think` de ces habitants porte alors un champ `scene` :

| champ | contenu |
|---|---|
| `etat`, `eau_vue_cm`, `montee_cm_min`, `reseau` | sa situation **avant** de décider |
| `croyance_avant` | ce qu'il croyait (pont, refuge, danger, risque) avant ce tour |
| `messages` | ses 8 derniers messages lus : heure, expéditeur, source d'origine, canal, texte, confiance qu'il leur accorde |
| `famille`, `contacts_partis`, `souvenirs` | son foyer, ses contacts déjà partis, ses derniers souvenirs |
| `regles` | le raisonnement des règles refait à cet instant : sources du risque, conditions de départ une à une, action choisie, et **pour chaque autre action, la raison de son rejet** |
| `llm` (agents LLM) | le prompt système, le prompt exact, la réponse brute du modèle, et si elle a été acceptée |

Pour un agent LLM, `regles` sert de **contrefactuel** : ce qu'aurait fait un habitant à règles avec le même profil et
les mêmes informations. On voit ainsi précisément où le LLM s'écarte des règles.

Sans `SCENE`, rien ne change : les événements sont identiques et les empreintes des tests de non-régression aussi.

## 2. Expliquer

```
python tools/expliquer_scene.py data/runs/<run>.jsonl --liste          # habitants du run, lesquels sont suivis
python tools/expliquer_scene.py data/runs/<run>.jsonl A04              # le récit, dans le terminal
python tools/expliquer_scene.py data/runs/<run>.jsonl A04 A06 --prompt -o docs/scenes/ma_scene.md
```

Pour chaque décision, le récit donne : l'heure, le chemin suivi dans le graphe LangGraph, la justification, ce que
l'habitant savait, les nouveaux messages, le calcul du risque, les conditions de départ (✅ / ❌), le refuge visé, les
actions écartées et leur raison, ce que le RAG lui a rappelé et, pour un LLM, sa réponse brute. Les actions réelles qui
suivent (préparation, départ, demi-tour, arrivée, messages envoyés) s'intercalent dans l'ordre. Les tours identiques
sont regroupés (`--tout` pour les voir). Un bilan final compte les décisions du LLM qui s'écartent des règles.

L'outil marche aussi sur les anciens runs sans `SCENE`, avec seulement la justification, le risque et le RAG.

## 3. Comment lire une décision

**Agent à règles.** Le risque perçu combine quatre sources : l'alerte officielle (niveau × confiance dans la mairie),
les messages des voisins (niveau × confiance dans l'expéditeur), l'eau vue, et les voisins partis. La plus forte compte
entière, les autres pour 30 %. L'habitant part si **toutes** les conditions de son profil sont remplies : risque ≥ seuil,
assez de confirmations de sources différentes et, pour certains, une observation locale. Un profil « vérificateur »
appelle d'abord le poste municipal s'il a reçu une information non officielle sur le pont.

**Agent LLM.** Le LLM choisit l'action, et le code ne garde la main que sur ce qui est possible. Une action impossible
dans l'état de l'habitant est **ignorée sans erreur**, et l'outil la signale par « ⚠️ Action sans effet ».

## 4. Les scènes enregistrées : la rumeur

Deux simulations versionnées, rejouables sans LLM :

- **30 habitants, dont 2 avec un LLM** (`data/runs/scene_rumeur.jsonl`, run `91790093`), montrée de deux façons :
  **par les yeux d'un habitant** (`scripts/scene.bat agent`, Adam, avec une explication à chaque nouvelle décision) et
  **en vue générale expliquée** (`scripts/scene.bat 30`, sept moments, avec Adam, Inès et Maya).
  Guide et résultats des tests : [docs/scenes/scene_rumeur.md](scenes/scene_rumeur.md).
- **100 habitants, dont 20 avec un LLM** (`data/runs/scene_rumeur_100.jsonl`, run `1d362120`), en vue générale expliquée
  (`scripts/scene.bat`). Protocole et résultats : [docs/scenes/scene_rumeur_100.md](scenes/scene_rumeur_100.md).

Pour expliquer une autre simulation en vue générale, écrivez les textes dans un fichier JSON, puis utilisez
`python tools/rejouer_3d.py <run>.jsonl --explications <fichier>.json --godot <Godot.exe>` :

```
{"run": "<run_id>", "moments": [{"heure": "09:10", "agent": "A06", "texte": "..."}]}
```
