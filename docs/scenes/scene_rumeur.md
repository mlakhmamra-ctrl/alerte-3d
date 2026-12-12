# La rumeur : une simulation, deux vues

**Question :** quand une fausse rumeur circule, qu'est-ce qui change ce qu'un habitant **croit**, et qu'est-ce qui change ce qu'il **fait** ?

Les deux scènes rejouent **le même enregistrement** : `data/runs/scene_rumeur.jsonl` (run `91790093`). Aucune décision n'est recalculée pendant le rejeu.

| Scène                           | Lancement                   | Ce qu'on voit                                                               |
| -------------------------------- | --------------------------- | --------------------------------------------------------------------------- |
| **1. Par les yeux d'Adam** | `scripts/scene.bat agent` | ce qu'Adam voit et croit, avec une explication à chaque nouvelle décision |
| **2. Vue générale**      | `scripts/scene.bat 30`    | tout le quartier, avec sept moments expliqués : Adam, Inès et Maya        |

Docker et le LLM ne sont pas nécessaires. Il faut Python avec `websockets`, et Godot 4. Les programmes cherchent
`Godot_v4.7.2-stable_win64.exe` dans le dossier qui contient le projet.

**Touches :** Espace (continuer ou mettre en pause), + / − (vitesse), R (recommencer), V (changer de vue). Par les yeux
d'un habitant, clic droit + glisser permet de regarder autour. `scripts/scene.bat agent A07` suit Maya, mais seul Adam a des
tests.

## 1. La simulation

| Réglage        | Valeur                                                                                                                         |
| --------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| Habitants       | 30, dont 28 à règles et 2 pilotés par `qwen2.5:7b` en local : Karim (A04) et Adam (A06)                                   |
| Scénario       | crue rapide, graine 2, pont fermé à 09:20                                                                                    |
| Rumeur          | 09:03, message anonyme envoyé à Adam et Inès (A09) : « Le Pont Central est fermé ». **C'est faux à cette heure.** |
| Mairie          | vigilance à 09:00, évacuation à 09:05, qui précise que le pont est **ouvert**                                        |
| Horloge         | mode `sync` : le monde attend la réponse du LLM                                                                             |
| Mémoire et RAG | mémoire en RAM, recherche par mots-clés (RAG lexical)                                                                        |
| Suivi           | `SCENE=all`                                                                                                                  |
| Bilan           | 12 habitants dans un refuge, 18 à l'abri ailleurs                                                                             |

Les réglages et l'habitant suivi (Adam) ont été choisis **avant** de connaître le résultat. Les cinq décisions testées ont
été choisies après lecture de l'enregistrement, mais avant la série de tests. Seule la décision de 09:10 avait déjà eu un
essai par variante, pour vérifier que l'outil fonctionnait. Maya et Inès ont été choisies après lecture, pour montrer
comment l'information circule.

## 2. Ce qui arrive

| Heure    | Événement                                                                                                                                                      |
| -------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 09:03    | Adam et Inès reçoivent la rumeur. Personne ne relaie directement ce message.                                                                                   |
| 09:06:30 | Inès (règles) se prépare. Elle part à 09:09:30 par le pont et arrive au gymnase à 09:10:30.                                                                 |
| 09:10    | Adam (LLM) croit le pont **fermé**. Il l'écrit à ses contacts et cite Inès, dont le message disait **« ouvert »**.                             |
| 09:11:30 | Maya (règles) croit Adam et relaie son message. Les règles visent maintenant l'école, et non le gymnase.                                                      |
| 09:12    | Les règles de Maya visent de nouveau le gymnase, car Adam a réécrit « ouvert » à 09:11. Au même moment, Adam change encore d'avis et écrit « fermé ». |
| 09:13:30 | Après ce dernier message, les règles de Maya visent de nouveau l'école.                                                                                       |
| 09:14:30 | Maya part vers l'école. À 09:22:10, elle s'abrite en route à cause d'une rue inondée.                                                                        |
| 09:28    | Adam choisit enfin « partir ». À 09:29, il y a 44 cm d'eau : il s'abrite aussitôt.                                                                           |

## 3. Adam : la croyance et l'action n'ont pas la même cause

Chaque prompt enregistré est renvoyé **10 fois** au même modèle, en changeant une seule chose à la fois.

### Combien de fois croit-il le pont fermé ?

| Heure           | Prompt original | **Sans la rumeur** | Sans les documents | Sans ses échos | Actions précisées |
| --------------- | --------------: | -----------------------: | -----------------: | --------------: | ------------------: |
| 09:04           |               0 |                        0 |                  0 |               0 |                   0 |
| 09:07           |               0 |                        0 |                  0 |               0 |                   0 |
| **09:10** |     **7** |              **0** |                  9 |              10 |                   5 |
| **09:12** |     **9** |              **0** |                 10 |              10 |                  10 |
| 09:28           |              10 |                       10 |                 10 |              10 |                  10 |

