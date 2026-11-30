# Changelog

What each version of the kit changes for a service repository. A release is a git tag;
`./devgent update --ref <tag>` installs one and stays on it. "Settings" says whether
`.github/devgent.yml` needs a change: a key the file leaves out takes the kit's default, so an
update never requires one unless this file says so.

## Unreleased

Settings: none required. `review.max_fix_rounds` is now enforced (it was guidance), and a plan
already in flight must name every requirement on a slice's `Covers` line to pass `structure`.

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
