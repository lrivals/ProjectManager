# Format des fichiers de projet

Chaque projet est un dossier `projects/<id>/` avec deux fichiers. Avec `"language": "fr"` dans `config.json`, clés,
sections, repères et types d'événements s'écrivent en français ; ils se lisent en anglais comme en français.

## PROJECT.md (la fiche, moins de 60 lignes environ)

```
---
id: <identifiant-en-kebab-case>
nom: <nom lisible>
statut: actif | en pause | terminé | idée
avancement: <0-100, ignoré si `suivi` est rempli>
suivi: <facultatif, voir plus bas>
priorite: <1 (la plus haute) … 5, ou vide : calculée>
echeance: <AAAA-MM-JJ, facultatif>
telegram: <facultatif ; non = jamais montré ni lançable dans Telegram>
autonomie: <facultatif ; libre | collaboratif | toi>
drive: <facultatif ; non = son deck du vendredi reste sur cet ordinateur, et Telegram n'envoie jamais ses articles>
collaborateurs: <Nom (rôle); Nom (rôle)>, ou solo
chemins: <chemin relatif à docs_root; autre chemin>
depuis: <AAAA-MM-JJ, première trace>
derniere_activite: <AAAA-MM-JJ>
---

## Objectif
2-4 phrases : ce qu'on fait et pourquoi.

## Où on en est
3-6 puces factuelles.

## Prochaines étapes
- [ ] action concrète @ia @taille(M)
- [ ] choix à faire @toi @pour(2027-01-15)
- [ ] mesure sur carte @attente(carte de dev)

## Blocages / questions ouvertes
- ... (ou « aucun identifié »)
```

Repères en fin de ligne : `@ia` (un agent peut la finir et la vérifier seul), `@toi` (toi seul), `@attente(cause)`
(matériel ou tiers), `@taille(S|M|L)`, `@pour(AAAA-MM-JJ)` et `@verif(commande)` : `pm report --fait` lance la commande
(dans le dossier du projet, au plus `step_check_minutes`) et ne coche l'étape que si elle finit avec le code 0. Pas de
parenthèses dans la commande ; toi, un agent ou une proposition acceptée pouvez l'écrire ; quelques commandes dangereuses
(sudo, suppression récursive, `git push`, ssh…) sont refusées. Cocher à la main dans l'interface ne la lance pas.

## suivi : compter l'avancement dans les fichiers du projet

`suivi: <fichier>[#<section>] [+ <fichier>…] | <lecteur> [| option=valeur…]`, chemins depuis le dossier du projet.

| Lecteur | Compte | Options |
|---|---|---|
| `tableau` | une ligne par lot, faite si la colonne commence par ✅, fait, terminé, clos… | `colonne`, `ids`, `total`, `plus` |
| `nombres` | des totaux | `fait` et `total` (colonnes), ou `ratio` (colonne « 3/6 ») |
| `cases` | `- [x]` et `### [x]` | aucune |
| `cles` | CSV ou YAML | `colonne` (CSV), `ids` (motif des clés YAML) |
| `crops` | une file d'annotation (`queue.json` et `labels/`) | aucune |

Exemple : `suivi: docs/tasks/README.md#Progress | nombres | fait=Done | total=Tasks`

## timeline.md (la frise, en ajout seul, une ligne par événement)

```
# Frise — <nom>
- AAAA-MM-JJ | JALON     | texte court (< 120 caractères)
- AAAA-MM-JJ | DECISION  | texte court
- AAAA-MM-JJ | AJOUT     | texte court
- AAAA-MM-JJ | CR        | texte court
```
