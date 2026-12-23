## Suivi ProjectManager (projet `{id}`)

Ci-dessous, `pm` abrège `{pm}` : écrire la commande complète.

| Moment | Qui | Quoi |
|---|---|---|
| Début de session | automatique (hook) | Session marquée ouverte, fiche du projet injectée. Si la fiche contredit ce que tu vois dans le dossier, corrige-la avec `pm report`. |
| Avancée majeure | **toi, sans attendre qu'on te le demande** | `pm report` (voir dessous). |
| Fin de session | automatique (hook) : à la fermeture, ou quand l'utilisateur écrit « fin de session » | Commits, fichiers modifiés et CR, puis mise à jour de la fiche. Sur « fin de session » : fais ton dernier `pm report` (étapes finies avec --done) si quelque chose n'est pas encore rapporté, puis réponds brièvement. |

**Avancée majeure** : lot, tâche ou sprint terminé ; décision qui engage la suite ; résultat mesuré ;
livraison ; blocage découvert ou levé. Pas un commit courant, ni une étape intermédiaire.

```bash
{pm} report {id} "2 à 4 phrases : ce qui est fait, vérifié, et ce qui reste" \
  --jalon "texte court" --fait "extrait d'une étape ouverte" --etape "nouvelle étape @{ai}"
```

Options répétables : `--jalon`, `--decision`, `--ajout` (frise), `--etat` et `--perime` (ajouter ou retirer une ligne de
« {state} »), `--fait`, `--etape`, `--blocage`, `--debloque`. Ce qui devient faux se retire avec `--perime` ou `--debloque`.
Finir chaque nouvelle étape par `@{ai}` (un agent peut la faire et la vérifier seul sur ce PC), `@{me}` (décision, relecture,
envoi : {user} seul) ou `@{wait}(cause)` (matériel, réponse d'un tiers).
Une étape qui finit par `@verif(commande)` n'est cochée que si la commande passe : lance-la d'abord toi-même ; `--fait`
la relance et laisse l'étape ouverte si elle échoue. Une nouvelle étape peut porter sa vérification : courte, moins de
10 minutes, sans parenthèses.
Voir la fiche : `pm show {id}`. N'indiquer que ce qui est fait et vérifié ; `--avancement N` seulement s'il se justifie.
Écrire entre guillemets doubles, sans `$` ni accent grave.

**Calculs lourds** (entraînement, benchmark, balayage : plus de ~10 minutes ou plus de 4 threads) : ne jamais les lancer
directement, les mettre en file pour que les projets ne se disputent pas la machine. Ne pas attendre la fin : noter
l'identifiant de la tâche dans le report, et lire le résultat dans une session suivante (`pm job log <tâche>`).

```bash
{pm} job add -p {id} --cpus 8 --ram 12 --hours 3 -- python train.py --epochs 50
```

Options : `--cpus` (threads), `--ram` (Go), `--gpu`, `--hours` (durée estimée, pour la prévision), `--folder`. La tâche
tourne dans le dossier de ce projet, avec ces limites imposées ; `pm jobs` montre la file et quand chaque tâche partira.

**Conflits**
- Ne jamais éditer à la main `projects/`, `reports/` ou `state/` de ProjectManager : passer par `pm`, qui pose un
  verrou et relit la fiche avant d'écrire. Plusieurs sessions peuvent donc reporter en même temps.
- Seule la session principale reporte, jamais un sous-agent.
- Si une autre session est ouverte sur le projet (signalé au démarrage) : relire un fichier juste avant de le modifier.
- Conflit git : le signaler, ne jamais écraser un côté sans accord. Pas de commit ni de push pour les besoins du suivi.
- Les règles du projet priment. Ce report s'ajoute à son suivi propre (journal, ADR, roadmap), il ne le remplace pas.
- **Confidentialité** : `pm` écrit dans un dossier local, hors de ce projet. C'est la seule écriture extérieure
  admise par cette consigne. Y rester général : pas de noms de personnes, de données ni de secrets. Ne rien
  recopier d'un autre projet, et ne jamais citer ProjectManager dans un fichier suivi par git ou un message de commit.
