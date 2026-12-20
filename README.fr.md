# ProjectManager

**Suivi automatique de projets pour qui mène beaucoup de projets avec [Claude Code](https://claude.com/claude-code).**
Il voit sur quoi tu travailles, rédige de courts comptes rendus de session, tient à jour une fiche par projet, et te dit
chaque jour ce qui t'attend, ce qu'un agent peut faire seul, et ce qui est bloqué.

[English version](README.md)

- **Suivi sans effort.** Les hooks de Claude Code, les hooks git et un scan toutes les 20 minutes détectent les
  sessions. À la fin d'une session, un petit modèle rédige un compte rendu de 2 à 4 phrases et met la fiche à jour.
- **Étapes typées.** Chaque étape dit qui peut la finir : `@ia` (un agent, seul, sur ce PC), `@toi` (décision,
  relecture, réunion), `@attente(cause)` (matériel, tiers). L'interface les trie pour toi.
- **Propositions avec preuve.** Un agent en lecture seule explore un projet et propose les quelques étapes qui comptent,
  les décisions à prendre et les corrections de la fiche. Chaque proposition cite un fichier ; un programme vérifie que
  la citation y est, sinon elle est écartée. Rien n'entre dans une fiche sans ton clic.
- **Des fiches qui restent justes.** Chaque nuit, les fiches qui ont le plus changé sont relues contre les fichiers du
  projet, même s'il est occupé : une ligne que les fichiers contredisent t'arrive en correction, avec sa citation. Un
  compte rendu qui nomme une étape sans pouvoir la citer propose la ligne la plus proche au lieu de deviner.
- **Fiches de décision.** Pour une étape qui attend ton choix : l'enjeu, les options, leurs conséquences, un conseil
  quand les faits le permettent, avec les sources.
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
`notify-send`, un émulateur de terminal, un compte Telegram.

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

Ouvre `pm ui`. La page **Aujourd'hui** suffit la plupart du temps ; sans navigateur, `pm now` dit la même chose. Les
pages Projets, Frise, Agents, Machine et Journal donnent le reste. Raccourcis : `Ctrl K` aller à, `/` rechercher, `N` lancer un
agent.

Les commandes acceptent aussi les noms français des options (`pm report <id> "…" --jalon "…" --fait "…" --etape "…"`,
`pm explore <id> --voir`, `pm agent … --mode analyse`), et `pm set <id> statut "en pause"`.

## Fiches

Voir [FORMAT.fr.md](FORMAT.fr.md). Repères : `@ia`, `@toi`, `@attente(cause)`, `@taille(S|M|L)`, `@pour(AAAA-MM-JJ)`.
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

## Agents, rythme et Telegram

Un orchestrateur travaille en mode `auto`, `edit` (édition) ou `analysis` (analyse), éventuellement dans une copie
isolée (worktree git). Sa consigne lui interdit push, publication, suppression de données et commits non demandés :
**c'est une consigne, pas un bac à sable, relis son travail.** Un projet en `autonomie: libre` avance seul quand le
quota le permet ; il ne pousse que si `"pace_push": true`. Le plafond hebdomadaire (`explore_quota`, 70 % par défaut)
s'applique à toute l'automatisation.

`pm telegram` relie un bot (@BotFather) : `/today`, `/decisions`, `/launch`, `/agents`, `/projects`, `/check`,
`/waiting`, `/explore`, `/journal`, `/jobs`, `/settings`, `/mission` (les anciennes commandes `/jour`, `/lancer`… marchent
aussi). Les messages d'un bot passent en clair chez Telegram : `pm set <id> telegram non` masque un projet.

## Confidentialité

Tout reste sur ton ordinateur, sauf ce que tu envoies à Anthropic par Claude Code (fiches, extraits d'activité,
fichiers lus par les agents) et, si tu l'actives, à Telegram. Les agents de l'explorateur et des briefs sont en
lecture seule, enfermés dans le dossier du projet.

**Tu travailles sur un fork public ?** `python3 tools/privacy_check.py --init` dresse la liste de tes mots privés
(noms de projets, personnes, ton nom, ton dossier personnel) dans ton dossier de données, et `--install` ajoute des
hooks git locaux qui refusent tout commit ou push qui en contient un.

## Réglages, commandes, tests

Les réglages, la liste complète des commandes et le fonctionnement interne sont décrits dans le
[README anglais](README.md#configuration). Tests : `python3 -m unittest discover tests`.

## Licence

[MIT](LICENSE)
