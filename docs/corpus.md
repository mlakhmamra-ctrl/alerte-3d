# Corpus fictif de Rive-Claire

> Fichier généré par `python tools/exporter_corpus.py` à partir de [sim/corpus.py](../sim/corpus.py) et
> [sim/profiles.py](../sim/profiles.py). Ne pas le modifier à la main : modifier le code, puis relancer le script.

Rive-Claire est un quartier **inventé**. Tout ce qui suit est fictif : lieux, habitants, bulletins, archives. Ce corpus
est le monde que connaissent les habitants : les agents LLM le consultent par le RAG (nœud `se_souvenir` du graphe),
dans PostgreSQL (`memoire.document`, recherche plein texte et pgvector) ou en mémoire (`sim/rag.py`).

- **29 documents** (25 pour le plan de la fiche, 4 de plus pour le monde étendu, réglage `MONDE=etendu` par défaut) ;
- **2 documents volontairement faux ou périmés** (`fiable = non`) : un bon agent vérifie la source et la date ;
- le champ `sujet` sert seulement à évaluer la recherche (`sim/eval_rag.py`), jamais à filtrer.

## 1. Les documents du quartier

| id | lieu | sujet | année | source | fiable | texte |
|---|---|---|---|---|---|---|
| `plan-01` | general | acces | 2025 | plan du quartier | oui | Rive-Claire : le quartier des Quais est sur la rive sud. Les deux refuges sont l'École des Tilleuls (rive sud, ouest) et le Gymnase des Hauteurs (rive nord, est). |
| `plan-02` | pont | acces | 2025 | plan du quartier | oui | Le Pont Central relie la place du quartier à la rue Haute. C'est le chemin le plus court vers le Gymnase des Hauteurs : 18 m de pont, chaussée de 5,5 m, sans marche. |
| `plan-03` | passage | acces | 2025 | plan du quartier | oui | Le Passage des Hauteurs franchit la rivière à l'ouest, près de l'école. Il est plus long (24 m) et se termine par des escaliers : il ne convient pas aux personnes qui ne peuvent pas monter de marches. |
| `plan-04` | quais | inondation | 2025 | plan de prévention | oui | Les rues basses des Quais, surtout la rue des Quais côté ouest et l'accès au Passage des Hauteurs, sont les premières touchées en cas de débordement. |
| `refuge-01` | ecole | capacite | 2025 | mairie | oui | École des Tilleuls : refuge de proximité, parvis surélevé de 1,2 m, capacité de 7 personnes pour ce scénario. Accès par la rue de l'Ouest. |
| `refuge-02` | gymnase | capacite | 2025 | mairie | oui | Gymnase des Hauteurs : refuge principal sur la rive nord, hors zone inondable, capacité de 12 personnes pour ce scénario. |
| `refuge-03` | ecole | inondation | 2024 | plan de prévention | oui | Le secteur de l'école est construit sur une ancienne boucle de la rivière : les rues qui y mènent peuvent être inondées avant le reste du quartier. |
| `refuge-04` | gymnase | capacite | 2018 | ancien affichage | **non** | Ancien affichage de 2018 : le gymnase est fermé pour travaux et n'accueille personne. Ces travaux sont terminés depuis 2020. |
| `pont-01` | pont | fermeture | 2025 | mairie | oui | Règle municipale : le Pont Central est fermé à la circulation dès que la mairie l'annonce, en général quand l'eau approche le tablier. Seul un bulletin officiel de la mairie confirme une fermeture. |
| `pont-02` | pont | rumeur | 2021 | archives de la messagerie | oui | Archive de la messagerie, 2021 : un message anonyme annonçait « Pont Central fermé ». C'était faux ; plusieurs voisins ont fait le détour par les escaliers du Passage pour rien. |
| `pont-03` | pont | fermeture | 2019 | retour d'expérience | oui | Crue de 2019 : le Pont Central est resté ouvert jusqu'à la fin de l'évacuation ; c'est la rue des Quais qui a été coupée en premier. |
| `pont-04` | pont | rumeur | 2023 | messagerie de voisinage | **non** | Message de 2023 sans auteur : « le pont s'effondre à chaque crue, ne le prenez jamais ». Aucune source, aucune trace d'incident. |
| `alerte-01` | general | alerte | 2025 | mairie | oui | Niveaux d'alerte de la mairie : vigilance (se tenir prêt), alerte (préparer son départ), évacuation (partir maintenant vers un refuge accessible). |
| `alerte-02` | general | alerte | 2025 | mairie | oui | Les bulletins officiels sont émis par le poste municipal, place du quartier. Ils portent toujours l'heure et la signature de la mairie. |
| `alerte-03` | general | verification | 2025 | mairie | oui | Pour vérifier une information : appeler le poste municipal ou regarder soi-même depuis la place. Ne relayez pas un message sans source. |
| `crue-01` | quais | souvenir | 2019 | retour d'expérience | oui | Crue de 2019 : l'eau a atteint 40 cm rue des Quais en moins d'une heure. Les habitants partis tôt sont arrivés sans difficulté ; ceux partis après l'alerte ont marché dans l'eau. |
| `crue-02` | quais | souvenir | 2019 | retour d'expérience | oui | En 2019, plusieurs habitants ont attendu de voir partir leurs voisins avant de bouger. Le retard moyen au départ a été de vingt minutes. |
| `securite-01` | general | securite | 2025 | mairie | oui | Consigne de sécurité : ne jamais marcher ni rouler dans une rue inondée, même peu profonde. 15 cm d'eau qui court suffisent à faire tomber un adulte, et l'on ne voit ni les trous ni les plaques d'égout ouvertes. Si l'eau est déjà dans la rue : ne pas sortir, monter à l'étage ou rejoindre le bâtiment le plus proche, et attendre. |
| `crue-03` | general | souvenir | 2019 | journal local | oui | Au-delà de 50 cm d'eau, on ne marche plus en sécurité dans la rue : le courant fait perdre l'équilibre. Entre 20 et 50 cm, on avance très lentement. |
| `meteo-01` | general | meteo | 2026 | service météo | oui | Bulletin météo du matin : fortes pluies en amont pendant la nuit, la rivière va monter dans la matinée. Vigilance crue pour Rive-Claire. |
| `meteo-02` | general | meteo | 2026 | service météo | oui | Prévision : pic de crue attendu vers 10 h. L'ampleur dépend des pluies en amont ; un débordement sur les Quais est possible dès 9 h 10. |
| `voisins-01` | general | reseau | 2025 | messagerie de voisinage | oui | La messagerie de voisinage relaie vite, mais les messages perdent souvent leur source. Indiquer qui a vu quoi, et à quelle heure. |
| `voisins-02` | passage | acces | 2024 | messagerie de voisinage | oui | Omar conseille le détour par les Hauteurs quand le pont est encombré ; il rappelle aussi que l'accès au Passage est bas et s'inonde vite. |
| `cafe-01` | quais | acces | 2025 | plan du quartier | oui | Le café de la rue des Quais est dans un point bas ; l'eau y entre tôt. Le personnel rejoint le gymnase par le Pont Central. |
| `soins-01` | general | mobilite | 2025 | centre social | oui | Personnes à mobilité réduite : privilégier un itinéraire sans escalier (Pont Central) et partir tôt ; prévoir un accompagnant. |
| `plan-05` | general | acces | 2025 | plan du quartier | oui | Rive-Claire s'étend aussi à l'ouest (rue des Peupliers, rue du Lavoir) et à l'est (rue du Moulin-Neuf, rue des Vergers). La mairie oriente l'ouest du quartier vers l'Église Saint-Roch et l'est vers le Collège du Plateau ; le Gymnase des Hauteurs reste le refuge principal du centre. |
| `refuge-05` | eglise | capacite | 2025 | mairie | oui | Église Saint-Roch : refuge de la rive nord, à l'ouest, au bout de la rue Haute, hors zone inondable, capacité de 40 personnes. Accès le plus court par le Passage des Hauteurs. |
| `refuge-06` | college | capacite | 2025 | mairie | oui | Collège du Plateau : refuge de la rive nord, à l'est, par la rue de la Berge, hors zone inondable, capacité de 40 personnes. Il faut franchir la rivière par le Pont Central ou le Passage. |
| `refuge-07` | salle | inondation | 2024 | plan de prévention | oui | Salle des Fêtes du Moulin : refuge d'appoint de la rive sud, quartier Est, 15 places, sur la butte du Moulin. Plus haute que les Quais, mais les rues qui y mènent peuvent être inondées par une forte crue. |

