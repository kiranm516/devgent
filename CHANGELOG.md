# Changelog

What each version of the kit changes for a service repository. A release is a git tag;
`./devgent update --ref <tag>` installs one and stays on it. "Settings" says whether
`.github/devgent.yml` needs a change: a key the file leaves out takes the kit's default, so an
update never requires one unless this file says so.

## Unreleased

Settings: none required. `review.max_fix_rounds` is now enforced (it was guidance), and a plan
already in flight must name every requirement on a slice's `Covers` line to pass `structure`.

### Onboarding

- New: `./devgent onboard` and the `onboarder` agent with the `repo-onboarding` skill. The agent
  reads the code (build files, config, logging, error handler, tests, CI, git history) and fills
  `.github/copilot-instructions.md` and `.github/devgent.yml`. It shows every value with its
  evidence and asks about anything inferred, contradicted or decided by the team, and writes only
  what the driver confirmed.
- A team-written conventions file is backed up to `.devgent-backup/` (kept out of git) and merged:
  the team's lines stay as written, missing kit sections are added. A large file gets a split
  proposal (path-specific `.github/instructions/`, the team's own skills, docs, linters), decided
  block by block.
- The conventions template moved to `docs/agent-work/_templates/copilot-instructions.md`, so every
  install keeps a current copy to compare against. A new install still gets it as
  `.github/copilot-instructions.md`.
- `./devgent doctor` warns when the conventions lack `## Commands` or `## Commits` (a team file
  with no TODOs used to pass), notes a file over 4,000 characters, and no longer counts the
  "TODO" in the template's guidance comment.
- Onboarding is a window a person opens with `./devgent onboard` (24 hours, or until
  `./devgent onboard --done`). While it is open, agents may write the setup files (conventions,
  settings, CODEOWNERS, `.github/instructions/`, the repository's own skills, `docs/`) without a
  ticket; the onboarder may write nothing else. Agents cannot open it.
- Docs: README Onboarding section with its commands, and use case 11 in `docs/examples.md`
  (a team's own 9,000-character file: proposal, answers, split, apply).
- The hook blocks the committed `production_hosts` too, so an uncommitted edit to the settings can
  add hosts but not remove them.

### Investigations

- New: investigate a reported issue from logs without a code change. `./devgent investigate <id>`
  makes a local folder (kept out of git) for the logs, the queries and the report. The
  `investigator` agent and the `log-investigation` skill narrow down which logs to pull, write the
  Dynatrace queries, read the digest, map stack traces to code and draft a bug or a note. No bug
  number yet? `--title "<what was reported>"` names it `inv-<date>-<title words>`;
  `./devgent investigate --list` shows them all with status and bug number.
- `./devgent logs digest|show|grep|trace` read Dynatrace JSON or CSV downloads, JSON lines and
  plain-text logs (also in `.gz` or `.zip`) and print a redacted summary with a reference to every
  record. Exports that look cut off (exactly 1,000 rows) are flagged; a `raw/baseline/` export
  marks which errors are new.
- `./devgent doctor` has an "Investigations (optional)" section that notes unset settings
  (correlation id, application packages, log time zone) without warning.
- The investigator's tool list names `dynatrace/*`: configure the Dynatrace MCP server under the
  name `dynatrace` and set `investigation.source: dynatrace-mcp` to let it run queries itself.
- The hook blocks agents from reading an investigation's `raw/` folder, and lets the investigator
  write only in its investigation folder.
- Settings: an optional `investigation` section (folder, log source, time zone for logs whose
  timestamps carry none, correlation id, application packages, extra redaction patterns). `copilot-instructions.md` has a new `## Observability`
  section; that file is yours, so copy it in if you want it.

### Flow

- An accepted slice can be reopened for a fix round: `./devgent slice start S-01 --reopen "F-01"`.
  Human only. Before this, review findings found after acceptance could not be fixed without an
  override.
- `./devgent slice review` refuses while the slice has uncommitted work, a commit without the
  `Slice:` trailer, a file outside its paths, or more production lines than the cap. These used to
  surface only in CI, after the push.
- `./devgent slice review S-01 -m "<report>"` writes the implementer's report to `log.md`. Agents
  no longer edit `log.md` for it. `status` and `view` show the report.
- The driver starts every slice; the implementer checks that it is started.
- `./devgent status` prints the slice cap and the active slice's goal, covers, paths and exit check.
- `./devgent check` says when the ticket folder has uncommitted changes it did not read.
- `./devgent tier --paths <files>` gives the tier floor for a list of files, for triage.
- `./devgent view --md` prints a summary for the pull request description.

### Gates

- `review` reads the latest round: it fails while a blocker or major finding is not `fixed`, a
  `decide` finding has no decision, or there are more fix rounds than `review.max_fix_rounds`.
- `structure` requires every requirement to be covered by a slice, directly or through a scenario.
- `./devgent override slice-size:S-03 <reason>` (or `slice-paths:S-03`) waives one slice and leaves
  the gate checking the others.
- `base_commit` is no longer required in the plan's front matter.
- Role rules match an agent by its whole name. An agent you add called `security-reviewer` no
  longer inherits the reviewer's write rule; it has no role rule until the kit can take one from
  settings.

### Settings, install and update

- Missing settings take defaults (all but `tier_rules`). `doctor` lists defaulted keys, keys the
  kit does not read, a `version` it does not know, and an `artifact_root` other than
  `docs/agent-work`, which is not supported.
- `./devgent update --ref <tag or branch>` pins the kit; `doctor` reports the pin.
- `doctor`'s approval check now passes when any setting makes new commits need a fresh approval:
  dismiss stale approvals, require approval of the last push, or the ruleset's extra approval for
  unattributed changes. A required-workflows rule that lists `agent-gates.yml` counts as
  requiring `gates`; one that lists only other workflows does not, and the fix hint says so.
- `doctor`'s branch protection gaps are failures only for a repository admin. For anyone else
  they are warnings, since only an admin can change them; each says what the gap allows (for
  example, a pull request can merge with failing gates). Without admin access doctor also notes
  that classic branch protection is hidden and only rulesets were read.

### Prompts and templates

- `AGENTS.md` no longer tells roles without a shell to run commands, and lets the scout triage
  before a ticket folder exists.
- Build output: agents report the exact command and its final result lines, plus failing tests'
  output, not the whole log. The command examples in `copilot-instructions.md` run quietly; that
  file is yours, so copy the change if you want it.
- Plan template: a `## Triage` section for the scout's report; scenario classes only where they
  apply; "None." is a valid decision list; slices no longer repeat the test matrix in a `Tests:`
  line.
- The review brief lists checks only when they failed or were not run.
- The architect and reviewer delete a template's guidance comments as they fill each section, so
  later sessions do not read them again.
- From round two, the reviewer reviews the diff since the previous `Reviewed head` and the callers
  of what it changes, not the whole ticket again.
- The architect is told that slices are append-only once approved: CI checks old commits against
  the current plan.

### Docs

- `docs/how-it-works.md`: three diagrams (the path, who does what, what enforces it) and the
  ideas the kit is built on. The README shows the first diagram. Not installed into service
  repositories.
