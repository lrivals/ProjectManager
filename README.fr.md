# ProjectManager

**Suivi automatique de projets pour qui mène beaucoup de projets avec [Claude Code](https://claude.com/claude-code).**
Il voit sur quoi tu travailles, rédige de courts comptes rendus de session, tient à jour une fiche par projet, et te dit
chaque jour ce qui t'attend, ce qu'un agent peut faire seul, et ce qui est bloqué.

[English version](README.md)

- **Suivi sans effort.** Les hooks de Claude Code, les hooks git et un scan toutes les 20 minutes détectent les
  sessions. À la fin d'une session, un petit modèle rédige un compte rendu de 2 à 4 phrases et met la fiche à jour.
- **Étapes typées.** Chaque étape dit qui peut la finir : `@ia` (un agent, seul, sur ce PC), `@toi` (décision,
  relecture, réunion), `@attente(cause)` (matériel, tiers). L'interface les trie pour toi.
- **D'abord un plan, approuvé en un geste.** Un agent en lecture seule lit un projet et les notes que les agents
  précédents t'ont laissées, fusionne les doublons et prépare son plan : les quelques questions que toi seul peux
  trancher (une question claire en mots simples, deux à quatre réponses, un conseil quand les faits le permettent, les
  détails techniques repliés), puis les tâches. Chaque élément cite un fichier ou une note d'agent ; un programme
  vérifie la citation, sinon il est écarté. Tu réponds, tu décoches ce que tu ne veux pas, tu approuves : un agent fait
  toutes les tâches du projet avec tes réponses, et ne revient pas à la fin avec les mêmes questions. Rien n'entre dans
  une fiche sans ton clic.
- **Des fiches qui restent justes.** Chaque nuit, les fiches qui ont le plus changé sont relues contre les fichiers du
  projet, même s'il est occupé : une ligne que les fichiers contredisent t'arrive en correction, avec sa citation. Un
  compte rendu qui nomme une étape sans pouvoir la citer propose la ligne la plus proche au lieu de deviner.
- **Fiches de décision.** Pour une étape qui attend ton choix : l'enjeu, les options, leurs conséquences, un conseil
  quand les faits le permettent, avec les sources.
- **Audit et plan 10x.** `pm audit <id>` (ou le bouton *Audit*, `/audit` dans Telegram, `/pm-boost` dans Claude
  Code) note un projet sur huit axes, architecture et documentation comprises, trouve ce qui le freine et planifie les
  quelques changements qui multiplieraient son avancement, le plus gros levier d'abord. Chaque constat et chaque étape
  cite un fichier ; les étapes du plan arrivent en propositions, prêtes à confier à un agent. Rien n'est redépensé tant
  que le projet n'a pas changé.
- **Articles en LaTeX.** `pm article <id>` rédige un rapport technique, ou avec `--kind paper` un brouillon d'article
  scientifique, à partir des fichiers du projet : `.tex` + `.pdf`, schémas, sources en annexe. Ce que les fichiers ne
  disent pas reste une case *à compléter* visible, jamais une invention.
- **Orchestrateurs.** Lance une session Claude Code sans écran sur un projet, depuis le navigateur ou Telegram. Mets
  des agents à la suite l'un de l'autre.
- **Bilan du lundi et decks du vendredi** : chaque projet qui a avancé a son deck (10 pages au plus, Beamer `.tex` +
  `.pdf` et HTML), copié sur Google Drive si `slides_drive` est réglé.
- **Français ou anglais** : `"language": "fr"` dans `config.json`. Les fichiers écrits dans une langue se lisent dans
  l'autre.

Bibliothèque standard de Python uniquement. Ni base de données ni serveur à héberger : du Markdown et du JSON dans un
dossier local.

## Prérequis

**Linux**, **Python 3.9+**, **git**, et le **CLI Claude Code** (`claude`) installé et connecté. En option : `gh`,
`notify-send`, un émulateur de terminal, un compte Telegram, `pdflatex` avec les paquets TeX Live usuels (decks et
articles : `tikz`, `adjustbox`, `microtype`, `hyperref` ; sans lui, le `.tex` est quand même écrit).

## Installation

```bash
git clone https://github.com/lrivals/ProjectManager.git ~/src/ProjectManager
cd ~/src/ProjectManager
python3 pm.py init --lang fr     # dossier qui contient tes projets, puis une question par dépôt git trouvé
python3 pm.py install            # hooks Claude Code, hooks git, scan cron, CLAUDE.local.md dans chaque projet
python3 pm.py test-ai            # doit afficher « IA OK »
echo "alias pm='python3 ~/src/ProjectManager/pm.py'" >> ~/.bashrc && source ~/.bashrc
pm ui                            # l'interface, dans ton navigateur
```

`pm init --ai` rédige chaque nouvelle fiche à partir du README et de l'historique git du projet. Tes données vivent dans
`~/.local/share/projectmanager` (ou `PM_HOME`) : le dossier du code ne contient rien de personnel, `git pull` suffit
pour mettre à jour.

## Au quotidien

Ouvre `pm ui`. La page **Aujourd'hui** suffit la plupart du temps : ce qui t'attend maintenant, puis un **plan** par
projet (ses questions, ses tâches cochées d'avance, *Approuver et lancer*) ; sans navigateur, `pm now` dit la même
chose. Le menu n'a que trois onglets : Aujourd'hui, Projets (avec Frise et Journal), Agents (avec Machine). Chaque projet montre son **parcours** : les jalons
sur une ligne à travers le temps, chaque décision et chaque ajout relié au jalon suivant, chaque nœud nommé en quelques
mots simples (`pm story`, haiku, un appel pour tous les projets quand une frise change). Raccourcis : `Ctrl K` aller à, `/` rechercher, `N` lancer un
agent.

Les commandes acceptent aussi les noms français des options (`pm report <id> "…" --jalon "…" --fait "…" --etape "…"`,
`pm explore <id> --voir`, `pm agent … --mode analyse`), et `pm set <id> statut "en pause"`.

## Fiches

Voir [FORMAT.fr.md](FORMAT.fr.md). Repères : `@ia`, `@toi`, `@attente(cause)`, `@taille(S|M|L)`, `@pour(AAAA-MM-JJ)`,
`@verif(commande)` (l'étape n'est cochée que si la commande passe).
Une ligne `suivi:` fait compter l'avancement dans un fichier du projet plutôt que l'estimer.

## Calculs lourds

Les entraînements, benchmarks et balayages de plusieurs projets se disputeraient la machine : mets-les en file.

```bash
pm machine                                  # charge, mémoire, GPU, disque, quel projet utilise quoi
pm job add -p <id> --cpus 8 --ram 12 --hours 3 -- python train.py --epochs 50
pm jobs                                     # la file, et quand chaque tâche partira et finira
pm job stop|approve|first|retry|log <tâche> # les 4 derniers caractères de l'identifiant suffisent
pm job add -p <id> --colab --hours 4 "entraînement sur Colab"    # suivi, pas lancé
```

Une tâche part dès qu'elle tient dans la part de la machine laissée aux tâches (60 % des threads et de la mémoire
quand tu travailles, 90 % quand tu es absent), dans l'ordre des priorités des projets. Elle tourne dans une scope
systemd utilisateur qui lui impose ce qu'elle a déclaré ; à ton retour, les tâches en cours sont ralenties. Les agents
mettent leurs calculs lourds en file ; une tâche demandée par un agent attend ton accord, sauf en `autonomie: libre`.
Détails et réglages `compute_*` : [README anglais](README.md#heavy-computations).

## Place sur Google Drive

Les projets qui gardent leurs jeux sur Google Drive pour Colab (un `tools/get_datasets.sh` dont `DRIVE_REMOTE` vaut
`<remote>:<Dossier>/data`) remplissent le même Drive. `pm drive` les y fait tenir :

```bash
pm drive [--refresh]                        # place libre, puis par projet : archives et runs, état et besoin
pm drive need <id>/<élément> soon           # now | soon | later | never ; --redownload "commande" s'il se retélécharge
pm drive plan                               # ce qu'il faut effacer pour que les envois utiles maintenant ou bientôt tiennent
pm drive free <id>/<élément>…               # efface définitivement, après confirmation
pm drive push <id>/<jeu>                    # met `tools/get_datasets.sh push <jeu>` dans la file de calcul
```

Seul ce qui revient sans le Drive peut être effacé (archive encore dans `data_archives/`, jeu prêt sur l'ordinateur,
jeu déclaré retéléchargeable, runs rapatriés), et c'est revérifié juste avant. L'effacement ne passe pas par la
corbeille, qui compte dans le quota ; chaque effacement est noté dans `state/drive/journal.jsonl`. Le plan garde
`drive_margin_gb` libres et prend d'abord le moins utile. Dans l'interface (Agents › Drive), le plan arrive coché : tu
changes les besoins et les coches, puis tu effaces. Tes fichiers perso, tes mails et tes photos sont comptés, jamais
touchés.

## Audit et articles

```bash
pm audit <id>                    # notes, constats, levier 10x, plan ; gratuit si rien n'a changé (--force pour refaire)
pm perf <id> --add tests -- python -m pytest -q   # déclarer une commande à chronométrer
pm perf <id>                     # durée médiane, flamegraph et fonctions les plus coûteuses, sans IA
pm explore <id> --accepter ID    # garder une étape du plan (ou depuis l'interface, ou Telegram)
pm article <id>                  # rapport technique .tex + .pdf dans <dossier de données>/articles/<id>/
pm article <id> --kind paper --lang en   # brouillon d'article scientifique, en anglais
pm article <id> --ouvrir         # ouvrir le dernier PDF
```

L'audit mesure d'abord sans IA ce qu'un programme peut garantir (structure des dossiers, points d'entrée, plus gros
fichiers source, tests, CI, dépendances, plan du README, guides et schémas, fichiers lourds ou sensibles, état git),
puis un seul appel en lecture seule note les huit axes (cap, architecture, code, vérification, documentation,
reproductibilité, façon de travailler, risques), décrit l'architecture telle qu'il l'a comprise et classe le plan par
gain sur effort. Il ne propose une optimisation que pour une commande mesurée par `pm perf` (py-spy, facultatif, fait le
flamegraph). L'article réutilise ces faits et cette carte de l'architecture. Fonctionnement détaillé et schéma de
l'architecture de ProjectManager : [README anglais](README.md#architecture).

## Agents, rythme et Telegram

Un orchestrateur travaille en mode `plan` (par défaut quand c'est toi qui le lances : un premier tour en lecture seule
prépare le plan et ses questions, ta réponse l'approuve et lance le travail en `agent_plan_then`, `auto` par défaut),
`auto`, `edit` (édition) ou `analysis` (analyse), éventuellement dans une copie isolée (worktree git). Sa méthode suit
les bonnes pratiques publiées : effort dosé (pas de sous-agent pour une petite mission, 3 à 5 au plus), lecture en
parallèle libre mais écriture en parallèle seulement dans des worktrees séparés, et vérification d'un changement
important par un sous-agent neuf en lecture seule. Un **détecteur de boucle** sans IA arrête (statut *bloqué*) un tour
qui répète le même appel (`agent_loop_repeat`, 5) ou reste muet (`agent_idle_minutes`, 60 min). Le tiroir « Lancer »
propose deux modèles de mission : **relecture en équipe** (4 relecteurs en lecture seule, chacun son angle, puis les vrais
problèmes corrigés) et **meilleur de N** (N essais en worktree, le meilleur score fusionné s'il bat le départ). Sa consigne lui interdit push, publication, suppression de données et commits non demandés :
**c'est une consigne, pas un bac à sable, relis son travail.** Un projet en `autonomie: libre` avance seul quand le
quota le permet, toujours en `auto` : il lance d'abord les tests et répare ce qui est cassé, avance d'une étape à la
fois et laisse le dépôt propre. Il ne pousse que si `"pace_push": true`. Le plafond hebdomadaire (`explore_quota`, 70 % par défaut)
s'applique à toute l'automatisation.

**Factory** (`pm factory`) : avec `factory_dir` et une liste d'idées dans `factory.md` (dossier de données,
`## mon-projet | Nom` puis l'idée ; le texte avant la première idée sert de consignes), un agent démarre un nouveau projet
quand aucun projet autonome ne peut recevoir d'agent et que le quota consommé est 20 points (`factory_behind`) sous la
part de semaine écoulée. En 6 lancements au plus, il fait un prototype et `docs/dossier.md` : résultats, datasets à
récupérer, entraînements à lancer. Tu décides ensuite : `pm factory promote <nom>` ou `pm factory drop <nom>` (rien n'est
effacé). `pm factory start [nom]` n'attend pas le retard du quota.

`pm telegram` relie un bot (@BotFather) : `/today`, `/decisions`, `/launch`, `/agents`, `/projects`, `/check`,
`/waiting`, `/explore`, `/audit`, `/article`, `/journal`, `/jobs`, `/settings`, `/mission` (les anciennes commandes `/jour`, `/lancer`… marchent
aussi). Les messages d'un bot passent en clair chez Telegram : `pm set <id> telegram non` masque un projet.

## Confidentialité

Tout reste sur ton ordinateur, sauf ce que tu envoies à Anthropic par Claude Code (fiches, extraits d'activité,
fichiers lus par les agents) et, si tu l'actives, à Telegram. Les agents de l'explorateur, de l'audit, des articles
et des briefs sont en lecture seule, enfermés dans le dossier du projet. L'audit nomme les fichiers qui ressemblent à
des secrets (`.env`, clés) sans les ouvrir. Audits et articles sont écrits dans ton dossier de données
(`state/audits/`, `articles/`), jamais dans le projet ; Telegram n'envoie pas le PDF d'une fiche en `drive: non`.

**Tu travailles sur un fork public ?** `python3 tools/privacy_check.py --init` dresse la liste de tes mots privés
(noms de projets, personnes, ton nom, ton dossier personnel) dans ton dossier de données, et `--install` ajoute des
hooks git locaux qui refusent tout commit ou push qui en contient un.

## Réglages, commandes, tests

Les réglages, la liste complète des commandes et le fonctionnement interne sont décrits dans le
[README anglais](README.md#configuration). Tests : `python3 -m unittest discover tests`.

## Licence

[MIT](LICENSE)
