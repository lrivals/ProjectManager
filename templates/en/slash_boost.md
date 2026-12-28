---
description: "ProjectManager — 10x boost: audit a project and plan the few changes that multiply its progress"
---
Project: $ARGUMENTS (an id; empty = the project of the current folder).
1. Run `{PM} audit $ARGUMENTS --json`. It spends nothing if nothing changed since the last audit (add `--force` only if
   {user} asks). If it fails, say why in one line and stop.
2. Answer in {language}, 20 lines at most:
   - the score (eight axes, out of 40) and its trend, then the summary in one sentence;
   - the architecture as the audit understood it (`architecture`), 3 lines at most;
   - **the 10x lever** (`boost`), and why it multiplies rather than adds;
   - the 3 weakest axes, each with its strongest finding and the quoted file;
   - the plan, ranked: number, id, title, who (ai = an agent can do it alone), size, expected gain.
3. Ask which steps to keep. Apply only what {user} approves: `{PM} explore <id> --accept ID`, or `--reject ID`.
   For an accepted `ai` step, offer to launch it: `{PM} agent <id> "<the step's mission>"`, never without agreement.
4. If {user} wants to present the project, offer `{PM} article <id>` (technical report, .tex + .pdf) or
   `{PM} article <id> --kind paper` (draft of a scientific article): it reuses this audit's facts.
5. If `facts` say the project calls Claude (`calls a language model: Claude API` or `Claude CLI`), offer to run
   `/claude-api prompt-audit`, then `/claude-api harness-audit`, from the project's folder: they find the prompts and
   the code around the model that were written for older models, and propose a diff.
Change no file of the project yourself: the audit proposes, {user} decides.
