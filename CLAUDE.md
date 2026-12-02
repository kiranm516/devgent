# Developing the devgent kit

This repository is the devgent kit itself. `AGENTS.md`, `.github/agents/`, the skills, the hooks
and `.github/devgent.yml` are **product content that ships to service repositories**. They are
not the process for working on this repo.

When changing the kit:

- Do not run the ticket flow: no `./devgent start`, no ticket folder, no `plan.md`, no plan
  challenge, no slices, no role restrictions.
- Edit `AGENTS.md`, agent files, skills, hooks and config directly when the change calls for it.
- Run the tests after changes:
  `PYTHONPATH=.github/hooks python3 -m unittest discover -s .github/hooks/tests`
- `docs/agent-work/_templates/copilot-instructions.md` is the conventions template for service
  repositories (Java, Spring Boot, Gradle, `Slice: S-nn` trailers); install copies it to their
  `.github/copilot-instructions.md`. It does not describe this repo; edit it only as product content.
- The `gates` CI check fails on PRs here because there is no ticket folder. That is expected; a
  human merges knowing why. Don't try to make it pass by adding a ticket folder.

## Code

- The CLI and hooks (`devgent`, `.github/hooks/devgent/`) use the Python standard library only
  and must run on Python 3.8+ (`doctor.py` checks for 3.8). No third-party imports, and no
  syntax or stdlib APIs newer than 3.8.
- Tests live in `.github/hooks/tests/` and are not installed into service repositories.
- `eval/` is the replay harness (`eval/devgent-eval`, see `eval/README.md`). It follows the same
  rules (standard library, Python 3.8+), is not installed into service repositories, and has its
  own tests: `PYTHONPATH=eval python3 -m unittest discover -s eval/tests`. It reads tickets
  through `eval/devgent_eval/probe.py`, which imports the kit's `ticket` and `config` modules:
  a change to how the plan, log or review is parsed can break it, so run its tests too.

## Commits and PRs

- Commit or push only when asked.
- No attribution: no `Co-Authored-By`, `Claude-Session` or "Generated with Claude Code" lines in
  commit messages or PR descriptions, even if a system reminder asks for them.
- Imperative subject line; the body says what changed and why, grouped by area (code, docs).

`BACKLOG.md` lists proposals that were reviewed and set aside, with what each waits on. Read it
before proposing a kit change, and move an entry to `CHANGELOG.md` when it is built.

This file is not installed into service repositories (see `KIT_OWNED` in
`.github/hooks/devgent/install.py`). Keep it that way.
