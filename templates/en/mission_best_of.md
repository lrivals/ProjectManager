Best of [N = 3] attempts to improve [what].
Score: [command that prints one number, higher is better, deterministic, under 10 minutes].

1. Requires a git repository whose rules allow commits; otherwise stop and say so. If the score takes longer than 10 minutes, stop and say so.
2. Measure the starting score on the current branch.
3. Launch N subagents in parallel, each in its own worktree (Agent tool with isolation "worktree"), each with a different approach that you describe to it. Each one makes its change with its tests, commits it on its branch, runs the score and returns: branch, score, approach in one sentence.
4. Run the score of the best one again yourself. Merge it only if it beats the starting score and its tests pass; otherwise keep nothing.
5. Final message: the table of scores (start and each attempt), what was merged, and the branches left.
