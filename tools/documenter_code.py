"""Écrit docs/explication_du_code.md : pour chaque fichier de code du projet, son rôle puis chacune de ses fonctions et à
quoi elle sert. Tout est lu dans le code lui-même (docstrings Python, commentaires « ## » de Godot, commentaires « -- » du
SQL, en-têtes des shaders et des scripts) : la documentation reste fidèle au code. Ce fichier est une aide locale, non
versionnée (.gitignore). Dans la CI, seul --verifier est lancé : il garantit que chaque fonction a son explication.

    python tools/documenter_code.py          -> écrit le fichier
    python tools/documenter_code.py --verifier  -> échoue si une fonction n'a pas d'explication"""
import ast, glob, os, re, sys

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SORTIE = os.path.join(RACINE, "docs", "explication_du_code.md")

DOSSIERS = [
    ("sim", "La simulation", "Le cœur du projet : le quartier, la crue, les habitants et leurs décisions. Tourne dans le conteneur `sim`.",
     ["sim/main.py", "sim/agents.py", "sim/graphe.py", "sim/llm.py", "sim/world.py", "sim/profiles.py", "sim/corpus.py", "sim/rag.py",
      "sim/memoire_pg.py", "sim/indicators.py", "sim/eval_rag.py"]),
    ("gateway", "La passerelle", "Relie Kafka à Godot par WebSocket, dans les deux sens.", ["gateway/main.py"]),
    ("godot", "La scène 3D (Godot)", "Montre ce que la simulation publie ; ne décide rien.",
     ["godot/main.gd", "godot/world_builder.gd", "godot/agent_view.gd", *sorted(glob.glob("godot/shaders/*.gdshader", root_dir=RACINE))]),
    ("spark", "Spark", "Analyse de tous les runs en lot, et agrégats en direct sur Kafka.", ["spark/commun.py", "spark/analyse_spark.py", "spark/flux_spark.py"]),
    ("postgres", "PostgreSQL", "La mémoire des habitants (individuelle, partagée, collective) et le RAG en SQL, puis les démos.",
     sorted(glob.glob("postgres/*.sql", root_dir=RACINE))),
    ("tools", "Les outils", "Scripts lancés à la main : rejeu dans Godot, explications, études, faux LLM, documentation.",
     sorted(glob.glob("tools/*.py", root_dir=RACINE))),
    ("tests", "Les tests", "Lancés par `python -m pytest` et à chaque push (intégration continue).", sorted(glob.glob("tests/*.py", root_dir=RACINE))),
    ("scripts", "Les scripts de lancement", "Raccourcis Windows et Mac/Linux.",
     ["lancer.bat", "lancer.sh", *sorted(glob.glob("scripts/*.bat", root_dir=RACINE))]),
]

INTRO = """# Explication du code d'ALERTE 3D

> Fichier **généré** par `python tools/documenter_code.py` à partir des explications écrites dans le code (docstrings
> Python, commentaires `##` de Godot, commentaires `--` du SQL). Ne pas le modifier à la main : modifier le code, puis
> relancer l'outil. Le rôle de chaque dossier et de chaque fichier, et pourquoi il existe, est dans
> [guide_des_fichiers.md](guide_des_fichiers.md) ; ce fichier-ci explique **ce que fait chaque fonction**.

## Comment le code s'enchaîne

1. **`sim/main.py`** crée un `World` (un run) : le quartier (`sim/world.py`), la crue, les habitants (`sim/profiles.py`,
   `sim/agents.py`). L'horloge avance de 09:00 à 10:00 ; la mairie, la rumeur et la fermeture du pont arrivent à leur heure.
2. Quand un habitant doit réfléchir, il passe par le **graphe LangGraph** de `sim/graphe.py` :
   `observer → regles` (habitant à règles) ou `observer → se_souvenir → decider → croire` (agent LLM), puis `agir`.
   `se_souvenir` interroge le RAG (`sim/memoire_pg.py` dans PostgreSQL, ou `sim/rag.py` en mémoire vive) ;
   `decider` appelle le LLM (`sim/llm.py`) ; si la réponse est inutilisable, le graphe repasse par `regles`.
3. Tout ce qui arrive devient un **événement** JSON (`World.emit`) : écrit dans `data/runs/<run>.jsonl`, envoyé sur Kafka,
   copié dans PostgreSQL, et compté par `sim/indicators.py`.
4. **`gateway/main.py`** lit Kafka, vérifie le contrat de chaque événement, recalcule les indicateurs et envoie tout à
   **Godot** (`godot/main.gd`), qui anime la scène. Les commandes de Godot (alerte, rumeur, pause…) font le chemin inverse.
5. Après le run, les **outils** (`tools/`), **Spark** (`spark/`) et les **requêtes SQL** (`postgres/`) relisent les
   fichiers JSONL pour analyser et expliquer.
"""


def une_ligne(t):
    """Met une explication sur une seule ligne, sans « | » qui casserait le tableau Markdown."""
    return " ".join((t or "").split()).replace("|", "\\|")