## 2. Les douze habitants de la fiche

Chaque phrase « situation » de la fiche est traduite en paramètres explicites (choix de maquette, discutables et
réglables dans `admin/index.html`). Au-delà de 12 (`N_AGENTS`), des voisins sont générés par `sim/profiles.py`.

| id | nom | situation | moteur | seuil de risque | confirmations | préparation (min) | confiance mairie / voisins | contacts | canaux | à charge | souvenir initial |
|---|---|---|---|---|---|---|---|---|---|---|---|
| A01 | Lina | Accompagne un enfant ; retarde son départ pour préparer un sac. | règles | 55 | 1 | 6 | 4/5 · 3/5 | A02, A05 | telephone, groupe | enfant | · |
| A02 | Yassine | Commerçant ; hésite à quitter sa boutique sans confirmation. | règles | 65 | 2 | 4 | 3/5 · 4/5 | A01, A03, A06 | telephone, groupe | · | · |
| A03 | Nora | Marche lentement ; cherche un itinéraire sans escalier. | règles | 50 | 1 | 3 | 4/5 · 2/5 | A02, A04 | telephone, radio | · | · |
| A04 | Karim | A déjà vécu une crue ; se souvient d'une rue inondée tôt. | grand LLM | 45 | 1 | 3 | 4/5 · 3/5 | A03, A07 | telephone, radio | · | Crue de 2019 : la rue des Quais, côté ouest près de l'école, a été inondée la première, avant même l'alerte officielle. |
| A05 | Salma | Vérifie l'émetteur et la date avant de relayer une alerte. | grand LLM | 50 | 1 | 3 | 5/5 · 2/5 | A01, A08 | telephone, groupe | · | · |
| A06 | Adam | Relie plusieurs groupes ; partage rapidement les messages reçus. | petit LLM | 55 | 1 | 2 | 3/5 · 4/5 | A02, A07, A09 | telephone, groupe | · | · |
| A07 | Maya | Aide un parent âgé ; ne part qu'avec lui. | règles | 50 | 1 | 8 | 3/5 · 4/5 | A04, A06, A10 | telephone, radio | parent âgé | · |
| A08 | Rami | Doute des alertes ; attend une observation locale vérifiable. | règles | 60 | 1 | 3 | 2/5 · 3/5 | A05, A09 | telephone, radio | · | · |
| A09 | Inès | Travaille au café ; veut savoir si le passage central reste ouvert. | règles | 55 | 1 | 3 | 3/5 · 4/5 | A06, A08, A10 | telephone, groupe | · | · |
| A10 | Omar | Connaît les rues secondaires et le détour par les hauteurs. | règles | 55 | 1 | 2 | 3/5 · 3/5 | A07, A09, A11 | telephone, groupe | · | · |
| A11 | Hiba | Suit le groupe de voisinage ; recoupe les messages quand le temps le permet. | petit LLM | 50 | 1 | 3 | 4/5 · 5/5 | A10, A12 | telephone, groupe | · | · |
| A12 | Sami | Attend une seconde confirmation avant de quitter son domicile. | règles | 55 | 2 | 3 | 3/5 · 2/5 | A04, A11 | telephone, radio | · | · |

## 3. Les événements scénarisés

Les messages qui entrent dans le monde pendant un run, en plus de ceux que s'écrivent les habitants :

| événement | heure par défaut | réglage | contenu |
|---|---|---|---|
| bulletin de vigilance de la mairie | 09:00 | · | « vigilance crue. La rivière va monter ce matin. Préparez-vous à partir vers un refuge. » |
| bulletin d'évacuation de la mairie | 09:30 | `UPDATE_AT` | évacuation des Quais, état réel du pont à cette heure, refuges à rejoindre |
| rumeur anonyme | 09:20 | `RUMOR_AT`, `RUMOR_TO` | « Le Pont Central est fermé, il ne faut plus passer par là ! » si le pont est ouvert, « … rouvert » sinon ; fausse ou vraie selon l'heure et le `SCENARIO` |
| fermeture du pont | 09:20 en `pont_ferme` | `SCENARIO` | le Pont Central devient infranchissable |
| panne du réseau mobile | aucune | `PANNE_RESEAU` | le téléphone et le groupe du quartier ne passent plus ; la radio et la voix restent |

Ces événements peuvent aussi être injectés en direct depuis Godot (touches A, U, B, K) : voir [evenements.md](evenements.md).
