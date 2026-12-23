Team review of [the whole project / the branch … / PR #…].

1. Launch 4 read-only subagents in parallel, one angle each: (a) usability and clarity (interface, messages, docs), (b) simplicity of the code (duplication, dead code, needless complexity), (c) edge cases and errors (empty, huge or wrong inputs, failures swallowed silently), (d) security (secrets, injections, permissions, data sent out). Each one reads the target, changes nothing, and returns at most 10 findings: file and line, the problem in one sentence, how sure it is.
2. Check each finding yourself in the code and drop the false ones.
3. Fix the real ones, most serious first, each with its test, unless the mode is analysis. Commit only if the project's rules allow it.
4. Final message: found, fixed, left (with why), and the false findings dropped.
