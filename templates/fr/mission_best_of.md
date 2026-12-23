Meilleur de [N = 3] essais pour améliorer [quoi].
Score : [commande qui affiche un seul nombre, plus haut = mieux, déterministe, moins de 10 minutes].

1. Il faut un dépôt git dont les règles autorisent les commits ; sinon arrête-toi et dis-le. Si le score prend plus de 10 minutes, arrête-toi et dis-le.
2. Mesure le score de départ sur la branche actuelle.
3. Lance N sous-agents en parallèle, chacun dans son worktree (outil Agent avec isolation "worktree"), chacun avec une approche différente que tu lui décris. Chacun fait son changement avec ses tests, le commite sur sa branche, lance le score et rend : branche, score, approche en une phrase.
4. Relance toi-même le score du meilleur. Fusionne-le seulement s'il bat le score de départ et que ses tests passent ; sinon ne garde rien.
5. Message final : le tableau des scores (départ et chaque essai), ce qui a été fusionné, et les branches laissées.