À 09:10, les six derniers messages d'Adam contiennent cinq messages sur le pont, qui le disent tous **ouvert**. La rumeur
n'est plus dans ces messages, mais **le RAG la retrouve parmi ses souvenirs**.

- **À 09:10 et 09:12, la rumeur a un effet net :** sans elle, Adam ne croit plus jamais le pont fermé.
- **La rumeur n'agit pas toujours :** à 09:04, elle est dans ses messages et ses souvenirs, mais il croit toujours le pont
  ouvert.
- **Ses échos n'expliquent pas cette croyance.** Un écho est un texte qu'Adam a déjà envoyé et qui lui revient par un
  voisin. Sans eux, il croit même plus souvent le pont fermé. À 09:10, les cinq messages « ouvert » sont **tous** des échos :
  les retirer enlève donc des informations contraires à la rumeur.
- **À 09:28, retirer la rumeur ne suffit plus.** Son prompt indique déjà qu'il croit le pont fermé, et d'autres messages
  le répètent. De plus, le pont est alors **réellement fermé**.

### Combien de fois refait-il le choix de la simulation ?

| Heure | Choix de la simulation   | Choix des règles     | Prompt original | Sans la rumeur |             **Actions précisées** |
| ----- | ------------------------ | --------------------- | --------------: | -------------: | ----------------------------------------: |
| 09:04 | changer d'itinéraire ⚠ | rester                |               9 |             10 |                               **1** |
| 09:07 | changer d'itinéraire ⚠ | préparer son départ |               9 |              9 |                               **0** |
| 09:10 | changer d'itinéraire ⚠ | préparer son départ |               9 |              9 |                               **0** |
| 09:12 | changer d'itinéraire ⚠ | préparer son départ |               8 |              9 |                               **0** |
| 09:28 | partir                   | préparer son départ |     **1** |              0 | 2 (et 8 fois « préparer son départ ») |

⚠ Cette action est **sans effet**, car Adam est encore chez lui.

- **La rumeur ne change pas nettement son action.**
- **De 09:04 à 09:12, préciser les actions fait presque disparaître « changer d'itinéraire ».** À 09:07, 09:10 et 09:12,
  Adam choisit alors « préparer son départ » ou « partir » 9, 7 et 10 fois sur 10. La formulation des actions a donc un effet net sur la réponse du LLM.
- **Le départ de 09:28 est un choix rare :** 1 fois sur 10 avec le même prompt. Le tirage du LLM joue donc un rôle.

À 09:10, Adam se justifie ainsi : « Messages répétés et confirmation d'Inès, 10 cm d'eau rapidement. » Il ne mentionne ni
la rumeur ni la formulation des actions. **Sa justification ne montre donc pas les deux effets mesurés.**

## 4. Inès et Maya : pourquoi la même information n'a pas le même effet

Leurs règles sont **interprétables**. Elles gardent la dernière information sur le pont dont la source a une confiance
d'au moins **3/5**.

|                 | Source de « pont fermé » | Confiance | Effet                                |
| --------------- | --------------------------- | --------: | ------------------------------------ |
| **Inès** | message anonyme             |       1/5 | ignoré pour sa croyance sur le pont |
| **Maya**  | message d'Adam, son voisin  |       4/5 | elle croit le pont fermé            |

**L'information fausse arrive à Maya par un voisin de confiance.** Elle ne vient plus d'un message anonyme, et le texte
cite Inès à tort. Maya ne peut pas prendre d'escaliers. Avec le pont fermé, les règles visent donc l'école.

Adam lui envoie « fermé » (`m117`), puis « ouvert » (`m123`), puis de nouveau « fermé » (`m126`). À chaque fois, la
croyance de Maya sur le pont et le refuge visé par les règles changent.

**Ce qu'on ne peut pas dire :** que la rumeur a empêché Maya d'arriver dans un refuge. Elle avait 8 minutes de préparation et l'eau montait. Nous n'avons pas rejoué la simulation sans la rumeur.

## 5. Ce qu'il faut retenir

| Explication trop rapide                                                 | Ce que montre l'analyse                                                                                                                |
| ----------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------- |
| « Adam ne part pas à cause de la rumeur. »                           | Pour les décisions testées, la rumeur ne change pas nettement son action. La formulation des actions la change entre 09:04 et 09:12. |
| « Adam croit le pont fermé, car Inès le lui a dit. »                | Le message d'Inès disait « ouvert ». À 09:10 et 09:12, sans la rumeur, cette croyance disparaît.                                  |
| « Adam est enfin parti parce qu'il a compris le danger. »             | Avec le même prompt, il ne choisit « partir » qu'une fois sur 10.                                                                   |
| « Personne n'a relayé la rumeur, donc elle est restée sans effet. » | Elle a agi sur la croyance d'Adam, qui a ensuite écrit « fermé » à ses contacts.                                                  |

