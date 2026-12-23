# Format of the project files

Each project is a folder `projects/<id>/` with two files. Keys, sections, markers and event types are written in the
configured language (`"language"` in `config.json`) and read in English or French alike.

## PROJECT.md (the card, under ~60 lines)

```
---
id: <kebab-case-slug>
name: <readable name>
status: active | paused | done | idea
progress: <0-100, ignored when `tracking` is set>
tracking: <optional, see below>
priority: <1 (highest) … 5, or empty: computed>
due: <YYYY-MM-DD, optional>
telegram: <optional; no = never shown nor launchable in Telegram>
autonomy: <optional; full | collaborative | manual>
drive: <optional; no = its Friday deck stays on this computer, and Telegram never sends its articles>
collaborators: <Name (role); Name (role)>, or solo
paths: <path relative to docs_root; another path>
since: <YYYY-MM-DD, first trace>
last_activity: <YYYY-MM-DD>
---

## Goal
2-4 sentences: what the project does and why.

## Current state
3-6 factual bullets.

## Next steps
- [ ] concrete action @ai @size(M)
- [ ] choice to make @me @due(2027-01-15)
- [ ] measurement on the board @wait(dev board)

## Blockers / open questions
- ... (or "none identified")
```

Step markers, at the end of the line: `@ai` (an agent can finish and check it alone), `@me` (only you), `@wait(cause)`
(blocked by hardware or a third party), `@size(S|M|L)`, `@due(YYYY-MM-DD)` and `@check(command)`: `pm report --done`
runs the command (in the project folder, at most `step_check_minutes`) and ticks the step only if it exits with 0. No
parentheses in the command; you, an agent or an accepted proposal may write it; a few dangerous commands (sudo,
recursive deletion, `git push`, ssh…) are refused. Ticking by hand in the interface does not run it.

## tracking: counting progress in the project's files

`tracking: <file>[#<section>] [+ <file>…] | <reader> [| option=value…]`, paths from the project folder.

| Reader | Counts | Options |
|---|---|---|
| `table` | one row per work item, done if the column starts with ✅, done, finished, closed, merged… | `column` (name or number), `ids` (pattern of the items), `total`, `extra` (items done elsewhere) |
| `numbers` | totals | `done` and `total` (columns), or `ratio` (a "3/6" column) |
| `checkboxes` | `- [x]` and `### [x]` | none |
| `keys` | CSV or YAML | `column` (CSV), `ids` (pattern of the YAML keys) |
| `crops` | an annotation queue (`queue.json` and `labels/`) | none |

"Not done" is not done; "closed for X, Y remaining" is partial and does not count. Example:
`tracking: docs/tasks/README.md#Progress | numbers | done=Done | total=Tasks`

## timeline.md (append-only, one line per event, chronological)

```
# Timeline — <name>
- YYYY-MM-DD | MILESTONE | short text (< 120 characters)
- YYYY-MM-DD | DECISION  | short text
- YYYY-MM-DD | ADDED     | short text
- YYYY-MM-DD | REPORT    | short text
```

MILESTONE (delivery, defence, release, key meeting), DECISION (choice of architecture, method, direction), ADDED
(feature, experiment, notable document), REPORT (session report).
