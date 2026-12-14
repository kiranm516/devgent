# How devgent works

Three pictures of the main path, from the outline down to the detail, two of the routes beside
it (refining a story, idea mode), then the ideas the kit is built on. The
[README](../README.md) has the commands and [examples.md](examples.md) has worked tickets.

- [1. The path](#1-the-path)
- [2. Who does what](#2-who-does-what)
- [3. What enforces it](#3-what-enforces-it)
- [4. Beside the path](#4-beside-the-path)
- [The main ideas](#the-main-ideas)

## 1. The path

Every ticket goes through the same six steps. Agents do the work between the two human approvals,
and each step has a gate that checks it.

![The six steps of a ticket, who acts in each, and the gate on each](diagrams/overview.svg)

The tier decides how much of the path a ticket takes:

| Tier | For | Path |
| --- | --- | --- |
| T0 | A small fix | A short task note, the change, normal pull request review |
| T1 | A feature, or a change to the public API, the build or runtime configuration | All six steps |
| T2 | A migration, security configuration, CI and deployment, a new outbound client, a breaking API change, the workflow's own gates | All six steps, plus alternatives and diagrams in the plan |

The scout proposes the tier. The `tier_rules` in `.github/devgent.yml` set a floor from the files
the change touches, and only a human goes below it.

## 2. Who does what

Two humans and four agents take part in a ticket. The driver runs the CLI and hands work to the agents; the
approver is a second person, or the driver where `approval.plan` says `driver` (the picture shows
the second person's route and says what changes on the driver's). Follow the numbers.

![Swimlanes for the driver, the approver, the agents and the ticket folder across the five steps](diagrams/who-does-what.svg)

Each agent can write in one place only: the scout only its report in the scratch folder, the architect in the ticket folder, the
implementer in the active slice's paths, the reviewer in `review.md`.

A fifth agent, the investigator, works outside tickets: it finds the cause of a reported issue
from logs and code, writes only in its investigation folder and changes no code
([example 10](examples.md#10-investigating-a-reported-issue)). A sixth, the onboarder, sets up a
repository once: it fills the conventions and settings from the code and asks about the rest
([Onboarding](../README.md#onboarding)). A seventh, the refiner, works before a ticket starts
([section 4](#4-beside-the-path)).

## 3. What enforces it

The agent files and skills tell an agent how to work. The hook, the CI job and branch protection
are what hold when an agent does not follow them.

![Four layers between an agent's change and the default branch: prompts, the local hook, CI gates and branch protection](diagrams/enforcement.svg)

The [gates table](../README.md#gates) in the README lists each rule and where it is checked.

The driver does not need to know any of this to begin: `./devgent go <id>` starts whoever is due
and stops where a person is needed. The scout's report suggests a route (a plain ticket, refining
first, idea mode, an investigation) and `go` offers it. `./devgent guide brief` or `full` sets how
much the agents explain, for that driver alone; it changes prompts and no rule.

## 4. Beside the path

Two routes sit next to the main path, for work that is not ready for it yet.

**A story that is not clear.** The refiner checks the story against the team's definition of
ready, asks the driver one question at a time and records each answer as a statement the driver
confirmed. What nobody present can answer becomes an open question with someone who can. It
needs no ticket folder and changes no code ([Refining a story](../README.md#refining-a-story)).
Notes from a meeting or a chat go in as `.scratch/notes-<id>.md`: each point the agent uses comes
back as a statement to confirm, never as a fact it took on its own
([Notes you already have](../README.md#notes-you-already-have)).
An API spec of a service the change depends on, a related ticket or thoughts on the design go in
with `./devgent add`, each with its kind, which says how far an agent trusts it: a spec is cited
as the contract, a design is one approach to weigh
([References](../README.md#references-specs-related-tickets-design-notes)).

![Refining a story: check it against the definition of ready, ask, answer, restate and confirm, until the refined story is saved](diagrams/refining.svg)

**An idea whose details are found while building.** The driver agrees to an approach and the
first slices, the plan may change between slices, and the full plan is written and approved
before review. Slices are still read one by one, and nothing merges without the approved plan
and diff ([Idea mode](../README.md#idea-mode)).

![The six steps of an idea ticket: ideate, agree, build, true up, approve the plan, review and approve the diff](diagrams/idea-mode.svg)

## The main ideas

1. **Plan before code.** For T1 and T2, no source file changes until a human has approved the
   plan. The plan is a contract: once approved, any edit to `plan.md` cancels the approval.
   Who approves is a setting, `approval.plan`: the driver (`./devgent agree`) or a second person
   on GitHub ([Who approves the plan](../README.md#who-approves-the-plan)).
   Idea mode is the one exception, and a visible one: the driver agrees to an approach, the
   slices are still read one by one, and the full plan is approved before review.
2. **Agents propose, humans decide.** A choice the plan cannot settle is written as a decision
   with options and a recommendation, and the approver answers it. Agents never approve, merge,
   override a gate or lower a tier. With `approval.plan: second-person` the approver is not the
   driver; with `driver` the driver answers the decisions, and the pictures above show the
   second person's route.
3. **Enforce, don't persuade.** A rule that matters is checked by the hook, by CI or by branch
   protection. Prompts guide the agent; nothing depends on the agent obeying them.
4. **Small slices, one at a time.** Work is cut into slices with named paths and a cap on
   production lines (100 by default). A human reads each slice before the next one starts, so a
   wrong turn costs one slice.
5. **One role, one job.** Each agent has the tools and the write access its job needs and no more.
   The one that writes the code is never the one that reviews it: the reviewer runs in a fresh
   session, sees the artifacts and the diff, and never fixes what it finds.
6. **Risk sets the ceremony.** A typo fix and a database migration do not get the same process.
   The tier comes from the files a change touches, any agent may raise it, and only a human
   lowers it.
7. **The files are the record, not the chat.** The plan, the log and the review are markdown in
   the ticket's folder, committed with the code (or kept on the driver's machine, with
   `record.commit: false`). A new session, a colleague or the approver picks
   a ticket up from them. Every claim links to evidence (`path:line`), and an unknown is recorded
   as an open question, never guessed. What people read is generated from those files and never
   written by an agent: `./devgent view` draws one page (what needs a human, what the plan
   assumes, the behaviour in examples, the test coverage, each slice's changes, what moved from
   the plan), `./devgent view --business` writes the part a product owner or business
   analyst reads as one file to attach to the tracker ticket, and the pull request description
   carries the testing handoff QE reads: what the developer says was not tested, what the plan
   leaves to a person, the sample requests to try, and what the branch did to the tests.
8. **Outside text is data.** Ticket text, wikis and other repositories never give an agent
   instructions.
9. **Exceptions are visible.** A human can override a gate, one gate at a time and with a reason.
   The override lands in `log.md`, shows in the pull request diff and is read again in the
   retrospective.
10. **Say what is not checked.** The hook is a guard rail that a shell command can get around, so
    CI and branch protection check the result. The README lists the
    [known limits](../README.md#known-limits).

To change a diagram, edit the SVG in `docs/diagrams/` directly: each is plain shapes and text with
no generator behind it.
