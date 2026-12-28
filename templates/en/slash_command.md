---
description: "ProjectManager — what is waiting for you, what an agent can do, what is blocked"
---
Run `{PM} now`. Then, in {language} and in 15 lines at most:
1. the 3 most useful actions right now, each with who does it ({user} or an agent);
2. a proposed organisation for today (time blocks);
3. the projects that are drifting (inactive but not paused): `{PM} status`.
Optional argument: $ARGUMENTS (e.g. a project to detail: then read `{PM} show <id>` and `{PM} explore <id> --show`).
If {user} approves something, apply it: `{PM} set <id> priority N`, `{PM} set <id> due YYYY-MM-DD`,
`{PM} explore <id> --accept ID` or `{PM} explore <id> --decide ID "choice"`. Launch no agent without their agreement.
Audit and 10x plan of a project: `/pm-boost <id>`. A LaTeX article on a project (report, or `--kind paper` for a
scientific draft): `{PM} article <id>`, then give the PDF's path.