def python(chemin):
    """Fichier Python : docstring du module, puis chaque classe, méthode et fonction (même imbriquée) avec sa docstring."""
    arbre = ast.parse(open(os.path.join(RACINE, chemin), encoding="utf-8").read())
    lignes, manquants = [], []

    def visiter(noeud, prefixe):
        """Parcourt un bloc de code et note chaque définition ; « Classe.methode » ou « fonction › fonction imbriquée »."""
        for n in noeud.body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                nom = prefixe + n.name
                doc = ast.get_docstring(n)
                if not doc: manquants.append(nom)
                genre = "classe" if isinstance(n, ast.ClassDef) else "fonction"
                lignes.append((nom, genre, doc))
                visiter(n, nom + ("." if isinstance(n, ast.ClassDef) else " › "))
            elif hasattr(n, "body") and isinstance(n.body, list):      # if / try / with au niveau du module
                visiter(n, prefixe)
    visiter(arbre, "")
    return ast.get_docstring(arbre) or "", lignes, manquants


def gdscript(chemin):
    """Script Godot : commentaires d'en-tête, puis chaque fonction avec son commentaire « ## » placé juste au-dessus."""
    L = open(os.path.join(RACINE, chemin), encoding="utf-8").read().split("\n")
    entete = []
    for l in L:
        if l.startswith("#"): entete.append(l.lstrip("#").strip())
        elif l.strip() and not l.startswith(("extends", "class_name")): break
    lignes, manquants = [], []
    for i, l in enumerate(L):
        m = re.match(r"(?:static )?func (\w+)", l)
        if m:
            doc = L[i - 1][2:].strip() if i and L[i - 1].startswith("##") else ""
            if not doc: manquants.append(m.group(1))
            lignes.append((m.group(1), "fonction", doc))
    return " ".join(entete), lignes, manquants


def entete_commentaires(chemin, marques):
    """Le premier bloc de commentaires d'un fichier (« -- », « // », « rem », « # »), qui décrit son rôle."""
    out = []
    for l in open(os.path.join(RACINE, chemin), encoding="utf-8").read().split("\n"):
        s = l.strip()
        if s.startswith(("@echo", "#!", "chcp", "shader_type")) or not s:
            if out and not s: break
            continue
        m = next((x for x in marques if s.lower().startswith(x)), None)
        if m is None: break
        out.append(s[len(m):].strip())
    return " ".join(out)


def sql(chemin):
    """Schéma SQL : chaque table, vue et fonction avec le commentaire « -- » écrit juste au-dessus."""
    L = open(os.path.join(RACINE, chemin), encoding="utf-8").read().replace("\r\n", "\n").split("\n")
    lignes, manquants = [], []
    for i, l in enumerate(L):
        m = re.match(r"CREATE (?:OR REPLACE )?(FUNCTION|VIEW|TABLE|TRIGGER)\s+(\w+)", l)
        if not m or m.group(1) == "TRIGGER": continue
        com, k = [], i - 1
        while k >= 0 and L[k].startswith("--"):
            com.insert(0, L[k][2:].strip().rstrip("-").strip()); k -= 1
        doc = " ".join(com)
        if not doc: manquants.append(m.group(2))
        lignes.append((m.group(2), {"FUNCTION": "fonction", "VIEW": "vue", "TABLE": "table"}[m.group(1)], doc))
    return entete_commentaires(chemin, ["--"]), lignes, manquants


def fichier(chemin):
    """Choisit la lecture selon le type de fichier ; renvoie (rôle du fichier, éléments expliqués, éléments sans explication)."""
    if chemin.endswith(".py"): return python(chemin)
    if chemin.endswith(".gd"): return gdscript(chemin)
    if chemin.endswith(".sql"):
        return sql(chemin) if chemin.endswith("01_schema.sql") else (entete_commentaires(chemin, ["--"]), [], [])
    if chemin.endswith(".gdshader"): return entete_commentaires(chemin, ["//"]), [], []
    return entete_commentaires(chemin, ["rem ", "rem", "#"]), [], []


def main():
    """Écrit docs/explication_du_code.md, ou avec --verifier échoue si un élément n'a pas d'explication."""
    out, manque = [INTRO], {}
    for dossier, titre, phrase, fichiers in DOSSIERS:
        out += [f"## `{dossier}/` : {titre}" if dossier not in ("scripts",) else f"## {titre}", "", phrase, ""]
        for f in fichiers:
            f = f.replace("\\", "/")
            role, lignes, manquants = fichier(f)
            if manquants: manque[f] = manquants
            out += [f"### [{f}](../{f})", ""]
            if role: out += [role.strip(), ""]
            if lignes:
                out += ["| nom | genre | à quoi il sert |", "| --- | --- | --- |"]
                out += [f"| `{n}` | {g} | {une_ligne(d) or '—'} |" for n, g, d in lignes]
                out.append("")
    if "--verifier" in sys.argv:
        if manque: sys.exit("fonctions sans explication : " + "; ".join(f"{k}: {', '.join(v)}" for k, v in manque.items()))
        print("toutes les fonctions sont expliquées"); return
    with open(SORTIE, "w", encoding="utf-8", newline="\n") as fh: fh.write("\n".join(out).rstrip() + "\n")
    n = sum(1 for l in out if l.startswith("| `"))
    print(f"{SORTIE} : {n} éléments expliqués" + (f" ; sans explication : {manque}" if manque else ""))


if __name__ == "__main__":
    main()
