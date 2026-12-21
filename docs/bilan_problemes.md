# Bilan : les problèmes rencontrés

> **Mise à jour du 1er décembre 2026 :** les chiffres ci-dessous datent du 30 novembre. Ils ne comprennent pas la [scène à 100 habitants](scenes/scene_rumeur_100.md), présentée à part.

Ce document résume les problèmes rencontrés pendant les simulations : ce qu'on a observé, ce qui a été corrigé et ce qui reste à faire.

**Données :** 257 simulations enregistrées (`data/runs/` et `data/etude/`, relevé du 30 novembre 2026), dont 109
configurées avec un LLM. Parmi elles, **97** contiennent au moins une décision d'un LLM et 12 n'en contiennent aucune.

**Vrai ou faux LLM ?** Le faux LLM de test écrit toujours les mêmes justifications. Aucune n'apparaît dans ces
simulations, et les modèles enregistrés avec les décisions sont de vrais modèles (`qwen2.5` de 0.5b à 7b,
`gpt-oss-120b`, `qwen3.8-27b`).

**Comment lire les chiffres :** ces simulations mélangent plusieurs modèles, réglages et versions du code. Les totaux
montrent les problèmes rencontrés. Ils **ne mesurent pas la fiabilité d'un modèle** et ne permettent pas de les comparer.

## 1. Les décisions du LLM

- **Actions sans effet.** « Changer d'itinéraire » est l'action la plus choisie : 1 290 des 3 787 décisions. Dans
  **environ 1 250 cas, soit une décision sur trois**, l'habitant était encore chez lui ou se préparait : l'action n'avait
  alors aucun effet. L'état utilisé est le dernier enregistré avant la décision, donc ce nombre est approximatif.
- **Formulation des actions.** Dans les tests sur Adam à 09:04, 09:07, 09:10 et 09:12, ce choix passe de 8 ou 9 essais
  sur 10 à 0 ou 1 quand les actions sont mieux décrites ([scene_rumeur.md](scenes/scene_rumeur.md)).
- **Part de hasard.** À 09:28, avec le même prompt, Adam ne choisit « partir » qu'une fois sur 10.
- **Justifications peu fiables.** À 09:10, Adam cite Inès et croit le pont fermé, alors que le message d'Inès disait
  « ouvert ». Une justification convaincante ne montre pas forcément ce qui a influencé la réponse.

## 2. Les erreurs et la lenteur du LLM

92 des 97 simulations contenant des décisions de LLM ont eu au moins un incident. Une même simulation peut en avoir
plusieurs.

| incident                                      | nombre |
| --------------------------------------------- | -----: |
| croyance sans source (`unsupported_belief`) |    600 |
| réponse illisible (`unparsable`)           |    181 |
| réponse invalide (`invalid_output`)        |    118 |
| temps de réponse dépassé (`timeout`)     |     50 |
| erreur d'appel (`llm_error`)                |     41 |
| posture d'assistant ou sortie de rôle        |      8 |

- **Lenteur.** La latence moyenne est connue pour 69 simulations. La médiane de ces moyennes est d'**environ 28 s**.
  Quelques valeurs sont très élevées : dans une simulation, la moyenne atteint 500 s, alors que le 95e centile est
  d'environ 57 s. Très peu d'appels, anormalement longs, suffisent donc à fausser la moyenne.
- **API.** Dans ces 69 simulations, il y a eu 108 passages à une autre API. Les quotas gratuits limitent aussi le nombre
  d'essais.
- **Simulations incomplètes.** 30 des 257 simulations n'ont pas d'événement de fin. Certaines ont pu être arrêtées
  volontairement.
- **LLM absent.** 12 simulations configurées avec un LLM n'ont aucune décision de LLM. Elles ne doivent pas être
  présentées comme des résultats de LLM.

## 3. L'information et la rumeur

Ces observations viennent d'une seule simulation, la [scène de la rumeur](scenes/scene_rumeur.md).

- **Source de confiance.** Inès ignore le message anonyme pour sa croyance sur le pont (confiance 1/5). Maya croit
  l'information « pont fermé » envoyée par Adam (confiance 4/5).
