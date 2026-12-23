## ProjectManager tracking (project `{id}`)

Below, `pm` stands for `{pm}`: write the full command.

| When | Who | What |
|---|---|---|
| Session start | automatic (hook) | Session marked open, project card injected. If the card contradicts what you see in the folder, correct it with `pm report`. |
| Major step forward | **you, without waiting to be asked** | `pm report` (see below). |
| Session end | automatic (hook): when the session closes, or when the user writes “end of session” | Commits, changed files and report, then the card is updated. On “end of session”: make your last `pm report` (finished steps with --done) if something is not reported yet, then answer briefly. |

**Major step forward**: a work item, task or sprint finished; a decision that commits what follows; a measured result;
a delivery; a blocker found or lifted. Not an ordinary commit, nor an intermediate step.

```bash
{pm} report {id} "2 to 4 sentences: what is done, checked, and what is left" \
  --milestone "short text" --done "excerpt of an open step" --step "new step @{ai}"
```

Repeatable options: `--milestone`, `--decision`, `--added` (timeline), `--state` and `--stale` (add or remove a line of
“{state}”), `--done`, `--step`, `--blocker`, `--unblock`. What becomes false is removed with `--stale` or `--unblock`.
End each new step with `@{ai}` (an agent can do it and check it alone on this computer), `@{me}` (decision, review,
sending: {user} only) or `@{wait}(cause)` (hardware, a third party's answer).
A step ending with `@check(command)` is ticked only if the command passes: run it yourself first; `--done` runs it
again and leaves the step open if it fails. A new step may carry its check: short, under 10 minutes, no parentheses.
See the card: `pm show {id}`. Only state what is done and checked; `--progress N` only if justified.
Write between double quotes, without `$` or backticks.

**Heavy computations** (training, benchmark, sweep: more than ~10 minutes or more than 4 threads): never run them
directly, queue them so that projects do not fight over the machine. Do not wait for the end: note the job's identifier
in your report, and read the result in a later session (`pm job log <job>`).

```bash
{pm} job add -p {id} --cpus 8 --ram 12 --hours 3 -- python train.py --epochs 50
```

Options: `--cpus` (threads), `--ram` (GB), `--gpu`, `--hours` (estimated duration, for the forecast), `--folder`. A job
runs in this project's folder, with these limits enforced; `pm jobs` shows the queue and when each job should start.

**Conflicts**
- Never edit ProjectManager's `projects/`, `reports/` or `state/` by hand: go through `pm`, which takes a lock and
  re-reads the card before writing. Several sessions can therefore report at the same time.
- Only the main session reports, never a subagent.
- If another session is open on the project (shown at start): re-read a file just before changing it.
- Git conflict: report it, never overwrite one side without agreement. No commit or push for tracking purposes.
- The project's own rules come first. This report adds to its own tracking (log, ADR, roadmap), it does not replace it.
- **Confidentiality**: `pm` writes into a local folder, outside this project. It is the only outside write allowed by
  these instructions. Stay general there: no names of people, no data, no secrets. Copy nothing from another project,
  and never mention ProjectManager in a file tracked by git or in a commit message.
