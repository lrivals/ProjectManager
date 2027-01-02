---
description: "ProjectManager — 10x boost: audit a project and plan the few changes that multiply its progress"
---
Project: $ARGUMENTS (an id; empty = the project of the current folder).
1. Speed: run `{PM} perf <id> --show`.
   - Workloads are declared, but never measured or measured before the last commits: run `{PM} perf <id>` (no AI; a few
     minutes). A measure taken during a heavy job is worth nothing: look at `{PM} machine` first.
   - No workload: suggest two or three, from the README, the Makefile or the CI (run often, under a minute, no effect on
     the data). Declare them only if {user} agrees: `{PM} perf <id> --add NAME -- command`. No answer: go on without.
2. Run `{PM} audit $ARGUMENTS --json`. It spends nothing if nothing changed since the last audit (add `--force` only if
   {user} asks). If it fails, say why in one line and stop.
3. Answer in {language}, 25 lines at most:
   - the score (eight axes, out of 40) and its trend, then the summary in one sentence;
   - the architecture as the audit understood it (`architecture`), 3 lines at most;
   - **the 10x lever** (`boost`), and why it multiplies rather than adds;
   - the 3 weakest axes, each with its strongest finding and the quoted file;
   - the plan, ranked: number, id, title, who (ai = an agent can do it alone), size, expected gain;
   - if there are measures, the 3 slowest points: function, share of the time, duration of the command, flamegraph link.
     Never suggest an optimisation step without a measured duration before and a duration to reach.
4. Ask which steps to keep. Apply only what {user} approves: `{PM} explore <id> --accept ID`, or `--reject ID`.
   For an accepted `ai` step, offer to launch it: `{PM} agent <id> "<the step's mission>"`, never without agreement.
   After an optimisation, run `{PM} perf <id> <workload>` again: under 10 % of gain, or if a result changes, undo it.
5. If {user} wants to present the project, offer `{PM} article <id>` (technical report, .tex + .pdf) or
   `{PM} article <id> --kind paper` (draft of a scientific article): it reuses this audit's facts.
6. If `facts` say the project calls Claude (`calls a language model: Claude API` or `Claude CLI`), offer to run
   `/claude-api prompt-audit`, then `/claude-api harness-audit`, from the project's folder: they find the prompts and
   the code around the model that were written for older models, and propose a diff.
Change no file of the project yourself: the audit proposes, {user} decides.
