# La rumeur avec 100 habitants, dont 20 avec un LLM

## 1. Protocole (écrit avant de lancer la simulation)

**But :** refaire la [scène à 30 habitants](scene_rumeur.md) avec les nombres par défaut du projet : 100 habitants, dont
20 avec un LLM.

**Deux choses changent :** le nombre d'habitants (100 au lieu de 30) et le nombre d'habitants avec un LLM (20 au lieu de 2).

**Ce qui ne change pas :**

| Réglage | Valeur |
|---|---|
| Modèle | `qwen2.5:7b` en local (Ollama) pour tous les habitants avec un LLM, un appel à la fois, température 0,7 |
| Scénario | crue rapide, graine 2, pont fermé à 09:20 |
| Rumeur | 09:03, message anonyme envoyé à Adam et Inès (A09) ; elle est fausse à cette heure |
| Mairie | évacuation à 09:05 |
| Horloge | mode `sync` |
| Mémoire et RAG | mémoire en RAM, recherche par mots-clés |
| Profils | ceux du projet, sans les réglages de la page Villageois |
| Suivi | `SCENE=all` |

Les réglages qui ne sont pas enregistrés dans la scène à 30 (par exemple la fréquence des décisions) gardent la valeur
par défaut du code.

**Les 20 habitants avec un LLM** sont choisis par la règle normale du projet (`LLM_AGENTS` et `LLM_EXTRA=16`) :

- 4 habitants de la fiche : Karim (A04), Salma (A05), Adam (A06) et Hiba (A11) ;
- 16 voisins : A13, A18, A24, A29, A35, A40, A46, A51, A57, A62, A68, A73, A79, A84, A90 et A95.

Les 80 autres habitants suivent des règles. Par défaut, le projet utilise aussi `qwen2.5:0.5b`. Ici, les 20 habitants
utilisent le même modèle, comme dans la scène à 30.

**Essai arrêté :** une première simulation avec seulement 2 LLM a été lancée le 1er décembre 2026 à 09:07. Elle a été
arrêtée avant la fin, vers 09:09, pour passer à 20 LLM. Son fichier n'a pas été lu : ses résultats n'ont donc pas
influencé ce choix.

**Règles fixées à l'avance :**

1. Une seule simulation avec 20 LLM est lancée, et elle est gardée **quel que soit son résultat**. Elle n'est relancée que si elle
   ne va pas jusqu'au bout à cause d'un problème technique, et ce sera indiqué ici.
2. Les décisions testées sont celles d'**Adam à 09:04, 09:07, 09:10, 09:12 et 09:28**, comme dans la scène à 30. Si
   Adam ne prend pas de décision LLM à l'une de ces heures, elle n'est pas testée. Elle n'est pas remplacée.
3. Chaque variante est testée 10 fois, avec les graines 1 à 10.
4. Les moments expliqués dans la vidéo sont choisis **après** lecture de l'enregistrement.

**Limite :** les deux changements sont faits en même temps. De plus, changer le nombre d'habitants change aussi les
voisins, les familles, les contacts et les tirages aléatoires. Avec une seule simulation de chaque sorte, on peut
**décrire** les différences avec la scène à 30, mais pas dire si elles viennent du nombre d'habitants, du nombre de LLM
ou du hasard.

## 2. Déroulement et écarts

- Simulation `1d362120`, enregistrée dans `data/runs/scene_rumeur_100.jsonl`. Elle a duré environ 1 h 25 et elle est allée
  jusqu'à 10:00, sans être relancée.
- Parmi les réglages enregistrés au départ, seuls le nombre d'habitants et la liste des LLM changent. Plusieurs habitants
  ont aussi de nouveaux contacts.
- Il y a eu 4 incidents LLM : 3 croyances sans source et 1 délai dépassé (Voisin 29, à 09:33).
- La latence affichée compte aussi l'attente entre les appels, car Ollama traite une demande à la fois. Elle ne mesure
  donc pas seulement la vitesse du modèle. La scène Godot était aussi ouverte pendant une grande partie de la simulation.
- **Aucun test d'Adam n'a été fait.** Adam a pris ses décisions à 09:04:30, 09:07:30, 09:10:30, etc., et jamais aux cinq
  heures exactes du protocole. La règle 2 interdit d'en choisir d'autres après avoir vu les résultats.
- Les 8 moments expliqués dans la vidéo ont été choisis après lecture, comme prévu. Ils décrivent ce qui est enregistré et
  **ne prouvent pas de cause**.

## 3. Résultats

| | Scène à 30 | Scène à 100 |
|---|---:|---:|
| Habitants (dont LLM) | 30 (2) | 100 (20) |
| Au refuge à 10:00 | 12 | 18 |
| À l'abri hors refuge | 18 | 76 |
| Restés chez eux | 0 | 3 (Adam, Voisin 29 et Voisin 46, tous avec un LLM) |
| Victimes | 0 | 3 |
| Décisions de LLM | 25 | 334 |
| « Changer d'itinéraire » sans effet | 20 | 266 |

L'indicateur `sheltered` vaut 79, car il compte aussi les 3 victimes, qui s'étaient d'abord abritées. Le tableau donne
l'état final de chaque habitant.

