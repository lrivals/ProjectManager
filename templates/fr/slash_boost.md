---
description: ProjectManager — boost 10x : audit d'un projet et plan des quelques changements qui multiplient son avancement
---
Projet : $ARGUMENTS (un identifiant ; vide = le projet du dossier courant).
1. Lance `{PM} audit $ARGUMENTS --json`. Rien n'est dépensé si rien n'a changé depuis le dernier audit (n'ajoute
   `--force` que si {user} le demande). En cas d'échec, dis pourquoi en une ligne et arrête-toi.
2. Réponds en {language}, 20 lignes max :
   - le score (huit axes, sur 40) et sa tendance, puis le résumé en une phrase ;
   - l'architecture telle que l'audit l'a comprise (`architecture`), en 3 lignes au plus ;
   - **le levier 10x** (`boost`), et pourquoi il multiplie au lieu d'ajouter ;
   - les 3 axes les plus faibles, chacun avec son constat le plus fort et le fichier cité ;
   - le plan, dans l'ordre : numéro, identifiant, titre, qui (ia = un agent peut le faire seul), taille, gain attendu.
3. Demande quelles étapes garder. N'applique que ce que {user} valide : `{PM} explore <id> --accept ID`, ou `--reject ID`.
   Pour une étape `ia` acceptée, propose de la lancer : `{PM} agent <id> "<mission de l'étape>"`, jamais sans accord.
4. Si {user} veut présenter le projet, propose `{PM} article <id>` (rapport technique, .tex + .pdf) ou
   `{PM} article <id> --kind paper` (brouillon d'article scientifique) : il réutilise les faits de cet audit.
5. Si `facts` indique que le projet appelle Claude (`calls a language model: Claude API` ou `Claude CLI`), propose de
   lancer `/claude-api prompt-audit`, puis `/claude-api harness-audit`, depuis le dossier du projet : ils repèrent les
   prompts et le code autour du modèle écrits pour d'anciens modèles, et proposent un diff.
Ne modifie toi-même aucun fichier du projet : l'audit propose, {user} décide.