- **Mémoire.** À 09:10, la rumeur n'est plus dans les derniers messages d'Adam, mais le RAG la retrouve dans ses souvenirs.
- **Messages contradictoires.** Adam écrit « fermé », puis « ouvert », puis « fermé ». À chaque fois, le refuge visé par
  les règles de Maya change.
- **Résultat.** Le contexte commun moyen est de 19 % de 09:00 à 10:00 (la valeur enregistrée, 38 %, s'arrête à
  09:30:15 : voir la partie 5). Il mesure la part des habitants qui ont juste sur trois faits, pas leur accord. 12 habitants rejoignent un refuge, 18 s'abritent ailleurs, et il
  n'y a aucune victime.

## 4. L'évacuation (simulations à règles)

- **L'heure de l'alerte est décisive.** En crue lente, 98 % des habitants rejoignent un refuge avec une alerte à 09:01,
  contre 25 % à 09:20.
- **Les victimes** de l'étude sont toutes des personnes qui ne peuvent pas monter à l'étage.
- **Réflexes trop parfaits (corrigé le 17 décembre 2026).** Un habitant qui ne croyait pas au danger faisait quand même
  demi-tour dès 20 cm d'eau et trouvait toujours un étage : sa croyance fausse n'avait aucune conséquence (« 0 victime,
  personne en danger »). Avec `REGLES_EAU=realiste` (le défaut jusqu'au 20/12/2026), il s'avance plus loin dans l'eau, certains abris sont
  de plain-pied et 10 % des habitants sont téméraires ([rapport, section 6.5](rapport_technique.md)). Les chiffres
  ci-dessus datent d'avant ce changement ; `REGLES_EAU=prudent` redonne l'ancien comportement.
  Depuis le 20/12/2026, la règle par défaut est `REGLES_EAU=strict` : on voyait des habitants marcher dans 30 à 40 cm d'eau,
  ce qui est dangereux. Personne n'entre plus dans une rue à 5 cm d'eau, et qui est dehors quand l'eau atteint 5 cm s'abrite
  aussitôt dans le bâtiment le plus proche (10 et 20 cm jusqu'au 21/12/2026 : on voyait encore des gens marcher dans l'eau) ; la consigne `securite-01` du corpus et le prompt des habitants LLM le disent aussi.
  Sur la graine 1 sans LLM : 1 habitant pris dans l'eau au lieu de 23, 2 victimes au lieu de 5. `realiste` reste disponible.

Détails : [analyse_parametres.md](analyse_parametres.md).

## 5. Les problèmes techniques

| problème                                                                                                                                                                                                                             | état                                                                                               |
| ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------- |
| Vue d'un habitant : quand il s'abritait, la caméra pouvait sauter jusqu'au refuge                                                                                                                                                    | corrigé (`tools/suivi.py`) ; vidéos d'Adam et de Maya refaites                                  |
| Godot affichait « chez soi (étage) » même si l'habitant s'abritait ailleurs                                                                                                                                                       | corrigé : « à l'abri hors refuge » ; la vue générale a été refaite (`_v3`)                |
| Vidéo : la caméra pouvait bouger pendant l'enregistrement, et les explications passaient trop vite                                                                                                                                  | corrigé : souris et clavier ignorés, option `--lecture`                                         |
| **Contexte commun moyen :** le calcul s'arrête au dernier événement qui met à jour les indicateurs, parfois avant 10:00. Sur les 227 simulations terminées au 30 novembre, 103 ont plus de 5 points d'écart (jusqu'à 30) | **pas encore corrigé** : les moyennes de l'étude et du rapport Spark sont aussi concernées |
| **Information cachée :** un message peut transmettre « pont fermé » dans ses données, même si son texte ne le dit pas ([scène à 100](scenes/scene_rumeur_100.md))                                                        | **pas encore corrigé** : il faudra une nouvelle expérience                                  |
| Spark saturait la mémoire                                                                                                                                                                                                            | corrigé : 797 Mo traités en 95 s ([spark.md](spark.md))                                            |
| Sous Windows, Spark ne lit pas les fichiers sans les outils Hadoop                                                                                                                                                                    | contourné avec Docker                                                                              |
| Enregistrement vidéo lent (21 min pour les 10 min d'Adam) et fichiers lourds                                                                                                                                                         | toujours présent                                                                                   |
| Certains paramètres manquent dans les anciennes simulations                                                                                                                                                                          | toujours présent : « crue ? » dans le rapport Spark                                              |
| Avec 56 habitants LLM, une décision prenait 19 à 35 s en moyenne (p95 jusqu'à 99 s)                                                                                                         | atténué : supervision OpenJev, p95 vers 21 s ([architecture, 3.8](architecture.md)) |
| OpenJev sur le processeur était trop lent                                                                                                                                                    | corrigé : OpenJev tourne sur le GPU (médiane 496 ms) |
| OpenJev doute souvent (18 à 35 % sur l'action choisie) : il décide seul dans 5 à 8 % des cas                                                                                                | toujours présent |
| Groq refuse souvent la sortie JSON (http 400 « Failed to validate JSON ») : 8 à 11 appels par run                                                                                         | toujours présent : l'appel bascule sur Ollama |
| Quand Godot, l'enregistrement et les LLM partagent la carte graphique, et en ×20 / ×60, les LLM tardent : 160 décisions sur 185 sont des secours d'OpenJev (run 06b9d9b6) | toujours présent |
| Ollama remplissait la mémoire (8 Go de cache par runner)                                                                                                                                     | corrigé : `LLAMA_ARG_CACHE_RAM: "512"` |
| La simulation se figeait quand Kafka ne répondait plus                                                                                                                                       | corrigé : envoi limité à 5 s (`KAFKA_DELAI`), puis pause de 30 s |
| Godot ou la page Villageois ouverts en retard ne recevaient plus la liste des habitants (`run.start` sorti de la mémoire de la passerelle) | corrigé : la passerelle garde `run.start` à part |
| Godot : des habitants entraient dans les maisons par le mur (84 maisons sur 100 n'étaient pas construites) et d'autres disparaissaient au milieu de la rue en s'abritant | corrigé : allées et portes libres, points poussés hors des murs, marche jusqu'à la porte la plus proche |
| Quelques domiciles du plan tombent dans un bâtiment (école, maison voisine)                                                                                                                  | contourné à l'affichage seulement (Godot) |
| Des habitants marchaient dans l'eau (jusqu'à 40 cm, puis 20 cm)                                                                                                                              | corrigé : `REGLES_EAU=strict` à 5 cm ; mais les habitants sans escaliers renvoyés chez eux peuvent devenir victimes |
| Traverser la rivière ailleurs qu'à un pont devait rendre victime | impossible par construction : le plan des rues ne passe la rivière que par les ponts (vérifié, run e817faf9) ; pas de règle « victime » pour ce cas |
| Une deuxième fenêtre Godot ouverte prenait la carte graphique (OpenJev à 32 s en moyenne) | contourné : une seule fenêtre pendant un run |
| Un nouveau run effaçait les réglages pas encore appliqués de la page Villageois | corrigé (`admin/index.html`) |
| La touche G (cellules de crue) ne montrait rien avant le débordement, sans explication | corrigé : message explicatif, cellules plus visibles |

## 6. Ce qu'on ne peut pas conclure

- L'analyse détaillée de la rumeur porte sur **une simulation et cinq décisions d'Adam**. On ne peut pas la généraliser.
- Rien ne prouve que la rumeur a empêché Maya d'atteindre un refuge : la simulation n'a pas été rejouée sans elle.
- Les tests sur la formulation montrent que **la réponse du LLM change**. Ils ne montrent pas que l'évacuation s'améliore.
- Les seuils de danger et de dégâts sont des valeurs de maquette.

## 7. Prochaine étape

Mieux décrire les actions dans le prompt, puis comparer plusieurs graines avec et sans rumeur. Cette formulation a été
choisie après avoir vu les premiers résultats : il faudra donc la présenter comme une **nouvelle expérience**, sans
remplacer la scène actuelle.