**LLM et règles (scène à 100) :** 2 des 20 habitants avec un LLM et 16 des 80 habitants à règles sont au refuge. Leurs
profils, leurs maisons et leurs contacts sont différents : ces chiffres ne prouvent pas qu'une méthode est meilleure.

### Ce qui se passe

| Heure | Événement |
|---|---|
| 09:02 | Inès (règles) se prépare : risque 57 (il faut 55) et 1 confirmation. |
| 09:03 | Adam et Inès reçoivent la rumeur « pont fermé ». Elle est fausse. |
| 09:05 | Inès part par le pont. Elle arrive au gymnase à 09:05:55. |
| 09:05:30 | Voisin 95 (LLM) écrit « Ponte ferme » et cite Voisin 57. Dans son prompt, les messages de Voisin 57 disent que le pont est ou sera ouvert, et la rumeur n'y est pas. |
| 09:10:30 | Adam (LLM) croit le pont fermé. La rumeur est dans son prompt : le RAG l'a retrouvée dans ses souvenirs. |
| 09:12 | Maya (règles) croit le pont fermé. La donnée vient du message `m826` d'Adam, dont le texte ne dit pas « fermé ». |
| 09:12:25 | Une rue est inondée : le nouveau trajet de Maya va à l'école. Elle y arrive à 09:13:25. |
| 09:13 à 09:16 | Voisins 99, 79 et 31 s'abritent. Aucun ne peut monter à l'étage. |
| 09:20 | Le pont ferme vraiment. La part des habitants qui ont juste sur le pont passe de 85 % à 15 %. |
| 09:33 à 09:38 | Ces trois voisins sont victimes, après 15 minutes en danger. |

- **Adam :** ses 25 décisions sont toutes « changer d'itinéraire ». Elles sont sans effet, car il reste chez lui jusqu'à
  10:00. À partir de 09:04:30, les règles auraient préparé son départ à chaque fois.
- **Le groupe :** juste après la fermeture du pont, 85 % des habitants le croient encore ouvert. À 10:00, ils sont encore
  82 %. Le contexte commun était déjà à 15 % avant la fermeture, car il n'y avait plus de refuge accessible. La fermeture
  du pont le fait passer à 0 %. Beaucoup d'habitants étaient déjà à l'abri : ce résultat ne prouve pas d'effet sur
  l'évacuation.

### L'information cachée dans les messages

Un message contient un **texte** et une **donnée** (la croyance de l'habitant sur le pont). Les règles utilisent cette
donnée, même si le texte ne la dit pas. Dans cette scène, **110 messages** portent la donnée « pont fermé », mais le texte
contient « ferme » ou « fermé » dans **41** d'entre eux seulement. Avant la fermeture du pont, il y en a 75, dont 23 avec
« ferme » ou « fermé » dans le texte.

**C'est une limite du programme :** un habitant à règles peut recevoir une information qui n'est pas dans le texte. Il
faudra la corriger dans une nouvelle version, puis refaire une expérience. La scène actuelle n'a pas été modifiée.

### La rumeur

- Dans les liens enregistrés entre les messages (`parent`), **aucun** des 110 messages « pont fermé » ne remonte à la
  rumeur. Un message n'enregistre qu'un seul parent, et le RAG peut aussi rappeler la rumeur. **On ne peut donc pas dire
  qu'elle n'a eu aucun effet.** Son effet n'a pas été testé dans cette scène.
- L'indicateur affiche **13 relais de la rumeur**. Ces messages descendent bien de la rumeur, mais leur texte dit « Pont
  Central **inconnu** », pas « fermé ». Ce ne sont donc pas 13 répétitions de la fausse information.

## 4. Limites

- Deux réglages changent, le nombre d'habitants et le nombre de LLM, et il n'y a qu'une simulation de chaque sorte. On ne
  peut pas dire ce qui explique les différences.
- Il n'y a aucun test contrefactuel. On ne sait pas pourquoi les LLM se trompent ni ce qui cause les trois victimes.
- **Contexte commun moyen :** la valeur affichée à la fin de la vidéo est la moyenne de 09:00 à 09:40. La moyenne finale
  enregistrée (13,7 %) s'arrête à 09:57:30. De 09:00 à 10:00, elle est de 13,2 %. Ce problème de calcul n'est pas encore
  corrigé. Il touche aussi d'autres simulations ([bilan](../bilan_problemes.md)).
- Les seuils de danger sont des valeurs de maquette. Dans la vidéo, les boutons sont visibles, mais ne sont pas cliquables.

## 5. Rejouer la scène et refaire la vidéo

Pour rejouer la scène, lancez `lancer_prof_100.bat`. Espace sert à continuer. Docker et le LLM ne sont pas nécessaires.

La vidéo utilisée est `alerte3d_rumeur_100_vue_generale.avi` (5 min 57 s). Elle est trop lourde pour le dépôt. Pour la
refaire :

```
python tools/rejouer_3d.py data/runs/scene_rumeur_100.jsonl --explications data/runs/scene_rumeur_100_explications.json --fin 09:40 --vitesse 15 --lecture 3 --godot <Godot.exe> --film <video.avi>
```