**Lien avec le cours XAI :**

- **Modèle interprétable :** pour Inès et Maya, les règles montrent exactement quelle information est gardée.
- **Explication post-hoc et locale :** pour Adam, on modifie l'entrée d'une décision précise et on observe la réponse.
  LIME utilise aussi des perturbations, mais ce test **n'est pas LIME**, car il n'ajuste pas de modèle local.
- **Contrefactuel :** « que croirait Adam sans la rumeur ? » et « que choisirait-il avec des actions mieux décrites ? »
- **Fidélité :** une justification convaincante ne montre pas forcément ce qui influence la réponse.

## 6. Limites

- L'analyse porte sur **une simulation** et sur cinq décisions d'Adam. On ne peut pas la généraliser.
- Il y a 10 essais par variante, avec les mêmes graines. Ollama n'est pas parfaitement reproductible, même avec une graine. Un écart d'un ou deux essais ne permet pas de conclure.
- Une première série a été interrompue à 09:04, car Ollama ne répondait plus. Elle a été **entièrement refaite**. L'outil peut maintenant relancer un appel sans réponse avec le même prompt et la même graine, mais cela n'a pas été nécessaire pendant la série présentée ici.
- « Sans la rumeur » retire le message anonyme et son souvenir du prompt. L'archive de 2021, qui parle d'une ancienne fausse rumeur, reste présente. Elle est retirée dans « sans les documents ».
- Retirer une information change aussi la longueur et la forme du prompt.
- Les tests portent sur **la réponse du LLM**. La simulation n'a pas été rejouée avec ces réponses.
- En vue subjective, les positions entre deux points enregistrés (toutes les 10 à 15 secondes) sont calculées pour
  l'affichage. Le LLM ne reçoit **pas d'image**, mais un texte.

## 7. Refaire l'analyse et les vidéos

Les tests demandent Ollama et `qwen2.5:7b`. La première commande **remplace** les résultats affichés dans la scène 1. Les textes de la scène 2 (`data/runs/scene_rumeur_explications.json`) ne changent pas automatiquement :

```
python tools/verifier_causes.py llm --run data/runs/scene_rumeur.jsonl --agent A06 --essais 10 --heures 09:04,09:07,09:10,09:12,09:28 --json data/runs/scene_rumeur_tests_A06.json
python tools/expliquer_scene.py data/runs/scene_rumeur.jsonl A06 A07 A09 --prompt
```

Les vidéos sont trop lourdes pour être ajoutées au projet. `--film` refuse d'écraser un fichier existant. Pendant la
vidéo, les pauses sont remplacées par un temps de lecture :

```
python tools/rejouer_3d.py data/runs/scene_rumeur.jsonl --suivre A06 --tests data/runs/scene_rumeur_tests_A06.json --fin 09:30 --vitesse 15 --godot <Godot.exe> --film <adam.avi>
python tools/rejouer_3d.py data/runs/scene_rumeur.jsonl --explications data/runs/scene_rumeur_explications.json --fin 09:30 --vitesse 10 --godot <Godot.exe> --film <generale.avi>
```

**Vidéo de Maya (A07) :** même enregistrement, mais sans résultats de tests, car Maya suit des règles. `--avance 09:14`
passe en vitesse ×30 jusqu'à 09:14, puis la vidéo revient à ×10. Le temps de lecture des explications ne change pas :

```
python tools/rejouer_3d.py data/runs/scene_rumeur.jsonl --suivre A07 --fin 09:24 --vitesse 10 --avance 09:14 --godot <Godot.exe> --film <maya.avi>
```

**Vidéos à utiliser :** `alerte3d_rumeur_vision_adam_v2.avi` et `alerte3d_rumeur_vision_maya_v2.avi`. Dans la première version d'Adam, la caméra saute à tort jusqu'au gymnase à 09:29. Dans celle de Maya, le texte final « chez soi (étage) »
est faux. Ces erreurs ne concernaient que l'affichage : **la simulation et les décisions n'ont pas changé**.

Pour la vue générale, utilisez `alerte3d_rumeur_vue_generale_v3.avi` (avec `--lecture 3`). La première version affiche le mauvais texte et des explications trop rapides. Dans la `_v2`, la caméra bouge. Depuis, la souris et le clavier sont ignorés pendant un film. Le menu, caché dans la `_v3`, est maintenant visible dans les films en vue générale.

La même scène a été refaite avec [100 habitants, dont 20 avec un LLM](scene_rumeur_100.md).
