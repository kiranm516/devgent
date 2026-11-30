# Backlog

Proposals from the November 2026 audit of the kit that were reviewed and set aside. Each entry
says what it is, why it waits, and what would bring it back. The implemented ones are in
`CHANGELOG.md`. This file is not installed into service repositories.

## Waiting on a question

- **Give each rule one home (P-16).** The architect and reviewer files restate the templates,
  and four rules (untrusted content, credentials, no unrelated refactoring, the build is the
  authority) each appear in three or four files. Waits on: do Copilot subagents receive
  `AGENTS.md`, `copilot-instructions.md` and the skill descriptions? If they do not, the copies in
  the role files are doing the work. Test: ask a subagent to quote a line from `AGENTS.md`. The
  saving is small (about 700 tokens a session), so this is about consistency.
- **Tie the plan challenge to a plan version (P-18, the gate half).** Dispositioned objections
  satisfy `structure` for any later plan version, and the `plan_version` bump is prompt-only.
  Proposed: the reviewer records the plan version it challenged and the gate fails when the plan
  is newer. Waits on: `review.max_plan_objections` counts every row in the table, so a second
  challenge needs objections counted per version first; and on whether a revised plan must be
  challenged again at all. The append-only rule for slices is already in the architect's file.
- **Let a repo add blocked commands and role rules (P-20, the settings half).** The
  dangerous-command list and the role rules are constants in a kit-owned file, and an agent a
  repository adds has no role rule. Proposed: `blocked_commands` and `roles` in `devgent.yml`,
  able to add restrictions only. Waits on: may service repos tighten enforcement locally, or
  does all policy go through the kit? Role names already match exactly.
- **Custom check command (P-21).** `checks: [{name, run}]` as extra rows in `./devgent check`.
  Waits on the same question as P-20. It runs scripts a pull request can change, so the
  definition has to come from the base branch.
- **Let a repo opt out of the Spring content (P-25).** `skills.disabled`, generic skill
  references in the prompts, `plan.required_sections`. Waits on: is a second stack, or non-REST
  Java, planned? If not, the README should say Spring REST only.
- **Host adapter seam (P-28).** Split `hook.py` into normalize, policy and emit so a second
  agent host can be added. Waits on a commitment to a second host.

## No need seen yet

- **Let slices declare their order (P-14).** An optional `After: S-01` line that `slice start`
  enforces. `status` already suggests the lowest-numbered open slice and no ticket has gone wrong
  from ordering. Bring back when one does.
- **Gate registry (P-27).** One table driving the gate list, the CI order and the README table;
  adding a gate touches four to six files today. A refactor of the most sensitive code: do it
  when a new gate is planned.

## Parts left out of implemented proposals

- `./devgent check` on the working tree, not only on commits (P-03). It prints a note today.
- A check that each test named in the test matrix exists (P-12).
- A check that every changed file is in the change map (P-13).
- `parent` and `related` ticket fields for stacked tickets (P-19).
- A `Manual` test level for requirements no automated test can cover (P-22).
- `./devgent dispose` to write human dispositions without a checkout (P-23).
- A first release tag, and a format version in the plan (P-24).
- Stripping the format comment from a scaffolded `log.md` (P-10). Agents still append their own
  lines and need the format somewhere first.

- Streaming the log exports and an index for `logs show|grep|trace` (investigations). Each file
  is read whole (capped at 300 MB) and every command re-parses all of them. Bring back when a real
  export is too slow or too large.

## Dropped

- **Reviewer pass per slice for T2 (P-26).** Reopening a slice for a fix round removed most of
  the need. Revisit after a real T2 ticket.

## Open questions with no proposal attached

- Does GitHub's "dismiss stale approvals" setting cancel the plan approval when a slice commit is
  pushed? `ticket.py` treats a dismissed review as cancelling. Needs one test on a real
  repository: open a draft PR, approve it, push a commit and read the review state.
- Should a trivial change on a T1-floored path have a lighter route than
  `./devgent override tier-floor`?
- Should the retrospective move from `log.md` to the pull request or the tracker?
