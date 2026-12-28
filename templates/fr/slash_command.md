---
description: "ProjectManager — ce qui t'attend, ce qu'un agent peut faire, ce qui est bloqué"
---
Lance `{PM} now`. Puis, en français et en 15 lignes max :
1. les 3 actions les plus utiles maintenant, avec pour chacune qui la fait ({user} ou un agent) ;
2. une proposition d'organisation pour aujourd'hui (blocs de temps) ;
3. les projets qui dérivent (inactifs mais pas en pause) : `{PM} status`.
Argument facultatif : $ARGUMENTS (ex. un projet à détailler : lis alors `{PM} show <id>` et `{PM} explore <id> --show`).
Si {user} valide quelque chose, applique-le : `{PM} set <id> priorite N`, `{PM} set <id> echeance AAAA-MM-JJ`,
`{PM} explore <id> --accept ID` ou `{PM} explore <id> --decide ID "choix"`. Ne lance aucun agent sans son accord.
Audit et plan 10x d'un projet : `/pm-boost <id>`. Un article LaTeX sur un projet (rapport, ou `--kind paper` pour
un brouillon scientifique) : `{PM} article <id>`, puis donne le chemin du PDF.
