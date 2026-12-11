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
  saving is small (about 700 tokens a session), so this is about consistency. December 2026:
  GitHub's custom-agent reference says a Copilot CLI subagent gets `AGENTS.md` and
  `copilot-instructions.md` only when its agent file sets `include-custom-instructions: true`,
  which the kit's agent files do not. So the copies in the role files are doing the work today.
  Decide: set that key (each subagent then pays for both files on every request; measure with
  `./devgent context`) and trim the copies, or keep the role files self-sufficient and say so.
  Confirm on a real CLI first, with a marker string in `AGENTS.md` and no file read in the audit log.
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
- **Stack packs (December 2026, with P-25 below).** `stack: spring-boot | node | python | none`
  choosing the skills and the default `tier_rules` and `slice` patterns, so a team on another
  stack adopts the kit without rewriting them. Presets and per-agent additions were built
  without it. Waits on the same question as P-25: is a second stack coming?
- **Let a repo opt out of the Spring content (P-25).** `skills.disabled`, generic skill
  references in the prompts, `plan.required_sections`. Waits on: is a second stack, or non-REST
  Java, planned? If not, the README should say Spring REST only.
- **Host adapter seam (P-28).** Split `hook.py` into normalize, policy and emit so a second
  agent host can be added. Waits on a commitment to a second host. December 2026: VS Code and
  JetBrains turned out to read the same hook file as Copilot CLI, so the hook only gained their
  tool names, taken from VS Code's source and user reports. Still open: confirm on a real IDE;
  whether an unknown tool should be refused instead of let through (it would also refuse every
  MCP tool); and VS Code's Local sessions answer a hook that cannot parse its input only in the
  nested form, which the kit sends only when it could read the event name.

## No need seen yet

- **Let slices declare their order (P-14).** An optional `After: S-01` line that `slice start`
  enforces. `status` already suggests the lowest-numbered open slice and no ticket has gone wrong
  from ordering. Bring back when one does.
- **Gate registry (P-27).** One table driving the gate list, the CI order and the README table;
  adding a gate touches four to six files today. A refactor of the most sensitive code: do it
  when a new gate is planned.

## Parts left out of implemented proposals

- `./devgent check` on the working tree, not only on commits (P-03). It prints a note today.
- A check that each test named in the test matrix exists (P-12). `./devgent view` shows it per
  test since December 2026; no gate reads it.
- A check that every changed file is in the change map (P-13). `./devgent view` lists the ones
  that are not under Drift since December 2026; no gate reads it.
- `parent` and `related` ticket fields for stacked tickets (P-19). A related ticket can be
  handed to the agents as a reference since December 2026; the plan has no field for it.
- A `Manual` test level for requirements no automated test can cover (P-22).
- Writing human answers and dispositions without a checkout (P-23). `./devgent dispose` and
  `./devgent approve` exist since December 2026 but need a checkout of the ticket's branch.
- `./devgent go` unattended: it starts each agent interactively since December 2026
  (`launch.command`). Running the implementer and reviewer with no one watching waits on one
  session on a real CLI: `--agent` with `-p`, whether hooks inherit `DEVGENT_ROLE`, the
  `--allow-tool` syntax, and how a question to the driver behaves without a terminal.
- `sessionStart` and `subagentStart` hooks that hand each session the ticket's state. GitHub
  documents both as able to add context; the payloads need confirming on a real CLI.
- A first release tag, and a format version in the plan (P-24).
- Stripping the format comment from a scaffolded `log.md` (P-10). Agents still append their own
  lines and need the format somewhere first.

- Streaming the log exports and an index for `logs show|grep|trace` (investigations). Each file
  is read whole (capped at 300 MB) and every command re-parses all of them. Bring back when a real
  export is too slow or too large.

- Writing into another worktree of the same repository. The hook treats it as outside the
  repository, by design: one session, one ticket. Bring back if drivers keep hitting it.
- Enforcing the AI trailer. It is an instruction to the agents today; `slice review` could refuse
  a slice commit without it. Waits on whether hand-written fix commits inside a slice are wanted.

- Answering an open question without touching the plan, and a slice that waits on one. Proposed
  in December 2026 for stories that depend on another team: `./devgent answer Q-01` would log
  the answer so the approval stands, `- Waits on: Q-01` on a slice, and `next` would skip it.
  Set aside because teams ship the finished part behind a feature flag and take the rest in a
  follow-up ticket, which needs no code. Bring back if blocking questions keep cancelling
  approvals when their answers arrive.
- The scout and the refiner reading tracker comments and linked issues. Late details from other
  teams arrive there; today a person relays them. The maintainer: not for now. Since December
  2026 the driver can name a related ticket (`./devgent add ORD-100 --as ticket`) and the scout
  or the refiner fetches that one; following links and reading comments stays out.
- References kept for the team, not only on the driver's machine. `./devgent add` puts them in
  the scratch folder, so a colleague who joins a ticket adds them again. Proposed alongside it:
  a `context:` list in `devgent.yml` mapping path patterns to specs that live in the
  repository, so nobody adds the same spec per ticket. Bring back when the same spec has been
  added to several tickets.
- Showing the refiner's verdict in `./devgent start` and `go`, before "Start from it?". The
  verdict is in the refinement file only.
- Idea mode in CI: that code came after the agreement, and the `plan_first` rules. Both are
  checked by the hook alone. Bring back once the mode has been used on real tickets.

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
