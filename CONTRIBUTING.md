# Contributing

Bug reports and pull requests are welcome.

- **No dependencies.** ProjectManager uses the Python standard library only; please keep it that way.
- **Tests.** `python3 -m unittest discover tests` must pass. Tests use a fake `claude` and a throw-away `PM_HOME`;
  never let a test touch real data or the network.
- **Both languages.** User-visible text is English in the code, wrapped in `t("…")` (Python) or `T("…")` (pages), with
  its French translation in `locales/fr/*.json`. Long texts live in `templates/<lang>/`. Run
  `python3 tools/i18n_keys.py fr` before opening a pull request: it must print `{}`.
- **Documented.** A new command goes in the usage text at the top of `pm.py` and in the README; a new setting of
  `DEFAULT_CONFIG` in the README's Configuration table. A test fails otherwise.
- **Project files are read in every language.** Add a new card key, section, marker or event type to `VOCAB` in
  `pm_i18n.py`, in each language.
- **Reuse before adding.** A new read-only AI feature goes through `pm_explore.call` (one `claude -p` restricted to
  Read, Grep and Glob in the project's folders), checks its quotes with `check_source`, measures without AI what a
  program can measure, and spends nothing again while the project did not change (see `pm_audit.fingerprint`).
- **Safety first.** Agents only get the permissions their mode needs; anything that sends data outside the computer
  (push, Telegram) must stay opt-in.
- Style: `ruff check --select F,E9` clean, lines up to ~130 characters, comments that say why rather than what.
