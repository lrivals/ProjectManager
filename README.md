# ProjectManager

**Automatic project tracking for people who juggle many projects with [Claude Code](https://claude.com/claude-code).**
It notices what you work on, writes short session reports, keeps one card per project up to date, and every day tells
you what is waiting for you, what an agent could do on its own, and what is blocked.

[Version française](README.fr.md)

![The "Today" page](docs/today.png)

- **Zero-effort tracking.** Claude Code hooks, git hooks and a 20-minute scan detect sessions. When a session ends, a
  small model writes a 2–4 sentence report and updates the project's card. Nothing to fill in.
- **Typed next steps.** Each step says who can finish it: `@ai` (an agent, alone, on this computer), `@me` (a decision,
  a review, a meeting), `@wait(cause)` (hardware, a third party). The interface sorts them for you.
- **A plan first, approved in one gesture.** A read-only agent reads a project and the notes earlier agents left for
  you, folds the duplicates, and prepares its plan: the few questions only you can answer (a clear question in plain
  words, two to four answers, a recommendation when the facts support one, the technical details folded), then the
  tasks. Each element quotes a file or an agent's note; a program checks the quote, otherwise it is dropped. You answer,
  untick what you do not want, approve: one agent carries out all the project's tasks with your answers, so it does not
  come back at the end with the same questions. Nothing enters a card without your click.
- **Cards that stay true.** Each night, the cards that changed the most are read against the project's files, busy
  projects included: a line the files contradict comes to you as a correction, with its quote. A session report that
  names a step it cannot quote proposes the closest line instead of guessing.
- **Decision briefs.** For a step that needs your choice, an agent writes a one-page brief: what is at stake, the
  options, their consequences, a recommendation when the facts support one, with sources.
- **Audit and 10x plan.** `pm audit <id>` (or the *Audit* button, `/audit` in Telegram, `/pm-boost` in Claude Code)
  scores a project on eight axes, architecture and documentation included, finds what holds it back, and plans the few
  changes that would multiply its progress, the biggest lever first. Each finding and step quotes a file; the plan's
  steps arrive as proposals, ready to hand to an agent. Nothing is spent again while the project did not change.
- **Articles in LaTeX.** `pm article <id>` writes a technical report, or `--kind paper` the draft of a scientific
  article, from the project's own files: `.tex` + `.pdf`, diagrams, sources in an appendix. What the files do not give
  stays a visible *to complete* box instead of an invention.
- **Orchestrators.** Launch a headless Claude Code session on a project from the browser or from Telegram. It splits the
  mission, delegates to subagents, checks the work and reports back. Queue agents one after another.
- **Weekly review and Friday decks.** Every Monday a review and a ranked priority list. Every Friday evening, each
  project that moved gets its own short deck (10 pages at most: context, the week at a glance, what was done in bullets
  and diagrams, next steps), as Beamer `.tex` + `.pdf` and as HTML, in `slides/<week>/`. With `"slides_drive":
  "gdrive:Some-Folder"` in config.json they are copied to Google Drive with rclone (a card with `drive: no` stays
  local), then announced on the desktop and in Telegram.
- **English or French.** The interface, the Telegram bot, the AI's writing and the project files follow
  `"language"` in `config.json`. Files written in either language are read in both.

Python standard library only. No database, no server to host: everything is Markdown and JSON in one local folder.

## Requirements

- **Linux** (the scan, hooks and process checks use `/proc`, `cron` and `fcntl`). macOS is not supported yet.
- **Python 3.9+** and **git**.
- **Claude Code CLI** (`claude`), installed and logged in. ProjectManager calls it with `claude -p`; the cost of the
  automatic reports is small (a Haiku call per session), agents and explorations use your subscription or API budget.
- Optional: `gh` (pull requests and CI status), `notify-send` (desktop notifications), a terminal emulator (to resume
  an agent's session by hand), a Telegram account, `pdflatex` with the usual TeX Live packages (Friday decks and
  articles: `tikz`, `adjustbox`, `microtype`, `hyperref`; without it the `.tex` is still written).

## Installation

```bash
git clone https://github.com/lrivals/ProjectManager.git ~/src/ProjectManager
cd ~/src/ProjectManager
python3 pm.py init          # language, folder that holds your projects, then one question per git repository found
python3 pm.py install       # Claude Code hooks, git post-commit hooks, cron scan, CLAUDE.local.md in each project
python3 pm.py test-ai       # should print "AI OK"
echo "alias pm='python3 ~/src/ProjectManager/pm.py'" >> ~/.bashrc && source ~/.bashrc
pm ui                       # the interface, in your browser
```

- `pm init --ai` drafts each new card from the project's README and git history (one AI call per project).
- `pm init --yes --root ~/code` adds every repository under `~/code` without asking.
- `install` backs up `~/.claude/settings.json` to `settings.json.bak-pm` first. You can run it again safely.
- Your data lives in `~/.local/share/projectmanager`. To keep it elsewhere, run `pm init --home ~/somewhere` first (or
  set `PM_HOME`). The code folder holds no personal data, so you can `git pull` updates at any time.

## Daily use

Open `pm ui`. The **Today** page is enough most days. Without a browser, `pm now` says the same thing.

| Page | What you do there |
|---|---|
| Today | What needs you now (an agent's question, a job, a PR, a step due this week), then one **plan** per project: its questions, its tasks ticked by default, *Approve and launch*. *Launch the plans without a question* sends every plan that asks nothing in one click |
| Projects | Gallery or table, search, filters; the Timeline and Journal pages are its sub-tabs |
| A project | Its **path**: milestones on a line through time, each decision and addition linked to the next milestone, every node named in a few simple words; tick, add, type or hand over a step; explore; change status, priority, due date; record an event; repositories and PRs |
| Projects › Timeline | Every project over time, from one month to the whole history |
| Projects › Journal | Session reports, weekly reviews, priorities |
| Agents | Follow an orchestrator and its subagents live, answer it, stop it, resume it in a terminal |
| Agents › Machine | Load, memory, GPU, use per project; the queue of heavy jobs and when each one should start |

Shortcuts: `Ctrl K` go to, `/` search, `N` launch an agent, `Ctrl Enter` send an answer.

The interface can launch agents, so it is locked: local address only, plus a private key (`state/ui.key`) that
`pm ui` hands to your browser. If the page says "Interface locked", run `pm ui` again.

## Project cards

Each project is a folder `projects/<id>/` holding `PROJECT.md` (the card, editable by hand) and `timeline.md`
(append-only). See [FORMAT.md](FORMAT.md).

```markdown
---
id: solar-logger
name: Solar logger
status: active
progress: 35
paths: code/solar-logger
---

## Goal
An ESP32 board that logs a small solar panel's output.

## Current state
- Logger writes to the SD card; calibration still missing.

## Next steps
- [ ] Calibrate the current sensor @ai @size(M)
- [ ] Choose the storage format: CSV or SQLite @me
- [ ] Measure a full sunny day @wait(sunny weather) @due(2027-03-01)

## Blockers / open questions
- No sun this week
```

| Marker | Meaning | Where it shows |
|---|---|---|
| `@ai` | An agent can do it and check it alone on this computer | Ready to launch |
| `@me` | Decision, review, sending, meeting, sudo | For you |
| `@wait(cause)` | Blocked by hardware or a third party | Waiting, grouped by cause |
| none | Not sorted yet, never offered to an agent | To check |

Optional: `@size(S|M|L)` (under an hour, half a day, longer) and `@due(YYYY-MM-DD)`.

**Counted progress.** A `tracking:` line tells which project file to count (a table of work items, checkboxes, a CSV…).
Progress is then `done/total`, updates itself, and neither the AI nor the interface can change it. Without it, progress
is an estimate, shown as such.

## How it works

| When | Who | Cost |
|---|---|---|
| You open Claude Code in a project folder | `SessionStart` hook: marks the session open, injects the compact card (~250 tokens) | ~0 |
| A major step forward | Claude runs `pm report <id> "…"` by itself, as `CLAUDE.local.md` asks | ~0 |
| You write “end of session” (or “fin de session”) | `UserPromptSubmit` hook: Claude makes its last `pm report` (finished steps ticked); after its answer the `Stop` hook closes the session, as when you close Claude Code below. An orchestrator answered this way ends as finished | ~0, then ~5k if needed |
| You close Claude Code | `SessionEnd` hook: commits, changed files and a transcript excerpt, then a report written by **haiku** | ~5k tokens |
| You work outside Claude (editor, LaTeX, commits) | `cron` runs `pm scan` every 20 min; 60 min of silence closes the session | 0, then ~5k |
| Monday morning, computer on | `pm weekly`: review, priorities, plan of the week (**sonnet**) | a few thousand tokens |
| Friday from 5 pm, computer on | `pm slides`: one deck per project that moved (**sonnet**, needs pdflatex) | a few thousand tokens per project |
| Each night from 2 am | exploration of up to 3 active projects that moved (**sonnet**, read-only) | a few cents per project |
| On demand | `pm audit`: scores, findings, the 10x lever and a ranked plan (**sonnet**, read-only); reused while nothing changed | a few cents to `audit_budget` |
| On demand | `pm article`: a LaTeX report or article draft, compiled with pdflatex (**sonnet**, read-only) | up to `article_budget` |
| The scan, when a timeline got new events | `pm story`: a few simple words per node of the projects' paths (**haiku**, one call for every project, kept until the node changes) | a few hundred tokens |
| Then | check of up to 3 cards that changed the most since their last check: only lines the project's files contradict, proposed as *cards to correct*; busy projects too (read-only) | a few cents per card |

### Architecture

```mermaid
flowchart LR
  subgraph collect["Collect (no AI)"]
    H["Claude Code hooks<br/>git hooks"] --> E[("state/events.jsonl<br/>state/pending/")]
    C["cron: pm scan"] --> E
  end
  E --> W["Report writer<br/>claude -p, haiku"]
  W --> K[("PROJECT.md<br/>one card per project")]
  W --> TL[("timeline.md")]
  TL --> ST["pm story<br/>haiku, cached"]
  ST --> SS[("state/story/")]
  subgraph read["Read-only agents (claude -p: Read, Grep, Glob)"]
    X["pm explore"]
    A["pm audit"]
    R["pm article"]
  end
  K --> X & A & R
  X --> P[("state/proposals/")]
  A --> P
  A --> AU[("state/audits/")]
  R --> AR[("articles/&lt;id&gt;/ .tex .pdf")]
  P -->|"your click"| K
  P --> G["pm agent<br/>orchestrators"]
  K --> U["pm ui · Telegram · dashboard · Friday decks"]
  SS -->|"words of the path"| U
```

| Module | Role |
|---|---|
| `pm.py` | Cards, collection (hooks, scan, git), session reports, weekly review, commands |
| `pm_tracking.py` | Steps and their markers, counted progress |
| `pm_explore.py` | The read-only AI call shared by the explorer, the audit and the articles; quote checking; proposals |
| `pm_audit.py` | Measured facts, audit, improvement plan |
| `pm_perf.py` | Durations, flamegraphs and hottest functions of the declared commands |
| `pm_article.py` | Articles: digest, checked sections, LaTeX layout |
| `pm_brief.py` | Decision briefs |
| `pm_story.py` | A project's path: one node per day and type of event, named in a few simple words, cached by fingerprint |
| `pm_agents.py`, `pm_pace.py`, `pm_compute.py` | Orchestrators, autonomous rhythm and quota, queue of heavy jobs |
| `pm_slides.py` | Friday decks; its LaTeX helpers (escaping, TikZ diagrams, pdflatex) serve the articles too |
| `pm_ui.py` + `ui.html`, `pm_telegram.py`, `pm_today.py` | Interface, bot, the "Today" page |
| `pm_i18n.py`, `locales/` | English and French |

### Audit and articles

`pm audit` first measures what a program can vouch for, without AI: per folder, git's list of files (or a bounded walk),
the main folders and their weight, entry points, the largest source files, tests, CI, declared dependencies and lock
files, the README's outline, guides and diagrams, heavy or secret-looking files (named, never opened), and git's state.
One read-only call then reads the files it needs and returns, as JSON with a fixed schema: a score from 0 to 5 on
**direction, architecture, code, verification, documentation, reproducibility, workflow and risks**, the architecture
as it understood it (`path: role -> what it uses`), up to 8 findings and up to 6 plan steps ranked by gain over effort,
the **10x lever** first. A finding or a step whose quote is not in the quoted file is dropped. The steps join the
explorer's proposals: accept them with `pm explore <id> --accept ID`, or from the interface or Telegram, and an `@ai`
step can go straight to an agent. The audit is recorded in `state/audits/<id>.json` (history, trend of the score) and
`state/audits/<id>.md` (the last report). A fingerprint of the commits, the uncommitted files, the card and the folder
listing makes a second `pm audit` free while nothing changed; `--force` redoes it.

`pm perf` gives the audit measured durations, without AI. Declare once the commands worth watching
(`pm perf <id> --add tests -- python -m pytest -q`); `pm perf <id>` then runs each one three times, keeps the median, and
profiles two more runs with [py-spy](https://github.com/benfred/py-spy) if it is installed (optional): a flamegraph (SVG) and
the hottest functions, in `state/perf/`. One measure at a time on the machine. `--folder` runs the same command in another
copy of the project, to compare a branch. The audit may suggest an optimisation only for a command measured this way.

`pm article` reuses the audit's facts and architecture map. The agent writes the sections (plain text, optional
diagrams of the Friday decks' kinds), each with 1 to 4 quotes; a section whose quotes are not found is printed with an
*unverified* mark. The code escapes the text for LaTeX, lays it out and compiles it twice with pdflatex; if a diagram
breaks the compilation, the article is compiled again without diagrams. Files go to `<data folder>/articles/<id>/`:
`.json` (the content), `.tex` (edit it freely) and `.pdf`. Telegram sends the PDF only for a card without `drive: no`.

Components only talk through files: `state/events.jsonl` (append-only log) and `state/pending/<project>.json`
(activity not summarized yet). If the AI is unreachable nothing is lost: the report waits and the scan tries again.

The report writer sees every open step of the card and the project's autonomy. It only ticks a step or lifts a
blocker that it quotes word for word; when it names one that matches no single line, the closest line comes to you as
a *card to correct* (Today page, Telegram), and nothing changes until you confirm. A claim with no close line is
logged as `summary_unmatched`.

`pm docs` writes a block in each project's `CLAUDE.local.md` (excluded from git locally, never committed). Only the
text between the `pm:begin` and `pm:end` markers is regenerated.

## Agents

An **orchestrator** is a headless Claude Code session launched in the project folder. It reads the project's own
instructions, splits the mission, delegates to subagents, checks, then reports with `pm report`.

| Mode | What it may do |
|---|---|
| `plan` (default for your launches) | First a read-only turn: the plan, with its questions and proposed answers. Your answer approves it and resumes the same session in `agent_plan_then` (`auto` by default) |
| `auto` | Change files and run commands; an automatic check blocks risky actions |
| `edit` | Change files; commands not already allowed, tests included, are refused |
| `analysis` | Read and propose a plan, change nothing |

- If it needs a decision, it stops and waits for your answer; your answer resumes the same session.
- **Its method** follows the published practice on agent orchestration (Anthropic, Cognition, Google, MAST): the effort
  sized to the mission (no subagent for a small one, 3 to 5 at a time at most); subagents read in parallel freely but
  write in parallel only on separate files, each in its own worktree; a short brief for each (scope, what not to touch,
  done criterion, a short answer); a significant change checked by a fresh read-only subagent that did not write it.
- **Loop watchdog**, without AI: a turn that repeats the same tool call `agent_loop_repeat` times in a row, goes round
  the same two actions for 12 calls, or shows nothing for `agent_idle_minutes`, is stopped as *blocked*, with the
  reason. Running the tests after each different fix is not a loop.
- **Checked steps**: a step ending with `@check(command)` is ticked by `pm report --done` only if the command passes
  (see [FORMAT.md](FORMAT.md)); the night explorer may propose one, which enters the card when you keep the step.
- **Mission templates** in the Launch drawer: **team review** (4 read-only reviewers, one angle each: usability,
  simplicity, edge cases, security; the orchestrator checks each finding and fixes the real ones) and **best of N** (N
  attempts in separate worktrees, the best score merged only if it beats the start).
- **Isolated copy**: it works in a git worktree, on the branch `worktree-pm-<id>`. Merging it is up to you.
- **Queue**: beyond `agent_max` agents, the others wait. One agent at a time per folder, unless isolated.
- **Ceiling**: an API-equivalent cost ceiling per turn. Beyond it, the agent stops; answer "continue" for a new turn.
- Its instructions forbid pushing, publishing, deleting data and unrequested commits. **These are instructions, not a
  sandbox: review its work.**

### Autonomous projects

A project set to `autonomy: full` (`pm set <id> autonomy full`) moves on by itself: at each scan, if one of its
repositories has no agent and the quota allows it, an agent resumes the work there (always in `auto`: nobody answers a
plan at night). It first runs the project's tests and fixes what is broken, then carries one step at a time through
with its tests, and leaves the repository clean. It commits and merges locally; it
pushes only if you set `"pace_push": true`. The weekly-quota ceiling (`explore_quota`, 70 % by default, 100 % in the
last `pace_release` hours before the reset) applies to every automatic call. `pm pace` shows where things stand.

### Factory: new projects when the quota is left unused

Set `factory_dir` and write a list of ideas in `factory.md`, in the data folder (`## my-project | Name`, then the idea;
the text before the first idea is given to every agent as rules). When no autonomous project can receive an agent and
the weekly quota used is `factory_behind` (20 points) below the share of the week gone, an agent takes the next idea,
creates its folder and a local git repository, and builds a prototype in at most 6 launches. It ends with
`docs/dossier.md`: measured results, datasets to fetch, trainings to run. It is told not to push, publish, or download
more than 200 MB. One project is built at a time, and at most 3 wait for your decision:

```bash
pm factory                                  # the list, its state, why nothing starts
pm factory start [my-project]               # now, without waiting for the quota to be late
pm factory promote my-project [--autonomy full]   # it gets its own card; the folder does not move
pm factory drop my-project                  # nothing is deleted
```

## Heavy computations

Trainings, benchmarks and sweeps from several projects would fight over the machine. Put them in a queue instead:

```bash
pm machine                                  # load, memory, GPU, disk, which project uses what
pm job add -p <id> --cpus 8 --ram 12 --hours 3 -- python train.py --epochs 50
pm jobs                                     # the queue, and when each job should start and end
pm job stop|approve|first|retry|log <job>   # the last 4 characters of the identifier are enough
pm job add -p <id> --colab --hours 4 "training on Colab"    # followed, not launched
```

- A job starts as soon as it fits in the share of the machine left to jobs: `compute_active` (60 %) of the threads and
  memory while you work, `compute_idle` (90 %) when you are away (no keyboard or mouse for `compute_idle_minutes`, no
  Claude Code session open). Jobs leave in the order of their projects' priority scores.
- A smaller job may pass a big one that does not fit yet, unless the big one has waited `compute_starve_hours` or was
  put first (`pm job first`).
- Each job runs in a systemd user scope (`CPUQuota`, `MemoryMax`, no swap): it cannot take more than it declared. When
  you come back, running jobs are slowed down to the active share; memory is never taken back. Without a systemd user
  session, jobs only run under `nice`.
- `--hours` is an estimate: it feeds the forecast (assumed away from 23 h to 8 h), not a time limit.
- Agents are told to queue their heavy computations rather than run them. A job asked by an agent waits for your
  approval (Today page, Telegram, `pm job approve`), unless the project is `autonomy: full`; it may then take at most
  `compute_agent_share` (75 %) of the machine.
- `--gpu` needs a working NVIDIA driver (`nvidia-smi`); one GPU job at a time.

## Google Drive space

Projects that keep their datasets on Google Drive for Colab (a `tools/get_datasets.sh` whose `DRIVE_REMOTE` names
`<remote>:<Folder>/data`, as the drive-data-archives layout does) fill the same Drive. `pm drive` keeps them within it:

```bash
pm drive [--refresh]                        # free space, then per project: archives and runs, their state and need
pm drive need <id>/<item> soon              # now | soon | later | never; --redownload "command" if it comes back so
pm drive plan                               # what to erase so that the uploads needed now or soon fit
pm drive free <id>/<item>…                  # erase for good, after a confirmation
pm drive push <id>/<dataset>                # queue `tools/get_datasets.sh push <dataset>` as a job
```

- Items: one archive `<Folder>/data/<dataset>.tar` per dataset, and run folders under `<Folder>/runs/` grouped by
  their first `drive_runs_depth` folders (one under `drive_runs_min_mb` joins its parent). Anything else of the Drive
  (your own files, mail and photos) is counted, never touched.
- Only what can come back without the Drive can be erased: the archive is still in `data_archives/` with the same
  size, the dataset is still ready on the computer, it was declared re-downloadable, or every file of a run folder is
  in the repository (harvested). This is checked again on the Drive and on the computer right before erasing.
- Erasing skips the trash, because Drive counts it in the quota. Each erase goes to `state/drive/journal.jsonl` with
  the way to get the item back.
- The plan leaves `drive_margin_gb` free. It takes the least needed first (never, then later, then soon; never what
  is needed now), then the projects with the lowest score, then the biggest items. In the interface (Agents › Drive)
  the plan comes ticked; you change the needs and the ticks, then erase.
- The scan measures again every `drive_refresh_hours` (`drive_auto`). Telegram tells you once when an upload needed
  now or soon no longer fits.

## Telegram (optional)

`pm telegram` links a bot in two minutes: create one with @BotFather, paste its token, send the code shown.

`/today`, `/decisions`, `/launch`, `/agents`, `/projects`, `/check`, `/waiting`, `/explore`, `/audit`, `/article`,
`/journal`, `/jobs`, `/settings`, `/mission <project> <text>`. Every launch asks for a confirmation that shows what goes
to the agent. A finished audit arrives with its score, the 10x lever and one button per plan step; a finished article
arrives as its PDF, except for a card with `drive: no`, whose PDF stays on the computer.

- The computer polls Telegram: no port is opened. When the computer is off, nothing answers.
- Only your account is listened to. Whoever takes over your Telegram account can launch agents on your computer:
  turn on two-step verification.
- A bot's messages go through Telegram's servers in clear. `pm set <id> telegram no` hides a project completely.

## Configuration

`pm config` shows `config.json`; `pm config <key> <value>` changes a key.

| Key | Default | Meaning |
|---|---|---|
| `language` | `en` | `en` or `fr`: interface, AI output, project files |
| `user_name` | empty | How the AI prompts call you |
| `user_context` | empty | One or two sentences the weekly planner should know (job, working hours…) |
| `docs_root` | `~` | Where relative project paths start |
| `idle_minutes` | 60 | Silence that closes an inferred session |
| `model_session` / `model_weekly` | haiku / sonnet | Models of the reports and of the weekly review |
| `story_model`, `story_auto` | empty (= `model_session`), true | Words of the projects' paths: model, and whether the scan names new nodes |
| `agent_model`, `agent_mode`, `agent_budget`, `agent_max` | opus, plan, 10, 3 | Orchestrator defaults |
| `agent_plan_then` | auto | Mode of a `plan` launch once you approve its plan (`auto` or `edit`) |
| `agent_loop_repeat`, `agent_idle_minutes` | 5, 60 | Loop watchdog: same call in a row, minutes without activity (0: off) |
| `step_check_minutes` | 10 | Longest run of a step's `@check(command)` before `pm report --done` ticks it |
| `explore_model`, `explore_budget`, `explore_max`, `explore_auto` | sonnet, 1, 3, true | Night exploration |
| `audit_model`, `audit_budget` | empty (= `explore_model`), 1.5 | Audit, on demand only: model and dollar ceiling |
| `article_model`, `article_budget` | empty (= `explore_model`), 2 | Articles, on demand only: model and dollar ceiling |
| `check_max`, `check_budget` | 3, 0.3 | Night check of the cards: how many (0: none), dollar ceiling per card |
| `explore_quota` | 0.70 | Share of the weekly quota automation may use |
| `pace_auto`, `pace_push`, `pace_release` | true, false, 6 | Autonomous projects |
| `factory_dir`, `factory_behind` | empty, 0.20 | Factory: folder of the new projects (empty: off), how late the weekly quota must be |
| `compute_active`, `compute_idle`, `compute_idle_minutes` | 0.6, 0.9, 15 | Share of the machine heavy jobs may take while you work, while you are away, and when you count as away |
| `compute_starve_hours`, `compute_ram_margin_gb`, `compute_agent_share` | 6, 4, 0.75 | Wait after which nothing passes ahead of a job; memory always left free; ceiling of a job asked by an agent |
| `slides_drive` | empty | rclone destination of the Friday decks, e.g. `gdrive:ProjectManager-Slides` |
| `drive_auto`, `drive_refresh_hours`, `drive_margin_gb` | true, 3, 5 | Drive space: measured by the scan, how often, room the plan always leaves free |
| `drive_runs_depth`, `drive_runs_min_mb` | 3, 100 | Run folders on the Drive: grouped by their first folders; a smaller group joins its parent |
| `editor` | `code` | Command that opens a folder in your editor |
| `ui_port` | 8765 | Port of the interface |
| `notifications` | true | Desktop notifications through `notify-send` |
| `auto_summarize` | true | Write the session report as soon as a session ends (false: only `pm summarize`) |
| `llm_cmd` | `["claude", "-p", "--model", "{model}"]` | Command of the short AI calls (reports, weekly review) |
| `check_network` | true | Test that the API answers before an AI call, so that an outage does not count as a failure |
| `ignore_dirs`, `ignore_ext` | environments, builds, data, archives… / binaries, weights, logs | What the activity scan and the document search skip |
| `max_walk_files` | 30000 | Files walked at most per folder outside git (the scan logs `walk_truncated` when it stops) |

After changing the language, run `pm docs` and `pm install` to rewrite the instructions in the new language.

## Commands

```bash
pm now                            # for you, ready to launch, waiting, to check
pm status --brief                 # ranking + next steps
pm show <id>                      # a project's card
pm start <id> / pm end <id>       # a session outside Claude Code (editor, LaTeX…), reported at the end
pm explore <id>                   # prepare the project's plan (--show, --accept ID, --reject ID, --decide ID "choice")
pm explore <id> --check           # only look for lines of the card that the project's files contradict
pm audit [id]                     # audit + improvement plan, the 10x lever first (--show, --force, --json)
pm perf <id>                      # time the declared commands, flamegraph (--add NAME -- command, --show, --folder, --json)
pm article [id] --kind paper      # LaTeX article (.tex + .pdf): report (default) or paper; --lang, --show, --open
pm brief <id>                     # explain the open decisions
pm story [id]                     # name the nodes of the paths in simple words (--show to read them)
pm report <id> "What was done" --milestone "..." --done "step" --step "new step @ai" --unblock "..."
pm log <id> DECISION "Text"
pm set <id> priority 1            # also: status, due, progress, tracking, autonomy, telegram, drive
pm undo <id>                      # restore the previous version of the card (30 kept)
pm new <id> "Name" path/to/folder
pm agent <id> "Mission" --mode analysis   # --model, --budget, --worktree, --folder, --after
pm agents / pm agent-reply <run> "..." / pm agent-stop <run>
pm machine / pm jobs / pm job add -p <id> --cpus 8 --ram 12 --hours 3 -- <command>
pm drive [--refresh] / pm drive plan / pm drive need|free|push <id>/<item>
pm weekly / pm slides / pm pace / pm summarize --all
pm factory [start|promote|drop <name>]    # new projects built when the quota is left unused
pm ui [--stop]                    # the interface
pm render                         # regenerate dashboard.html
pm set-claude /path/to/claude     # when the hooks and the cron do not find `claude`
```

Inside Claude Code, `/pm` gives the most useful actions and a plan for the day.

## Privacy

Everything stays on your computer, except what you send to Anthropic through Claude Code (cards, activity excerpts,
files the agents read) and, if you enable it, to Telegram. Agents launched by the explorer, the audit, the article
writer and the brief writer are read-only and locked inside the project folder; they never open other projects' cards.
The audit names files that look secret (`.env`, keys) without opening them. Audits and articles are written in your
data folder (`state/audits/`, `articles/`), never in the project, and nothing uploads them. Session transcripts are only
summarized into the project whose files were written.

**Working on a public fork?** `python3 tools/privacy_check.py --init` builds a list of your private words (project
names, people, your name, your home folder) in your data folder, and `--install` adds local git hooks that refuse any
commit or push containing one of them.

## Tests

```bash
python3 -m unittest discover tests      # ~210 tests, a fake `claude`, no network, no real data
python3 tools/i18n_keys.py fr           # strings missing from the French catalog (should print {})
```

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Translations into other languages are welcome: add `locales/<code>/` and
`templates/<code>/`, and the vocabulary of project files in `pm_i18n.py`.

## License

[MIT](LICENSE)
