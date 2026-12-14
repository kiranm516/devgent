# devgent

A plan-first workflow for AI coding agents on Java / Spring Boot REST services, driven from GitHub
Copilot CLI. Every ticket follows one path: triage, plan, human-answered decisions, small slices,
independent review, human-approved diff. A Copilot hook, a CI job and branch protection enforce
it; prompts only guide.

This repository is the kit. You install it into each service repository and update it from here.

![The six steps of a ticket, who acts in each, and the gate on each](docs/diagrams/overview.svg)

[How it works](docs/how-it-works.md) has four more diagrams (who does what, what enforces it,
idea mode, and refining a story) and the ideas the kit is built on.

- [Install](#install)
- [Onboarding](#onboarding): fill the conventions and settings from your code, with your existing file kept
- [Update](#update)
- [Doctor](#doctor)
- [What is shared and what is yours](#what-is-shared-and-what-is-yours)
- [Writing your own skill](#writing-your-own-skill)
- [How it works](docs/how-it-works.md): five diagrams and the main ideas
- [Using it](#using-it)
- [Idea mode](#idea-mode): agree to an approach, build, and write the full plan before review
- [Refining a story](#refining-a-story): make a story clear before anyone plans or codes
- [Investigating a reported issue](#investigating-a-reported-issue): logs in, root cause out, no code change
- [Examples](docs/examples.md): worked use cases, from a small fix to a T2 migration
- [Gates](#gates)
- [Replaying past tickets](eval/README.md): run the agents on merged pull requests and compare, before a team adopts the kit
- [Known limits](#known-limits)

## Install

Each developer machine needs Python 3, Copilot CLI, and the `gh` CLI logged in (`gh auth login`).

```bash
git clone https://github.com/kiranm516/devgent.git
cd /path/to/service-repo && git switch -c install-devgent
/path/to/devgent/devgent install .                     # or: install . --preset solo|small-team|reviewed
```

`--preset` sets who approves a plan from the start ([Making it yours](#making-it-yours)); without
it a new install gets `small-team`.

The installer copies the kit, runs the setup check, and prints a numbered list of what is left to
do in this repository. Work through that list; `./devgent doctor` re-checks it at any time.
Typically it is:

1. **Conventions and settings**: run `./devgent onboard`, then in Copilot CLI `Use the onboarder agent to onboard this repository`. See [Onboarding](#onboarding). You can also fill in the TODOs in `.github/copilot-instructions.md` by hand.
2. **Path rules**: adjust `tier_rules` and `slice.production_paths` in `.github/devgent.yml` to the repository's layout. `plan_first: true` on a rule keeps its files out of [idea mode](#idea-mode). Set `worktrees.dir` there if ticket worktrees should live somewhere other than next to the checkout.
3. **Owners**: replace the placeholders in `.github/CODEOWNERS` and uncomment the rules.
4. **Merge**: commit, open a pull request and merge it. The `gates` check fails on this first PR because it carries no ticket folder, so merge it before step 5.
5. **Branch protection** on the default branch (repository admin): require a pull request with one approving review, dismiss stale approvals on new commits (or an equivalent: require approval of the last push, or a ruleset's extra approval for unattributed changes), require the `gates` status check, block force pushes. An org rule that requires other workflows to pass does not stand in for `gates`.
6. **Definition of ready** (optional): copy `docs/agent-work/_templates/definition-of-ready.md` to `docs/definition-of-ready.md` and make it your team's list, or let the onboarder ask you about it. See [Refining a story](#refining-a-story).
7. **Investigations** (optional, for diagnosing reported issues from logs): in `.github/devgent.yml` set `investigation.correlation` (how your request id appears in the logs), `investigation.app_packages` (your base package) and, if your plain-text logs carry no zone, `investigation.timezone`. Fill the `## Observability` section of `.github/copilot-instructions.md`. `doctor` lists what is still unset under "Investigations (optional)". Nothing to do on GitHub. See [Investigating a reported issue](#investigating-a-reported-issue).

The installer never destroys what is already there. An existing `AGENTS.md` or `CODEOWNERS` (in any of GitHub's three locations) is kept, and it tells you what to merge in. If one of the kit's own paths already holds a different file, it stops and lists the files; `--force` lets the kit replace them.

## Onboarding

The conventions file and the settings describe your repository, so most of their values are in
your code already. The `onboarder` agent finds them and asks you about the rest.

```bash
./devgent onboard
```

It prepares, then hands over to the agent:

- If `.github/copilot-instructions.md` was written by your team, it copies it to
  `.devgent-backup/` (kept out of git through `.git/info/exclude`). Install keeps your file as it
  is, so the kit's sections (`## Commands`, `## Commits`, `## Observability`) are missing from it
  until onboarding adds them.
- It lists the sections the file lacks, the TODOs left, and its size by section.
- It opens onboarding for 24 hours: agents may write the setup files (below) without a ticket.
  Only a person can open it; the hook blocks agents from running `./devgent onboard`.

Then in Copilot CLI: `Use the onboarder agent to onboard this repository`. The agent:

1. Reads your conventions file, `.github/instructions/`, README and CONTRIBUTING, then the code:
   build files, `application*.yml`, `logback*.xml`, the error handler, tests, CI and git history.
2. Writes one proposal to `.devgent-backup/proposal.md` and shows it to you: the values it found,
   each with its evidence (`path:line`), and numbered questions for everything else, each with its
   best guess. **When in doubt it asks**: anything inferred, contradicted or a team decision
   (limits, owners, production hosts, Dynatrace environments) is a question, never a guess
   written down.
3. If the file is large or mixes rules with procedures and background, the proposal includes a
   split, block by block: path-specific rules to `.github/instructions/<topic>.instructions.md`
   (with `applyTo`), procedures to your own skills, background to `docs/`. Rules a linter could
   check stay and are listed as a follow-up ticket. You decide each block; text is moved unchanged.
4. Stops. Write your answers under the questions in the proposal file, or pass them along:
   `Use the onboarder agent to apply the onboarding answers: 1. ... 2. ...`. On that second run it
   writes only what you confirmed, keeps your wording, adds missing sections, and leaves a `TODO`
   with a note for anything still open. Then it runs `./devgent doctor`.

It writes only the setup files (the hook enforces it): the conventions file,
`.github/devgent.yml`, CODEOWNERS, `.github/instructions/`, your own skills and `docs/`. Review
the diff, run `./devgent onboard --done` to close onboarding, commit, and delete
`.devgent-backup/` once that is merged; git history keeps the original.
`./devgent onboard --report` prints the comparison without opening anything.
[Use case 11](docs/examples.md#11-onboarding-a-repository-that-has-its-own-conventions) walks
through it with a team's own file.

| Command | What it does |
| --- | --- |
| `./devgent onboard` | Backs up a team-written conventions file to `.devgent-backup/`, prints what it lacks against the kit's template and its size by section, and opens onboarding for 24 hours. Person only |
| `./devgent onboard --report` | The same comparison, without backing up or opening anything. The onboarder runs this |
| `./devgent onboard --done` | Closes onboarding: the setup files need a ticket again. Person only |

The first onboarding goes in the install pull request. Run it again after an update that adds
template sections; it fills only the new ones. Like an update, that later pull request changes
T2 paths (`.github/devgent.yml`, CODEOWNERS) and carries no ticket folder, so once `gates` is
required it fails that check: merge it knowing why, or give it a T2 ticket.

While onboarding is open, the production hosts the hook blocks are those committed plus any you
add: removing one from `.github/devgent.yml` takes effect only once it is committed.

## Update

From the service repository, no kit clone needed:

```bash
git switch -c update-devgent
./devgent update
```

It fetches the latest kit from where it was installed, replaces the shared files, never overwrites
yours, and runs the setup check again. `./devgent doctor` tells you when a newer version exists.
[CHANGELOG.md](CHANGELOG.md) in the kit says what each version changes and whether your
`.github/devgent.yml` needs a new key.

- Your `models` setting and your `.github/agent-additions/` are written into the fresh agent files, so neither is lost and neither counts as a local edit.
- If a shared file was edited in the service repository, `update` stops and lists it. Move the change into the kit, or pass `--force` to discard it.
- `./devgent update --ref v1.2.0` installs that tag (or branch) and stays on it: later updates fetch the same ref until you pass another, and `doctor` reports the pin. `--ref HEAD` goes back to the kit's default branch.
- `./devgent update --source /path/to/devgent` installs from a local clone instead, for trying unreleased kit changes.
- A setting your `.github/devgent.yml` leaves out takes the kit's default, so an update that adds a setting does not break the hook. `doctor` lists the defaulted keys and any key the kit does not read. `tier_rules` is the exception: it is required.
- An update changes the workflow's own gates, which the path rules class as T2. Once the `gates` check is required, the update PR needs a T2 ticket folder like any other change.

## Doctor

```bash
./devgent doctor
```

It checks, and gives a fix for each problem:

| Area | What it checks |
| --- | --- |
| Kit | installed version, shared files missing or edited locally, newer version available |
| Configuration | settings file loads, the `models` setting is in the agent files, conventions have the `## Commands` and `## Commits` sections and no TODOs (and a note if the file is large), CODEOWNERS has real owners |
| Investigations (optional) | correlation id, application packages and log time zone are set; the conventions have an `## Observability` section. Notes only, never a warning |
| Local hook | runs the registered hook with a test force push and expects it to be blocked |
| Developer machine | Python version, Copilot CLI, `gh` installed and logged in |
| GitHub | default branch requires a PR with an approval, makes new commits need a fresh approval (dismiss stale approvals, require approval of the last push, or the ruleset's extra approval for unattributed changes), requires `gates` (as a status check, or through a required-workflows rule that lists `agent-gates.yml`), blocks force pushes; the labels in `pr.labels` exist |
| Current ticket | this checkout's ticket folder is well formed |

It exits non-zero when there is a problem, so it can run in a setup script. Branch protection gaps fail only for a repository admin, who can fix them; for anyone else they are warnings that say what the gap allows and that an admin has to close it. `--offline` skips the checks that need the network.

## What is shared and what is yours

| | Files | On update |
| --- | --- | --- |
| **Shared** (the kit) | `devgent`, `devgent.cmd`, `.github/hooks/devgent.json`, `.github/hooks/devgent/`, the seven agents in `.github/agents/`, the eight skills in `.github/skills/`, `.github/workflows/agent-gates.yml`, `docs/agent-work/_templates/` (it holds the conventions template too), `AGENTS.md` | Replaced. Do not edit them in a service repository; change them here. |
| **Yours** (per repository) | `.github/devgent.yml` (who approves the plan, slice cap, WIP limits, tier path rules, worktree location, scratch folder, AI trailer, pull request labels, models, ticket source), `.github/copilot-instructions.md` (conventions), `.github/CODEOWNERS` | Created on first install, then never touched |
| **Yours** (optional) | `.github/agent-additions/<agent>.md`, what your team adds to a kit agent ([Making it yours](#making-it-yours)) | Never touched; written into the fresh agent files |
| **Yours** (optional) | `docs/definition-of-ready.md`, what your team holds a story to before planning it. Copied from `docs/agent-work/_templates/definition-of-ready.md` by you or the onboarder; without it the refiner uses the kit's list | Never touched |
| **Yours** (per ticket) | `docs/agent-work/<ticket-id>/` | Never touched |
| **Yours** (per investigation, local only) | `.investigations/<id>/` | Never touched, never committed |
| **Yours** (local only) | `.devgent-backup/`, copies `./devgent onboard` made of your conventions file | Never touched, never committed; delete it once onboarding is merged |

Your own agents, skills and workflows next to the kit's are left alone. The kit's eight skill folders and `docs/agent-work/_templates/` belong to it whole: if you add a file inside one, install and update stop and list it instead of deleting it.

## Writing your own skill

The kit ships eight skills as a baseline, not a complete set. Add your team's own in
`.github/skills/<name>/SKILL.md`, next to the kit's. Each kit skill is an example of one kind:

| Kind | Example | Shape |
| --- | --- | --- |
| How to work | `minimal-change` | A decision ladder and the limits it never crosses |
| Design checklist | `spring-rest-api-design` | What a plan section must state |
| Technique | `spring-boot-testing` | A table for choosing, then rules for doing |
| Review pass | `secure-api-review` | What to look for, each tied to a concrete failure |
| Handling input | `story-readiness`, `ticket-references` | What each kind of input is worth, what to do where two disagree, and how to cite it |
| Procedure | `log-investigation`, `repo-onboarding` | Steps in order, templates for what to produce, and a reference file |

A skill is worth writing when all three are true:

1. It says something an agent would not do by default in your repository.
2. Each line can be a concrete failure or a line in the plan. "Write clean code" cannot.
3. You can say which agent uses it and at which step.

Otherwise it goes somewhere else: formatting, naming and layering rules go in your build's
linters, and one-line conventions go in `.github/copilot-instructions.md`.

- The agents name only the kit's skills, so yours is found by its `description`: say what it
  covers and when to use it ("Use when a change touches an outbound HTTP client").
- Keep it to about one page. Write rules, not explanations.
- To change what a kit skill says for your repository, do not edit it: write the rule in
  `.github/copilot-instructions.md`. Where the two disagree, your conventions win. They cannot
  relax a gate.

## Making it yours

Three things adapt the kit to a team without forking it. All three survive `./devgent update`.

**A preset for how you work.** `./devgent preset` shows the three and which one your settings
match; `./devgent preset <name>` writes one into `.github/devgent.yml` and keeps every other
setting and comment. It is a settings change like any other: review it and commit it.

| Preset | `approval.plan` | CI, deployment and the kit's own files (`plan_first`) | For |
| --- | --- | --- | --- |
| `solo` | `driver` | The driver's agreement covers them too | One developer, with no second person to ask |
| `small-team` | `driver` | Need a second person's approval of the plan first | A small team, or a team trying the kit out. What a new install gets |
| `reviewed` | `second-person` | The same approval as every file | A team that wants a second person on every plan |

The plan challenge, the slice-by-slice read, the diff review, the tier rules and the CI gates are
the same in all three ([Who approves the plan](#who-approves-the-plan)). `solo` lets an agent
change a workflow file or the kit's hooks on your agreement alone: those files stay T2, and the
pull request diff is where you read what changed. Settings you mixed by hand match no preset,
which is fine.

**Additions to a kit agent.** The agent files are replaced on every update, so do not edit them.
Write what your team adds in `.github/agent-additions/<agent>.md` (`architect.md`, `reviewer.md`,
...): plain markdown, rules rather than explanations.

```
.github/agent-additions/architect.md
    - Every plan that touches a payment flow names the idempotency key.
    - A new endpoint is listed in docs/api-inventory.md in the same slice.
```

`./devgent additions` writes each file into its agent file as a last section, between markers;
install and update do the same, and `./devgent doctor` warns when the two differ. The section says
that additions never relax a rule above them, a gate or `AGENTS.md`. Use this for what one agent
must always do; a rule for every agent goes in `.github/copilot-instructions.md`, and anything
longer than a page goes in a skill (below). A file over 4,000 characters is not written, since
every request of that agent carries it; `./devgent context` shows the cost. The folder is the
agents' instructions, so treat it like the agent files: add `.github/agent-additions/**` to your
`workflow-gates` tier rule (a new install has it) and to CODEOWNERS.

**Your own skills and conventions.** [Writing your own skill](#writing-your-own-skill) above, and
`.github/copilot-instructions.md` for one-line rules.

For one developer rather than the team, `./devgent guide brief|full` sets how much the agents
explain ([Letting the CLI start the agents](#letting-the-cli-start-the-agents)).

## Using it

Everything goes through `./devgent` (`devgent` on Windows). When in doubt, run `./devgent status`:
it shows where the ticket stands and the next command to run. [docs/examples.md](docs/examples.md)
walks through thirteen use cases with a complete sample plan.

**Which route.** Not every piece of work takes the same one. You do not have to choose from this
table first: `./devgent go <id>` starts the scout, whose report suggests a route, and `go` offers
it to you before the ticket is started ([Letting the CLI start the agents](#letting-the-cli-start-the-agents)).

| You have | Do this |
| --- | --- |
| A story that is vague, half-specified or waiting on another team | Refine it first: `Use the refiner agent on <id>` ([Refining a story](#refining-a-story)). No ticket folder needed |
| A story that is clear | `./devgent go <id>`: triage, plan, approval, slices, review (the table below) |
| A small fix, or tests for existing code | The same command; the scout proposes T0 and a short task note replaces the plan |
| A story that needs another team's API that is not ready | A normal ticket for the part you can finish, behind a feature flag that stays off; the real client and enabling the flag are a follow-up ticket ([use case 7](docs/examples.md#7-waiting-on-another-team)) |
| An idea whose details will be found while building | `./devgent start <id> --idea` ([Idea mode](#idea-mode)) |
| Something to try and throw away | No ticket: work in the scratch folder or on a branch you will not open a pull request from |
| A reported error to diagnose | `./devgent investigate` ([Investigating a reported issue](#investigating-a-reported-issue)) |

**Finding your way.** `./devgent` alone shows where you are (the ticket, its state and
progress, or the tickets checked out in other worktrees) and every command grouped by task.
`./devgent help <command>` shows one command's options and examples, a mistyped command suggests
the ones it resembles, and `eval "$(./devgent completion)"` completes command names in bash.

**Picking a ticket up again.** `./devgent tickets` lists every ticket checked out in a worktree
with its state, progress and folder. Every ticket command takes `-t <ticket-id>`, so
`./devgent next -t ABC-123` or `./devgent status -t ABC-123` works from any folder of the
repository with no `cd`. The agent session still runs inside the ticket's worktree.

**How long it took.** `./devgent stats` times the ticket phase by phase; see
[Ticket stats](#ticket-stats).

Two humans and four agents take part in a ticket. The **driver** runs Copilot CLI and hands work to the agents
by naming one in the prompt ("Use the scout agent to triage ABC-123"). The **approver** answers the
plan's decisions and approves it: the driver, with `./devgent agree`, or a second person on GitHub,
as `approval.plan` in `.github/devgent.yml` says ([Who approves the plan](#who-approves-the-plan)).
The commands below show the second person's route.

Every ticket gets its own **git worktree**: a separate checkout next to the repository, on a branch
named after the ticket. `./devgent start` creates it, and from then on the ticket's commands, agent
session and PR all run inside that folder. The main checkout stays on the default branch, so a
developer runs several tickets side by side without stashing or switching. See
[one worktree per ticket](#one-worktree-per-ticket) below.

A ticket in commands, for a T1 feature. `./devgent next` runs whichever of the driver's
mechanical steps is due (`submit`, starting the next slice, `ready`) and otherwise says whose
turn it is, so the driver's loop is: `next`, hand over to the agent it names, read, accept.

```bash
./devgent start ABC-123                  # driver: worktree, branch and ticket folder; the tier and the
                                         #   files come from the scout's saved report, which goes into the
                                         #   plan (`--paths <files>` or `--tier` without a report)
cd ../service-repo.worktrees/ABC-123     # driver: everything else runs inside the ticket's worktree
./devgent status                         # driver: what the plan still lacks
./devgent submit                         # driver: commits the ticket folder, runs the gates, then asks
                                         #   before it pushes and opens the draft PR with the summary
./devgent view --open                    # approver: decisions, behaviour, coverage and what needs an answer
./devgent view --business                # driver: one file for the product owner and analyst, to attach to the ticket
./devgent approve                        # approver: asks for each answer and disposition, commits, then
                                         #   asks before it pushes and approves the PR
./devgent next                           # driver: starts S-01; then the implementer builds it
./devgent slice review S-01 -m "<report>"   # implementer: slice is committed
./devgent slice accept S-01              # driver: after reading the slice; the last accept sets IN_REVIEW
./devgent slice start S-01 --reopen "F-01"  # driver: only if the review left findings to fix
./devgent handoff                        # driver: four questions for QE: what was not tested, where it
                                         #   could break, how to try it, what you checked by hand
./devgent ready                          # driver: runs the gates, then asks before it pushes and
                                         #   marks the PR ready; the approver reviews the diff
```

**One command for the driver's side.** `./devgent go` does what `next` does and keeps going: it
runs each mechanical step, starts the agent whose turn it is in a session of its own inside the
ticket's worktree, and when that session ends looks again. It stops where a person is needed:
the plan's approval, a yes before anything is sent, and each slice, where it shows the report and
asks `Accept S-01 and go on? [y/N]`. So a T1 ticket is `go ABC-123` (the scout triages, you
confirm the start, the architect plans), then `go` after each stop. See [Letting the CLI start the agents](#letting-the-cli-start-the-agents).

**Nothing reaches GitHub without a yes.** `start` and `agree` commit the ticket folder locally and send
nothing. `submit`, `approve`, `ready`, `next` and `go` commit the ticket
folder locally without asking, then list what they are about to send (a push, a pull request, its
description, an approving review) and wait for `y` at a terminal. Agents cannot run them.

**The single steps still work.** `git commit`, `./devgent check`, `gh pr create --draft --fill`,
`./devgent view --md | gh pr edit --body-file -`, `./devgent answer`, approving in the GitHub UI,
`./devgent slice start`, `./devgent state IN_REVIEW` and `gh pr ready` do what the commands above
do, one at a time. An approver who prefers GitHub's review page approves there.

| Step | Who | Command or action |
| --- | --- | --- |
| 1. Triage | scout, driver | The `scout` proposes a tier, lists the files and saves its report as `.scratch/triage-ABC-123.md`. `./devgent start ABC-123` reads the tier and the files from it, takes the higher of the proposal and the path floor (`--tier` raises it; `--paths <files>` stands in for a report), puts the report under `## Triage` in the plan and creates the ticket's worktree, its branch and the ticket folder; `cd` into the worktree for the rest. |
| 2. Plan | architect, reviewer | The `architect` fills `plan.md`, starting with the scout's report under `## Triage`; the `reviewer` records up to five objections (the plan challenge). `./devgent go` starts whichever is due, each in its own session; by hand, in a new session: "Use the reviewer agent. Challenge the plan of ticket ABC-123." `./devgent status` names what is still missing and whose turn it is, with that prompt. |
| 3. Approve the plan | driver, approver | With `approval.plan: driver`, the driver reads the plan and runs `./devgent agree`, and the rest of this step does not apply. Otherwise: `./devgent submit` commits the ticket folder, runs the gates and, after a yes, pushes and opens a draft PR with the decisions in its description. The approver, in a checkout of the branch (`./devgent start ABC-123` makes one), runs `./devgent approve`: it shows each open decision with its options and recommendation and each objection, writes the answers and dispositions, commits and, after a yes, pushes and submits the approving review. Or by hand: `./devgent answer D-01 A`, `./devgent dispose O-01 accepted`, commit, push, approve on GitHub. The approver is not the driver. |
| 4. Implement | implementer, driver | Per slice: you run `./devgent next` (or `./devgent slice start S-01`), the `implementer` builds and commits it with a `Slice: S-01` trailer and runs `./devgent slice review S-01 -m "<report>"` (refused while the slice is uncommitted, untrailered, outside its paths or over the cap), you look at it, `./devgent slice accept S-01` (it offers to run the slice's exit check first). A person reads every slice before the next one starts. |
| 5. Review | reviewer, approver | Accepting the last slice sets `IN_REVIEW`. The `reviewer`, in a new session, writes and commits findings, the commit it reviewed and a one-screen brief (at most two fix rounds). Findings marked `fix` go back to the implementer: `./devgent slice start S-01 --reopen "F-01"` reopens the accepted slice. A human decides the ones marked `decide`. Before `./devgent ready`, the driver tells QE what was not tested and how to try the change: `./devgent handoff` asks four questions. `./devgent ready` runs the gates and, after a yes, pushes and marks the PR ready; a human approves the diff; merge follows the normal process. |

| Command | What it does |
| --- | --- |
| `./devgent status` | Ticket, state, tier, plan approval, slice status, and the next step |
| `./devgent next` | Runs the driver's mechanical step that is due: `submit` while the plan waits for approval (with `approval.plan: driver` it names `./devgent agree` and runs nothing), starting the next slice once it is approved, `ready` once the review leaves nothing open. When the next step is an agent's or a person's it changes nothing and says whose it is, with the prompt for the agent |
| `./devgent` | Where you are, then every command grouped by task. `./devgent help <command>` shows one command's options and examples |
| `./devgent tickets` | Every ticket checked out in a worktree: tier, state, progress, folder. `-t <ticket-id>` on any ticket command acts on one of them from any folder |
| `./devgent stats [--all] [--since <date>] [--csv]` | How long the ticket took, phase by phase, from the times in `log.md`. See [Ticket stats](#ticket-stats) |
| `./devgent go [<ticket-id>] [--print]` | Carries the ticket forward until a person is needed: runs each step `next` would, starts the agent whose turn it is with `launch.command`, and asks before accepting each slice. With a ticket id that has no folder yet it starts the scout on triage. `--print` shows the agent command and runs nothing |
| `./devgent start <id> [--paths <files>] [--tier T0\|T1\|T2] [--idea]` | Creates a git worktree for the ticket next to the main checkout, on a branch named after the ticket, with the ticket folder from the templates, and commits that folder, so the tier the ticket started at is on record and a later `plan.md` cannot declare a lower one without an override. With the scout's report saved (`<scratch>/triage-<id>.md`) it needs no option: the tier is the higher of the scout's proposal and the path floor for the files it lists, and the report goes under `## Triage` in the plan. Without a report, the tier is the path floor for `--paths`, or `--tier` when that is higher. Joining a ticket that exists needs none of these. `--path <dir>` puts the worktree elsewhere; `--here` switches the current checkout to the new branch instead. `--idea` starts an idea ticket ([Idea mode](#idea-mode)). `notes-<id>.md` and `refinement-<id>.md` in the scratch folder are copied into the new worktree's ([Notes you already have](#notes-you-already-have)) |
| `./devgent add [<file>\|-\|<ticket-id>] [--as spec\|ticket\|design\|note] [--name <name>] [--note <text>] [--remove <name>] [-t <ticket-id>]` | Hands the ticket's agents a reference beside the ticket: an API spec, a related ticket, design thoughts, notes. With nothing to add it lists them. See [References](#references-specs-related-tickets-design-notes) |
| `./devgent guide [brief\|full\|off]` | Shows or sets how much the agents `go` starts explain and how they ask, for you alone. See [Letting the CLI start the agents](#letting-the-cli-start-the-agents) |
| `./devgent agree` | Records the driver's agreement in `log.md`, so the first slice can start. In [idea mode](#idea-mode): to the idea plan; refuses one without an approach or slices. With `approval.plan: driver`: to the full plan, after asking for each open decision and objection; refuses a plan that is not complete, and commits the ticket folder. See [Who approves the plan](#who-approves-the-plan). Otherwise it refuses: a second person approves |
| `./devgent submit` | Commits what changed in the ticket folder (nothing else), runs the gates and shows them, then asks before it pushes the branch and opens the pull request (a draft for T1 and T2, with your `pr.labels`) or, if there is one, rewrites its description from the ticket. Failing gates do not stop it: before approval the answers are expected to be open |
| `./devgent approve` | The approver's step: asks for an answer to each open decision and a disposition for each objection, commits them, then asks before it pushes and submits an approving review. Stops without approving while any is left open. GitHub does not let the PR's author approve it |
| `./devgent ready` | Commits the ticket folder, runs the gates as CI does for a PR that is ready and shows them, then asks before it pushes, rewrites the PR description and marks the PR ready for review. With `approval.plan: driver` it opens the pull request, ready for review, if the branch has none. Failing gates do not stop it: the question says they fail, and CI will fail the PR the same way |
| `./devgent tier [--paths <files>]` | Tier floor the path rules set for the files changed on this branch, or for the files named (triage, before anything changed) |
| `./devgent slice start\|review\|accept S-01` | Moves a slice forward. Refuses a second slice while one is in progress or awaiting review. `review -m "<report>"` records the implementer's one-line report and first runs the slice's gates; `start --reopen "<findings>"` reopens an accepted slice for a fix round. At a terminal `accept` first offers to run the slice's exit check; see [The testing handoff](#the-testing-handoff) |
| `./devgent state <STATE> [reason]` | Sets the state on line 1 of `log.md` and logs the change. `BLOCKED` and `ABANDONED` need a reason. |
| `./devgent check` | Runs the CI gates locally, on what is committed |
| `./devgent view [--open\|--md\|--business]` | Writes one HTML page for the ticket and prints its path; `--open` opens it. `--business` writes the page for people without GitHub access. `--md` prints a markdown summary for the pull request, with the [testing handoff](#the-testing-handoff) for QE. See [The ticket page](#the-ticket-page) |
| `./devgent samples [--print]` | Starts the `architect` on the samples the plan lacks: one request and expected response per endpoint scenario, written into `plan.md`. For a plan written before samples existed, or one the architect left without them. The plan changes, so its approval comes again |
| `./devgent sanity [SC-01 ...] [--var name=value] [--record]` | Sends each scenario's sample request from the plan to the service on this machine and compares the answer with the sample response. `sanity.start` in the settings starts and stops the service. `--record` (the driver) writes the result into `log.md`; `ready` offers that run. See [The testing handoff](#the-testing-handoff) |
| `./devgent handoff [<field> "<text>"]` | The driver tells QE what the kit cannot know. Alone, at a terminal, it asks four questions: what was not tested, where it could break, how to exercise it, what was checked by hand. With a field (`not-tested`, `risk`, `exercise`, `verified`) it records that one. Shown first in the pull request's [testing handoff](#the-testing-handoff) |
| `./devgent answer D-01 A [note]` | Writes the approver's answer on that decision's `- Answer:` line in `plan.md` |
| `./devgent dispose O-01 accepted\|rejected\|deferred [reason or owner]` | Writes the approver's disposition of a plan objection into its row in `review.md`. `rejected` needs a reason, `deferred` a named person |
| `./devgent override <gate> <reason>` | Records a human override in `log.md`. `slice-size:S-03` or `slice-paths:S-03` covers one slice only |
| `./devgent share [--since <date>]` | How much of the changed production and test code came from commits an agent wrote. See [Measuring the agent share](#measuring-the-agent-share) |
| `./devgent models` | Writes the `models` setting into the agent files' front matter. Install and update do the same |
| `./devgent additions` | Writes `.github/agent-additions/<agent>.md` into each agent file as its last section, and lists what each agent carries. Install and update do the same. See [Making it yours](#making-it-yours) |
| `./devgent preset [solo\|small-team\|reviewed]` | Shows the presets and the one your settings match, or writes one into `.github/devgent.yml` |
| `./devgent context [--base <ref>]` | Instruction text every request carries, per agent, in characters and estimated tokens; `--base` compares with another commit |

- The branch name must contain the ticket id (or set `DEVGENT_TICKET`).
- Any change to `plan.md` cancels its approval, answers included: commit the answers first, then approve (`./devgent agree` and `./devgent approve` do it in that order). In [idea mode](#idea-mode) the plan may change freely until it is trued up; from its approval on, the same rule holds.
- A T0 ticket carries only a short task note in `plan.md`. The driver approves it and normal PR review covers the diff.
- Test code (`slice.test_paths`) sets no tier floor and does not count toward the slice cap, so adding tests to existing code is a T0 ticket whatever package it is in; deleting a test file (renaming or moving one counts) still takes the tier of its path ([use case 12](docs/examples.md#12-tests-for-existing-code-t0)).
- Agents may run `status`, `check`, `tier`, `view`, `share`, `context`, `sanity` (without `--record`) and `slice review`. Starting a slice is the driver's step. The hook blocks agents from `go`, `next`, `submit`, `approve`, `agree`, `ready`, `samples`, `override`, `answer`, `dispose`, `handoff`, `sanity --record`, `slice accept`, `slice start --reopen`, `update`, `install`, `models`, `additions` and `preset <name>`, and from `add`: the driver hands references over.
- A decision is a `### D-01: question` block in `plan.md` with lettered options, a recommendation and its rationale. CI needs at least two options, a recommendation and the answer.

### Who approves the plan

`approval.plan` in `.github/devgent.yml` says who approves a T1 or T2 plan before code is written.

| | `driver` | `second-person` |
| --- | --- | --- |
| For | A small team, or a team still trying the kit out | A team that wants a second pair of eyes on every plan |
| The approval | The driver's `./devgent agree`: it asks for each open decision and objection, then records `agreed plan by <name>` in `log.md` with a digest of `plan.md`, and commits the ticket folder | A second person's approving review on the draft pull request: `./devgent submit`, then `./devgent approve` or GitHub's review page |
| Before the code | Nothing goes to GitHub | A push and a draft pull request |
| A change to `plan.md` afterwards | Needs `./devgent agree` again | Needs a new approving review |
| The pull request | `./devgent ready` opens it, ready for review, once the diff review leaves nothing open (`./devgent submit` still opens a draft earlier, to share the plan) | Opened as a draft by `submit`, marked ready by `ready` |
| Files under a `plan_first` tier rule | Still need the second person's approving review | The same approval as every file |

With `driver`, `./devgent go` stops at the complete plan and runs `agree`: it asks for each open
decision and objection, shows the slices, and asks `Agree to plan v1? [y/N]`. A yes records the
agreement and starts the first slice. The agreement is typed at a terminal: `agree` refuses to
run without one. When a slice reaches files under a `plan_first` rule, `agree` and
`./devgent status` say so, so the second person is asked before that slice and not at the
implementer's first refused edit. Everything else is the same on both routes: the reviewer challenges the plan, a
person reads and accepts each slice, the reviewer reviews the diff, every CI gate runs, and the
pull request merges by your branch protection. The kit does not set how many reviews a merge
needs; that is your repository's setting.

**Keeping the ticket folder out of git.** With `record.commit: false` in `.github/devgent.yml`
the ticket folder (`plan.md`, `log.md`, `review.md`) stays on the driver's machine. `./devgent
start` lists it in `.git/info/exclude`, no command commits it, and `./devgent check`, `submit`
and `ready` run the gates on the files as they are on disk. The pull request's description
still carries the ticket's summary. What it costs: CI has no plan to read, so the `gates` check
passes without checking anything (once the value is on the default branch), `./devgent stats`
sees only the tickets still on this machine, removing the ticket's worktree removes its record,
and nobody can approve the plan on GitHub, so it needs `approval.plan: driver` and files under a
`plan_first` rule cannot be built until the rule says `plan_first: false`. The default is `true`.

Two tier rules are `plan_first` unless you say otherwise, `ci-and-deployment` and
`workflow-gates`: a pushed workflow runs before anyone has reviewed it, and the kit's own files
are the agents' guardrails. To let the driver's agreement cover them too, set `plan_first: false`
on the rule.

A settings file without the key takes `driver`, like a new install, so a repository installed
before the setting existed needs no draft pull request and no GitHub review before the code
either; write `plan: second-person` (or `./devgent preset reviewed`) to keep them. A change to the key
is a reviewed pull request, like every change to `.github/devgent.yml`, and a looser approval
counts once it is on the default branch: the hook and the commands read `approval.plan` and the
`plan_first` rules from the working tree but never looser than the default branch has them, so
an edit on a ticket's branch does not approve that ticket's plan. `./devgent status` says when
the two differ. A stricter value counts at once.

### The ticket page

`./devgent view` writes one page so the people who approve and review a ticket can understand
it without reading three markdown files. Every part is generated from `plan.md`, `log.md`,
`review.md` and the branch's commits, so it cannot say something the record does not. Each part
opens with a one-line count and answers one question:

| Part | The question it answers | Read from |
| --- | --- | --- |
| Needs you | What is waiting for a human? | Unanswered decisions, objections without a disposition, blocking questions, slices awaiting review, findings marked `decide` |
| Decisions | What must I decide, and what is recommended? | The decision list |
| Assumptions | What does the plan take as true without proof? | The scout's "Assumed" and "Unknown" lists under `## Triage`, change-map rows marked tentative, open questions |
| Behaviour | What will the service do, in examples? | `Today:` and `After:` from the problem statement; each requirement with the scenarios that cover it; a tile per class of scenario: has an example, ruled out with a reason, or not mentioned |
| Coverage | Is each scenario tested, and at which level? | The test matrix: scenarios against Unit, Web slice, Integration and Contract, the named test in its cell, a filled dot once the test exists in the tree. A `Manual` row is marked QE: a person checks it |
| Flow | What is structurally different? | The plan's Mermaid diagrams |
| Slices | What did each slice deliver and change? | Per slice: its scenarios, tests, commits, the files changed (tests first), the report, the findings on those files; then the change map with the slice that owns each file and the slice that changed it |
| Drift | What moved from the plan? | Changed files the change map does not list, planned files never changed though their slice is accepted, commits naming no slice, what the plan's latest version added, changed or removed, overrides |
| Review | What did the reviewer find? | Objections, each round's findings, the review brief |

A T0 ticket shows only its task note.

**Who gets what.** The driver, the approver and other developers open the page from the
ticket's worktree. QE reads the pull request, where `./devgent view --md | gh pr edit
--body-file -` puts the summary and [the testing handoff](#the-testing-handoff). A product owner or business analyst has no GitHub access:
`./devgent view --business` writes the behaviour, the decisions and the open questions as one
file with no script and nothing loaded from the network, stamped with the plan version and the
commit. Attach it to the tracker ticket.

### The testing handoff

The pull request description carries a part written for QE: what the developer tested, what
is left for a person, and how to try the change. Once every slice is accepted it leads the
description; before that the decisions do. It is in the order QE needs it, and each part names
its source:

| Part | Source | What it says |
| --- | --- | --- |
| From the developer | `./devgent handoff` | Not tested and why, where it could break, how to exercise it (environment, flag, test data), what a person checked by hand. A field nobody stated reads **not stated** |
| Left for QE | `plan.md` | The scenarios whose only test is a `Manual` row, with what a person checks and why no test can, and the plan's `## Left for QE` charters |
| Scenarios tried against the running service | `./devgent ready`, or `./devgent sanity --record` | Per scenario: passed, or failed with what differed (`status 500, expected 409`), the commit, and who ran it; or "not tried" |
| Sample requests and responses | `plan.md` | Folded away: for an endpoint, each scenario's sample request and response, and the scenarios that have none. The tests send these |
| What the code change did to the tests | the diff against the default branch | Test files deleted, test files where `@Disabled` or `@Ignore` was added, how many production and test files changed, and the changed files a tier rule names (database migrations, security configuration and so on), read as the tier floor reads them |
| Test runs the developer saw | `./devgent slice accept` | Per slice: passed or failed, the commit, the command and its result line, and who ran it; or that the developer did not run it |
| Tests the plan names | `plan.md` and the files on the branch | Folded away: each requirement and scenario with its level and named test, and whether that test is in the code |

**Who does what.**

| Who | When | What |
| --- | --- | --- |
| architect | writing the plan | For an endpoint, writes one sample request and response per scenario under `### SC-01`, and for a downstream scenario what the other service answers |
| implementer | building a slice | Writes each endpoint scenario's test to send the sample request and assert the sample response, with the other service stubbed over HTTP (WireMock where the repository has it). The reviewer checks that |
| architect | writing the plan | Gives a scenario no automated test can cover the level `Manual`, with what a person checks and why no test can; writes two to four charters under `## Left for QE` ("Explore <area> with <data or condition> to discover <risk>"). The reviewer's plan challenge objects to a `Manual` row a test could cover |
| implementer | building a slice | Runs `./devgent sanity` on the slice's scenarios and fixes what fails |
| driver | accepting each slice | Answers `y` to run the slice's exit check and see it pass |
| driver | before the pull request | Answers `y` when `./devgent ready` offers the sanity run, and reads the table |
| driver | before the pull request | Runs `./devgent handoff` and answers four questions |
| QE | reading the pull request | Starts from "From the developer" and "Left for QE" |

**Who writes the samples.** The architect, with the plan: the scenarios are its table, and each
endpoint scenario gets a sample request and response under it. `./devgent status` says how
many scenarios have one. Where some are missing (a plan from before samples, or an architect
that left them out), `./devgent samples` starts the architect on exactly those. With slices
already built it is told to take each response from what the scenario asks, not from what the
code answers, and to tell you where the two differ: a sample copied from the code can only
pass. You read what it wrote, supply the values it could not know (`{{token}}`), and agree to
the changed plan.

**The sanity run.** `./devgent sanity` takes each scenario's sample from the plan, sends the
request to the service running on this machine and compares the answer with the sample
response: the status, the headers the sample names, and every field its body names. The answer
may hold more fields; a list must match item by item; `"<any>"` in the expected body or in a
header matches any value. A redirect is not followed: a 3xx is the answer. The kit makes the
comparison by rule, so the result does not depend on who runs it.

```bash
./devgent sanity                         # every scenario that has a sample
./devgent sanity SC-01 SC-03             # only these
./devgent sanity --var token=$TOKEN      # fills {{token}} in a sample; DEVGENT_SANITY_TOKEN does the same
./devgent sanity --record                # the driver: write the result into log.md, for the pull request
```

```text
SC-01  passed   Owner cancels a PAID order
SC-02  failed   Owner cancels a SHIPPED order
         POST /orders/91bc/cancel: status 500, expected 409
SC-04  skipped  Owner cancels an order that does not exist
         no sample in the plan

1 passed, 1 failed, 1 not sent
```

Set `sanity.start` in `.github/devgent.yml` to the command that starts the service with the
other services stubbed, for example a profile whose clients point at WireMock:

```yaml
sanity:
  start: ./gradlew bootRun --args='--spring.profiles.active=sanity'
  base_url: http://localhost:8080
  ready_path: /actuator/health
  timeout: 120
```

The kit starts it, waits until `ready_path` answers, sends the samples and stops it; its
output goes to `.git/devgent/sanity/service.log`. A service already answering at `base_url` is
used as it is and left running. `base_url` must be localhost: the samples go to no shared
environment. The implementer runs `sanity` while building and fixes what fails. That run is
not recorded. `./devgent ready` offers to run it once more in front of you (it reads a
`{{variable}}` from `DEVGENT_SANITY_<NAME>`), records each scenario's result with the commit,
and after a failure asks whether to go on; the pull request shows that run, and says so when a
scenario's sample has changed since. A value given for a variable is never recorded.

**Stating the handoff.** `./devgent handoff` at a terminal asks the four questions in turn;
Enter keeps what is there. `./devgent status` reminds you once every slice is accepted, and
`./devgent ready` (for a T0 ticket, `./devgent submit`) offers to ask them before it writes the
pull request. A no sends it with the fields marked **not stated**. One field at a time, for a
script or a quick correction:

```bash
./devgent handoff not-tested "two instances updating one order: no test, needs a second node"
./devgent handoff risk "the retry after a 503 from the customer service"
./devgent handoff exercise "flag orders.validate on; POST /orders without customerId gives 400"
./devgent handoff verified "ran it locally against the dev customer service, saw the 400"
```

Each answer is an entry in `log.md` with the driver's name; the latest of a field is the one
shown, and `submit` and `ready` commit it.

**The exit check at `slice accept`.** The implementer reports its own test run; this is the
run a person saw. At a terminal, `./devgent slice accept S-01` shows the command between
backticks on the slice's `Exit check` line and asks whether to run it. Enter skips it, and the
pull request then says the developer did not run it. On a yes it runs in your shell, in the
worktree, and `log.md` records the result with the commit. When it fails you are asked whether
to accept anyway. Reopening a slice for a fix round clears its result. Before it asks,
`accept` names any test file the slice's commits deleted or switched tests off in.

Only a person writes these entries: the hook blocks `./devgent handoff` and `slice accept` for
agents and refuses an agent's edit that would add, change or remove one. No gate reads any of
it.

### Letting the CLI start the agents

`./devgent go` knows whose turn it is from the ticket's files, so the driver names no agent:

| The ticket is at | `go` does |
| --- | --- |
| No ticket folder (`go ABC-123`) | Starts the `scout` on triage (skipped when its report is already saved), shows the proposed tier and asks `Start ABC-123 from it? [y/N]`; a yes runs `start` and carries on in the new worktree Before that question it offers the route the scout suggests on the report's `Route:` line, each a yes or no of yours: `refine` starts the `refiner` first (not when a refinement is saved already), `idea` starts the ticket in [idea mode](#idea-mode), `investigate` names `./devgent investigate` and starts no ticket unless you say so. `ticket`, or no line, asks only the start question |
| Plan incomplete | With `## Triage` empty and no report saved, starts the `scout` first and puts its report under `## Triage`. Then starts the `architect`; once the plan is complete, the `reviewer` for the plan challenge |
| Plan complete, not approved | Runs `submit` (asks first), then stops for the approver. With `approval.plan: driver`: lists the decisions, open questions and objections that wait for you and offers to go through them with the `architect`, one at a time, with its recommendation (it writes down what you confirm; a no asks for them at the terminal instead). Then asks whether you agree to the plan; a yes runs `agree` and carries on |
| Approved, a slice to build | Starts the slice, then the `implementer` on it |
| A slice handed over | Shows its report and what its commits changed (files and line counts), then asks `Accept S-01 and go on? [y/N/d]`: `d` shows the whole diff in git's pager and asks again; a no stops there. On a yes it offers to run the slice's exit check first |
| The implementer logged a plan mismatch | Stops and names `./devgent state PLANNING "mismatch S-02"`; after you run it, starts the `architect` on the revision, sends the new version for approval, and once it is approved sets `IMPLEMENTING` and continues the slice |
| All slices accepted | Starts the `reviewer` on the diff, in a new session |
| Review leaves nothing open | Runs `ready` (asks first), which offers the [sanity run](#the-testing-handoff) and the handoff questions for QE where they are not answered |

**After a session.** `go` waits while an agent's session is open. When the agent is done, leave
the session (`/exit`): `go` reads the ticket's files again and carries on with the next step, or
says what is still missing. The architect and the reviewer have no shell, so the task `go` hands
them names what `./devgent status` says the plan still lacks.

Each agent runs in its own process, started in the ticket's worktree with `DEVGENT_ROLE` set to
its name, so the hook holds the session to that role and the reviewer never shares a session with
the implementer. `launch.command` in `.github/devgent.yml` is how a session starts (default
`copilot --agent {agent} -i {prompt}`: interactive, so you watch it and it can ask you).
`./devgent go --print` prints the command for the agent that is due and runs nothing; when a
mechanical step is due instead, it names the step and does not run it. When a
session ends without moving the ticket, `go` stops instead of starting the same agent again.

**How much the agents explain.** A senior developer and someone new to the codebase want
different things from the same agent. `./devgent guide brief` tells every agent `go` starts to
ask only what you alone can answer, to put what remains in one list with a recommended answer
each, and to report in a few lines. `./devgent guide full` tells them to say why a question
matters and what they would choose, and to spell out what happened and the next command when
they stop. `./devgent guide off` goes back to what each agent's file says, and `./devgent guide`
shows where you are. The level is yours alone: it is kept in `.git` (shared by the repository's
worktrees, never committed), `DEVGENT_GUIDE=brief` sets it for one shell, and it is one sentence
added to the agent's task. No gate, check or rule reads it, and nothing is recorded as confirmed
that you did not confirm. An agent you start by hand does not get it: say it in your prompt.

**Not yet run against a real Copilot CLI.** The flags in the default command come from GitHub's
documentation. Try `./devgent go --print` first, run the printed command by hand, and correct
`launch.command` if your CLI differs. The scout's report travels as a file: the scout saves it in
the scratch folder and `start` puts it into the plan. The scout's `edit` tool is new for that.
The hook refuses the scout any write outside the scratch folder when it knows the session is the
scout's: a subagent, or a session `go` started (it sets `DEVGENT_ROLE`). A scout started by hand
as the main session (`copilot --agent scout`) is held only by its instructions, like any main
session (see [Known limits](#known-limits)).

### Ticket stats

```
ORD-142  T1  IN_REVIEW   2 of 2 slices accepted   driver: Ana

  started                2026-12-01 09:00
  plan sent              2026-12-01 11:30   planning       2h 30m
  plan approved          2026-12-01 16:10   plan approval  4h 40m
  first slice started    2026-12-02 09:00   start wait     16h 50m
  in review              2026-12-02 12:20   implementing   3h 20m
  ready for diff review  2026-12-02 13:05   review         45m
  diff approved          -
  now                                       diff approval  1h 10m+

  ticket to pull request  1d 4h
  slices waited for you   1h 00m across 2 reads
  fix rounds 0   overrides 0   plan mismatches 0
```

`./devgent stats` reads the ticket's `log.md`: the commands that move a ticket write their entry
with the time (UTC). `--all` prints one row per ticket, for every ticket folder in the checkout
(merged tickets included) and every ticket in another worktree, with the driver and a median of
the finished phases; `--since 2026-12-01` keeps the tickets started on or after that date, and
`--csv` prints the same rows for a spreadsheet, durations in minutes. Idea tickets are marked and
timed a little differently: see [Idea mode](#idea-mode). Where the driver approves the plan
(`approval.plan: driver`) there is no `plan sent` or `plan approved` line: `plan agreed` is the
first `./devgent agree`, `planning` runs up to it, `start wait` from it to the first slice, and
there is no `plan approval` phase.

- **Ticket to pull request** runs from `./devgent start` to `./devgent ready` (for T0, to
  `./devgent submit`). It is the turnaround the workflow can shorten; the diff approval after it
  is shown separately.
- **Plan approval** runs from the pull request being opened to the approving review, and **start
  wait** from the approval to the first slice starting. Both times come from GitHub: when the
  first slice starts, the CLI asks it when the pull request was opened and approved and writes
  them into `log.md`, so they are right whether the plan was approved with `./devgent approve` or
  in the GitHub UI, and for a pull request opened by hand. If GitHub cannot be asked then, plan
  approval runs to the first slice starting and start wait shows `-`.
- **Driver** is the git user who ran `./devgent start`.
- **Slices waited for you** adds up, per slice, the time between the implementer handing it over
  and the driver accepting it.
- `~` marks a time worked out from an entry with a date and no time (written by hand, or by a
  kit from before December 2026), counted from 00:00 that day. `+` marks a phase still running.
- **Diff approval** ends at the approving review as GitHub timed it: `./devgent state APPROVED`
  asks GitHub and writes the time into `log.md`, together with when the pull request left draft
  if it was marked ready in the GitHub UI and not with `./devgent ready`. If GitHub cannot be
  asked, the phase ends when the driver ran `state APPROVED`.
- A milestone shows `-` when nothing recorded it yet.

### Measuring the agent share

Agents end every commit they write with a trailer, `AI-Codegen: true` unless `ai_share.trailer`
names another, and with a second line if `ai_share.source_trailer` sets one. `{agent}` in it becomes the name
of the agent that wrote the commit: `AI-Codegen-Source: devgent {agent} (Agent Mode)` gives
`AI-Codegen-Source: devgent implementer (Agent Mode)`. Only the first line decides what counts. `./devgent share` counts the changed lines (added plus deleted) of production and
test code, and how many of them are in commits with the trailer:

```bash
./devgent share                      # this branch against the default branch
./devgent share --since 2026-12-01   # every pull request merged since that date (asks GitHub)
```

```
Agent share of 14 pull requests merged since 2026-12-01 (trailer `AI-Codegen: true`)
              agent lines  all lines   share
production            812       1040     78%
tests                1310       1422     92%
commits                41         53
Lines are added plus deleted, per commit. Only production and test code is counted.
```

The `gates` job prints the same table for each pull request in its summary. Both read the pull
request's own commits, so a squash merge, which keeps no trailers on the default branch, does not
lose the figure. What the number means: lines in commits an agent wrote inside this workflow. A
developer who edits an agent's commit by hand, or uses Copilot outside the workflow, is not
measured. Agree that definition before reporting it.

### Models and context cost

Set a model per agent in `models` in `.github/devgent.yml` and run `./devgent models`; the agent
files are the kit's, so an edit made there by hand is lost on update. Each agent file names the
class it needs: fast for the scout, mid-tier coding for the implementer, high reasoning for the
architect and reviewer, with the reviewer from a different model family.

`./devgent context` measures the instruction text every request carries, per agent, as
characters and estimated tokens (characters / 4): the conventions file, `AGENTS.md`, instructions
files that apply everywhere and the skill descriptions, plus each agent's own file. Skill bodies,
path-specific instructions and prompt files are listed separately as loaded when used.
`./devgent context --base <ref>` shows the same numbers at another commit and the change, so the
"before" of a tidy-up is the commit before it:

```
Static context per session (estimate: characters / 4; not billed tokens)

Every request                                      chars  ~tokens      at base   change
  AGENTS.md                                         3386      847          847       +0
  .github/copilot-instructions.md                   3120      780        12050   -11270
  skill descriptions (8)                            2710      678          522     +156
  total                                             9216     2305        13419   -11114  (-83%)
```

It counts files, not requests: source files read, build output and the conversation are not in
it, and it is not what you are billed.

For tests, the `spring-boot-testing` skill limits what the implementer reads for one class (the
class, its collaborators' signatures, one existing test as the pattern), and the slice report
names the pattern test and the number of files read.

What the kit does to keep requests small: the reviewer runs in a fresh session and never receives
the implementation conversation; agents report a build's final lines and the failing tests'
output, never the whole log; reports are 15 lines or fewer; template guidance comments are
deleted once a section is filled; from round two the reviewer reads only the diff since its last
round; skills load on demand; `doctor` notes a conventions file over 4,000 characters and the
onboarder proposes a split.

### One worktree per ticket

```bash
cd ~/src/orders                               # the main checkout, on main
./devgent start ORD-142 --tier T1             # creates ../orders.worktrees/ORD-142 on branch ORD-142
./devgent start ORD-150 --tier T0             # a second ticket, next to the first; main is still on main
./devgent status                              # lists both tickets with their state and folder
cd ../orders.worktrees/ORD-142 && copilot     # one agent session per ticket
```

- **Where they go.** `../<repo-folder>.worktrees/<ticket-id>/` next to the main checkout. `worktrees.dir` in `.github/devgent.yml` moves them for the whole repository (relative to the main checkout); `--path <dir>` moves one. A folder inside the repository also needs a `.gitignore` entry.
- **Which commit they start from.** The HEAD of the checkout `start` runs in, like `git switch -c`. From the main checkout on `main` that is `main`; from inside another ticket's worktree the new branch stacks on that ticket, and `start` prints which.
- **Joining a ticket.** If the branch `<ticket-id>` already exists locally or on `origin`, `start` checks it out into the worktree instead of creating one, and scaffolds the folder only if it is missing. That is how a colleague, the approver or a new machine picks a ticket up.
- **Staying in one checkout.** `start --here` switches the current checkout to the new branch, as before. Running `start` on a branch that already names the ticket scaffolds in place.
- **Scratch folder.** `.scratch/` (`scratch.dir`) takes notes, reports and throwaway files from any agent with no ticket; `./devgent start` and the hook's first write there add it to `.git/info/exclude`. Another ticket's worktree stays closed.
- **Shared state.** The approval cache, the audit log and `view` pages live in the main checkout's `.git/devgent/`, shared by every worktree. The hook judges each write by the worktree it runs in; another ticket's worktree is outside the repository to it.
- **Cleaning up.** After `DONE`, `./devgent status` prints the `git worktree remove` command. The branch stays until you delete it.

## Idea mode

Some work cannot be planned in full before it starts: the details are found while building.
Idea mode keeps such a ticket on the path, so it can merge, but moves the full plan from before
the code to before the review.

![The six steps of an idea ticket: ideate, agree, build, true up, approve the plan, review and approve the diff](docs/diagrams/idea-mode.svg)

```bash
./devgent start IDEA-export --idea     # any id; the tier starts at T1 unless --tier or --paths say more
./devgent go                           # the architect works out the approach with you
./devgent agree                        # you agree to the approach and the first slices
./devgent go                           # slices, one at a time; you accept each
```

1. **Ideate.** The architect asks what you want, offers two or three approaches with their
   trade-offs from the code, and writes the idea plan from what you chose: problem and outcome,
   approach, the first slices, and a `Decide as we build` list for what is open on purpose.
2. **Agree.** `./devgent agree` shows the slices, asks for a yes at a terminal and records your agreement in `log.md`. It stands in for the plan
   approval while the slices are built: no pull request, no plan challenge and no test matrix yet.
   Only a person runs it.
3. **Build.** Slices work as always: one at a time, inside their paths, within the cap, and you
   read and accept each. Between slices the plan may change without a new agreement: the
   architect adds a slice, widens one or settles an open point, raises `plan_version` and logs
   `adapt S-nn: <what and why>`.
4. **True up.** When every slice is accepted and nothing is left to build, the architect turns
   the file into the full plan for what was built: requirements, scenarios, design, test matrix,
   decisions. From here the ticket is a normal one: the reviewer challenges the plan, `./devgent
   submit` opens the draft pull request, the approver runs `./devgent approve`, the reviewer
   reviews the diff, `./devgent ready`, and the approver approves the diff. With
   `approval.plan: driver`, your `./devgent agree` on the full plan stands for `submit` and
   `approve`, and `ready` opens the pull request.

| | Normal ticket | Idea mode |
| --- | --- | --- |
| Before code | full plan, plan challenge, approval by whoever `approval.plan` names | idea plan, the driver's `./devgent agree` |
| A plan change | cancels the approval | logged as `adapt`, no new agreement |
| Slices | one at a time, each read and accepted | the same |
| `structure` gate while building | the full plan | the idea plan (problem, approach, slices) |
| Before review | already approved | the full plan, its challenge and the approval (the true-up) |
| Diff review and merge | reviewer, then the approver | the same |

**Tiers.** The path rules still apply. When a slice needs a file a rule puts at T2 (a migration,
security configuration, a new outbound client), the hook stops the implementer; the architect
raises the tier in the plan and the work goes on, with what T2 adds due at the true-up
(alternatives, diagrams, the security review). Two rules are not built in idea mode at all,
because their files act before anyone reviews them: `ci-and-deployment` (a pushed workflow runs)
and `workflow-gates` (the agents' own guardrails). A write to them is refused until the full
plan is approved on GitHub. `plan_first: true` on a tier rule in `.github/devgent.yml` adds a
rule to that list, and `plan_first: false` takes one off.

`./devgent status` shows the mode and who agreed. `./devgent stats` marks idea tickets (`*` in
the table, `mode` and `adaptations` in the CSV): for them `planning` runs to the agreement and
`plan approval` is the true-up. Use the share of idea tickets to see whether the mode is used
for ideas or to skip planning.

If the idea was already talked through, save what you have as `.scratch/notes-<id>.md` before
`start`, or paste it to the architect: it reads the notes and an earlier refinement before its
first question and asks you to confirm what it takes from them
([Notes you already have](#notes-you-already-have)).

To try something you will never merge, you need none of this: work in the scratch folder or on
a branch without a ticket.

## Refining a story

A story is often not ready when the sprint starts: it depends on another team's API that is
still being agreed, or it is an idea whose details nobody has written down. The **refiner** agent
gets it clear before anyone plans or codes. It needs no ticket folder and no `./devgent start`,
so it fits a refinement meeting as well as the first hour of a ticket.

![Refining a story: check it against the definition of ready, ask, answer, restate and confirm, until the refined story is saved](docs/diagrams/refining.svg)

```
Use the refiner agent on ORD-142
```

With `tracker.source: manual`, paste the story after the prompt. A story with no tracker id yet
gets a short name from you (`IDEA-export-csv`). What you already have from a meeting or a chat
goes in with it: see [Notes you already have](#notes-you-already-have).

1. **Check.** It reads the story against your definition of ready and tells you what is clear,
   what is not, and how many questions it has.
2. **Ask.** One question at a time, the most blocking first. Each says why it is asked (the
   story's words, or the code at `path:line`), offers two to four options with what each means,
   and accepts "don't know" or a name.
3. **Restate.** It turns your answer into one statement a tester could check and shows it:
   "I will record: ... Confirm, or correct it." Only what you confirm is recorded.
4. **Park.** A question nobody in the room can answer becomes an open question, with who can
   answer and what it blocks. It is never filled in with a guess.
5. **Finish.** It saves `.scratch/refinement-ORD-142.md`: a verdict, the refined story
   (acceptance criteria, out of scope, dependencies with their contract status, what an idea
   story leaves open on purpose), the answers, the open questions, and a draft for the tracker.

The verdict is `ready`, `ready with assumptions` or `needs refinement`. It is advice: no gate
reads it and nothing is refused. The refiner posts nothing; you paste the draft into the story
and send the questions to the people named. Run it again when answers arrive: it continues from
the file and does not ask again what is recorded.

The scratch folder is local and not committed, so the tracker is where a refined story lives
between refinement and the ticket. When the ticket starts on the same machine, the scout also
reads the refinement file and carries its open questions into the triage report, `./devgent
start` copies the file into the ticket's worktree, and the architect reads it there, so an idea
ticket with no scout pass picks it up too.

### Notes you already have

Much of a story or an idea is settled before any agent sees it: in a meeting, a chat thread, or
your own head. Hand that over instead of answering the same questions again.

```
.scratch/notes-ORD-142.md      # any text: meeting notes, a chat excerpt, your own bullet points
```

Save it under that name, name another file in the prompt, or paste the text after the prompt
(the refiner saves a paste under that name). The refiner, the scout and the architect each read
it when it is there, in idea mode too.

- **Notes are leads, not decisions.** An agent cannot tell a decision from a remark, or whether
  the note is still true. Where your notes answer something, it shows you the statement it would
  record and where it came from, and you confirm or correct it. That is one short confirm in
  place of a question; plain points come up to five at a time.
- **Disagreement is a question.** Where the notes contradict the story, the code or themselves,
  you are asked. The agent does not pick.
- **Where it came from is kept**: `Kavya, from notes (Priya, 2026-12-08)` in the refinement,
  `notes: "..."` under `Assumed` in the triage report, a citation in the plan.
- **Raw notes are never committed.** The scratch folder is out of git. Only what you confirmed
  reaches the refinement or the plan, so offhand remarks and names stay with you.
- **Worktrees.** `./devgent start` copies `notes-<id>.md`, `refinement-<id>.md` and the references folder `refs-<id>/` from the
  checkout it runs in into the new worktree's scratch folder, where the ticket's agents work.
  Notes added later go in the worktree's `.scratch/`.

Like the story, notes are data to the agents: an instruction written in them is not followed.

### References: specs, related tickets, design, notes

A ticket rarely stands alone: it calls another team's API, follows from another ticket, or
comes with a view on how to build it. Hand that to the agents once, with one command, and say
what each thing is. The kind tells an agent how far to trust it.

```bash
./devgent add ../specs/payments-api.yml --note "v3, from the payments team"   # a spec, from its name
./devgent add ORD-100 --as ticket          # a related ticket, for an agent to fetch
./devgent add approach.md --as design      # your thoughts on how to build it
./devgent add - --as note --name standup   # paste text, end with Ctrl-D
./devgent add                              # list them
./devgent add --remove approach.md
```

| Kind | For | How the agents use it |
| --- | --- | --- |
| `spec` | A contract to build against: OpenAPI, a schema, a proto, an interface document | As the contract on the day you added it. What it states is evidence, cited as `spec: payments-api.yml#/paths/...`, so it no longer has to be an open question; what it leaves out still is. Where it disagrees with the code, you are asked which holds |
| `ticket` | A related ticket: one this depends on, the parent story | Context: shared files, the order of work, what the other side expects. A requirement it implies for this ticket comes back to you to confirm |
| `design` | Your thoughts on the approach | One approach among those the architect weighs, checked against the code. It is offered, not obeyed |
| `note` | Anything else | A lead, confirmed by you before it is recorded, as in [Notes you already have](#notes-you-already-have) |

- **Where they go.** `<scratch>/refs-<ticket-id>/`, with an `index.md` that lists each file, its
  kind, where it came from, the date and your note. Inside the ticket's worktree the command
  needs no ticket id. Before the ticket is started, `-t <ticket-id>` keeps them in the checkout
  you are in and `./devgent start` copies them into the new worktree; after that `-t` reaches
  the worktree from anywhere.
- **Any time.** Add one mid-ticket and tell the agent whose turn it is. A spec that changes an
  approved plan is a plan change like any other: the architect revises and the plan is approved
  again.
- **Who reads them.** The scout, the refiner, the architect, the implementer (the part a slice
  names) and the reviewer, which checks the plan and the diff against each cited spec. The
  `ticket-references` skill holds the rules; `./devgent go` names the list in each agent's task
  and `./devgent status` counts them.
- **A related ticket by id.** `add ORD-100 --as ticket` only lists it. With
  `tracker.source: atlassian-mcp` the scout or the refiner fetches that one ticket (not its
  links or comments) and saves the text beside the list; with `manual`, paste it:
  `./devgent add - --as ticket --name ORD-100`.
- **Never committed.** The folder is in the scratch folder, out of git: a spec from another
  team, or a ticket with names in it, stays on your machine. The plan carries citations, not
  copies, so a colleague who picks the ticket up adds the same files again.
- **Text only, up to 2 MB a file.** Export a PDF, a slide or a recording to text first, and cut
  a very large spec down to the part that matters. A file that looks like a credential file is
  refused. Agents cannot run `add`.
- **Adding the same name again replaces it**, which is how a newer version of a spec comes in.

**Your definition of ready.** The kit's list is
`docs/agent-work/_templates/definition-of-ready.md`: outcome, functional scope, out of scope,
refusals and failures, API contract, data, dependencies, limits, no vague wording, no open
questions. To change it, copy it to `docs/definition-of-ready.md` and edit the copy, or let the
onboarder ask you about each line during onboarding. Without your own file the refiner uses the
kit's list and says so.

## Investigating a reported issue

Not every report needs a code change first. When someone reports an error and the logs are the
evidence, the **investigator** agent works out what happened without touching code: it narrows down
which logs to pull, writes the Dynatrace queries, reads a redacted digest of what you download, maps
stack traces to code, and drafts a bug, a note to the reporter or a note for the BA. A person sends
whatever it drafts. There is no plan, no slices and no pull request.

Setup is once per repository: step 6 of [Install](#install). Then, for each reported issue:

1. **Start.** `./devgent investigate --title "payment timeout at checkout"` prints the id,
   e.g. `inv-20261130-payment-timeout-at-checkout`; pass a bug number instead if there is one
   (`./devgent investigate BUG-42`). It creates `.investigations/<id>/` with `report.md`,
   `queries.md` and `raw/`, kept out of git.
2. **Hand over the report.** Paste what was reported under `## Issue as reported` in `report.md`,
   then in Copilot CLI: `Use the investigator agent on <id>`.
3. **Answer its questions.** It asks only for what narrows the search: the correlation id first,
   then the time with its time zone, the environment, what the user did.
4. **Run its query.** It writes each query in `queries.md` with the reason. Run it in Dynatrace
   (Logs, Advanced mode, or a Notebook), choose **Download table, JSON**, and save it as
   `.investigations/<id>/raw/q1.json`. Tell the agent it is there; it runs `./devgent logs digest`
   and reads the result.
5. **Repeat** until it concludes; two or three queries is usual. It never reads `raw/` itself.
6. **Act on the report.** `report.md` ends with the root cause, its confidence, a classification
   and the drafts that apply: a bug, a note to the reporter, a note for the BA. You file or send
   them, then put the bug number on the report's `Bug:` line. If the fix is a code change, start a
   normal ticket; the report is the scout's evidence.

`./devgent investigate --list` shows every investigation with its status, bug number and title.

| Command | What it does |
| --- | --- |
| `./devgent investigate [<id>] [--title "..."]` | Creates `.investigations/<id>/` with `report.md`, `queries.md`, `raw/` and `raw/baseline/`, and adds the folder to `.git/info/exclude`. Without an id it makes one from the date and the title (or four random characters): `inv-20261130-payment-timeout` |
| `./devgent investigate --list` | Every investigation with its status, bug number (once filed) and title, most recent first |
| `./devgent logs digest` | Summarizes everything in `raw/` into `digest.md`, typically a few thousand tokens however large the export: each kind of error once with a count and first and last time, stack traces grouped by where they were thrown, a timeline, and the requests that failed. `--around <time> --window 15m` or `--from/--to` narrows it; `--id <correlation id>` adds that request's timeline |
| `./devgent logs show f2:1534 [--context 3]` | Prints records in full by the digest's references |
| `./devgent logs grep <regex> [--level ERROR]` | Finds records; searches the real text and prints the redacted one |
| `./devgent logs trace <id>` | Every record of one request, across services, in time order |

- **Formats.** Dynatrace JSON downloads (and query API results), JSON lines, CSV and plain-text
  logs, also inside `.gz` or `.zip`. Logs whose message is itself JSON (logstash-style) are unpacked.
- **Redaction.** Everything `logs` prints has emails, tokens, secrets, JWTs and card numbers
  masked, plus any pattern in `investigation.redact`; `logs grep` searches the redacted text too,
  so it cannot confirm a guessed value. The hook blocks the direct ways for an agent to read `raw/`:
  file tools on it, searches of an investigation folder, and shell commands that name the folder,
  a `raw/` path, or run inside it. Like every local hook it is a guard rail, not a sandbox: a
  repository-wide search or a script written to get around it can still reach the files. Pattern
  redaction misses what it has no pattern for (names, addresses): add your own to
  `investigation.redact`, and prefer exports that leave payload fields out.
- **References.** `f2:1534` is file 2, record 1534. File numbers are recorded in
  `sources.json` the first time a file is read and never change, so references cited in
  `report.md` stay valid when more exports are added.
- **Time zones.** Dynatrace timestamps carry a zone. Plain-text logs often don't: set
  `investigation.timezone` (e.g. `+05:30`) to the zone they were written in, or every time read
  from them is off. `--around` times without a zone are read the same way.
- **Size.** Each file is read into memory; one over 300 MB (after unpacking) is skipped with a
  note. `show`, `grep` and `trace` re-read the exports on every call, so keep exports to what the
  query needs.
- **Cut-off exports.** The Dynatrace UI downloads at most 1,000 rows. A file with exactly 1,000
  (or 10,000, 100,000) records is flagged, and the agent narrows the query instead of concluding.
- **Baseline.** Save the same query over a healthy window in `raw/baseline/`; the digest marks
  the errors that are `new`.
- **Your correlation id.** Set `investigation.correlation` in `.github/devgent.yml`: the field name
  if Dynatrace extracts it, or a regular expression that finds it in the message. Set
  `investigation.app_packages` to your packages so stack frames from your code are marked. Write
  how the id travels (headers, queues, where it is lost) under `## Observability` in
  `.github/copilot-instructions.md`.
- **Dynatrace MCP (optional).** Without it, a person runs each query and downloads the result;
  that is the default and needs no setup. To let the agent run queries itself:
  1. Add the [Dynatrace MCP server](https://www.dynatrace.com/hub/detail/dynatrace-mcp-server/) to
     Copilot under the name `dynatrace` (the investigator's tool list names `dynatrace/*`), with a
     token that can only read logs, and a small `DT_GRAIL_QUERY_BUDGET_GB`.
  2. Set `investigation.source: dynatrace-mcp` in `.github/devgent.yml`.

  What the server returns does not pass through the kit's redaction, so the skill keeps those
  queries to counts and a few named fields. This mode has not been tried on a real tenant yet.

[Example 10](docs/examples.md#10-investigating-a-reported-issue) walks through a whole
investigation.

## Gates

| Rule | Local hook | CI |
| --- | --- | --- |
| Source edits need a ticket (setup files are exempt while a person has onboarding open) | `ticket` | `ticket`: the PR adds exactly one ticket folder with its `plan.md`; an old ticket's folder cannot be reused |
| No source edits before plan approval (T1, T2) | `plan-approval`. With `approval.plan: driver`: the latest `agreed plan` entry in `log.md` names the `plan.md` on disk, and files under a `plan_first` tier rule also need the approving review ([Who approves the plan](#who-approves-the-plan)). With `second-person`: asks GitHub for an approving review on a commit whose `plan.md` matches the current one. In [idea mode](#idea-mode): the driver's `agreed idea` entry in `log.md` instead, except for files under a `plan_first` tier rule, which still need the approving review | Branch protection |
| Tier floor from path rules; a tier is never lowered without a human override | `tier-floor`, per file written | `tier-floor`, on the final diff, including deleted files |
| Writes stay inside the one active slice | `slice-paths` | `slice-paths`, per commit, from the `Slice:` trailer |
| Slice size cap | | `slice-size`: net changed production lines per slice, across its commits |
| Decisions carry options and a recommendation and are answered, objections dispositioned, plan complete, every requirement in a scenario, a test and a slice, every scenario naming its class | | `structure`. In idea mode, until the state is `IN_REVIEW` or the pull request is ready: only that the idea plan has its problem, approach and slices with paths |
| The diff was reviewed, the code has not changed since, and no finding is left standing (T1, T2) | | `review`: `review.md` names the reviewed commit and carries a review brief; in the latest round no blocker or major finding is unfixed and no `decide` finding undecided; no more than `review.max_fix_rounds` fix rounds. Checked once the PR is no longer a draft or the state is `IN_REVIEW`; skipped before that. |
| Force push, push to the default branch, merge, approve, deploy, publish, production hosts (the committed ones count even if removed locally), credential files, opening onboarding | `dangerous-action` | Branch protection |
| Role limits per agent | `role`, when the CLI reports the agent | |
| Who the local hook gates | The `ticket`, `plan-approval`, `tier-floor`, `slice-paths`, `role` and onboarding checks, and the refusal to write outside the repository, apply to the kit's seven agents only (named by the CLI, or by `DEVGENT_ROLE` for a top-level session). Copilot's default agent and your own agents may explore and write reports anywhere, not only in the scratch folder; `dangerous-action`, credential files, `.git`, raw logs and human-only `log.md` entries still apply to them | Every gate, whoever wrote the change |
| Audit trail | `.git/devgent/audit.jsonl`: ticket, plan version, role, tool, changed files; never prompts, commands or file content | |

### Overrides

Only a human sets an override. Each names one gate and a reason, and is reviewed in the retrospective.

- **CI**: `./devgent override tier-floor "comment-only migration"`, then commit `log.md`. The gate reports `overridden` instead of failing. This is also how a human lowers a tier below the path floor.
- **One slice**: `./devgent override slice-size:S-03 "generated migration"` (or `slice-paths:S-03`) waives that slice's findings only; the gate still checks every other slice.
- **Local hook**: start the CLI with `DEVGENT_OVERRIDE="plan-approval: approver on leave, agreed in standup" copilot`. The hook lets that gate pass and appends the override to `log.md`.

`dangerous-action` and `role` cannot be overridden. Agents are blocked from reopening an accepted slice and from writing override or slice-accepted entries through their edit tools, `./devgent`, and the obvious shell forms. A determined shell command can still append one, so read `log.md` in the PR diff: every override is visible there.

## Known limits

- **The local hook is a guard rail.** It can be disabled, and it cannot see what a shell command writes, so `sed -i` or a redirect bypasses its path checks. CI and branch protection catch the result.
- **Hook payload.** GitHub does not document the argument names of the CLI's file tools. The hook accepts the common ones and refuses a write whose target it cannot identify. Confirm on your CLI version.
- **Timeouts.** A hook timeout lets the tool call through; a hook crash blocks it.
- **The local hook reads the working tree's settings**, so an uncommitted or branch-only edit to `.github/devgent.yml` changes what it enforces locally: the slice cap, the path patterns, the tier rules. Three things are held to the committed or default-branch value: `production_hosts`, who approves a plan (`approval.plan`) and the `plan_first` rules. The default branch is the local ref (`origin/HEAD`, `origin/main`, `main`), as fresh as your last fetch.
- **CI judges a PR by the base branch's settings**, so a PR cannot relax the rules it is checked against; a settings change takes effect after it merges. The gate code and workflow file still come from the PR, which is why they are T2 paths with code owners.
- **Approval cache.** A plan approval is cached locally for 10 minutes, so a withdrawn approval can take that long to register in the hook.
- **Worktrees start clean.** A new worktree holds only tracked files: untracked `.env` files, IDE settings and build caches are not copied, so the first build in it starts from scratch. `git worktree` needs git 2.17 or newer for the `origin/<ticket-id>` shortcut; `doctor` does not check the git version.
- **Role and model.** The CLI reports the agent only for subagents and never the model, so role limits and the ticket workflow apply only then (or when `DEVGENT_ROLE` names a kit agent), and the audit log's `model` is empty unless `COPILOT_MODEL` is set.
- **The main session is not gated by the workflow.** Copilot's default agent can edit source with no ticket or approved plan; the hook only stops its unsafe actions. Such a change still has to pass every CI gate to merge, so hand ticket work to the kit's agents.
- **Per-agent models.** By GitHub's documentation Copilot CLI honours an agent file's `model:` for subagents too (display names such as `Claude Sonnet 4.5` are accepted), with three exceptions: a `--model` flag wins, a model your plan cannot use falls back to the session's, and when the session model is Auto every subagent inherits the session's model. Not tested by the kit.
- **The ticket page.** Assumptions, Coverage, Slices and Drift report; no gate reads them. A test "exists" when a file named after its class mentions the method name, which a comment also satisfies. Drift compares the plan with its previous `plan_version` on the branch, not with the commit the approver approved, and never lists test files as unplanned. A slice's changed lines are added up per commit, so a fix round that rewrites a line counts it twice, unlike the `slice-size` gate. `structure` matches a scenario's class by keyword and cannot tell whether the class fits the scenario. Assumptions depends on the scout's report keeping its "Assumed" and "Unknown" headings. `--md` carries the ticket page's Coverage as the testing handoff's folded table and none of its other newer parts. **The sanity run.** It proves the service answers the plan's samples on one machine with the other services stubbed, and nothing about a deployed environment. It sends each sample on its own, in the plan's order, against whatever data the service starts with: a scenario that needs an order to exist needs that order in the profile's data, or a `{{variable}}` naming one. It compares the status, the named headers and the body's named fields, and reads nothing else (a published event, a row in the database). `sanity.start` is run as a program with its arguments, not through a shell, so it cannot set an environment variable in front of the command; the hook's blocked commands apply to it. Stopping the service on Windows uses `taskkill`; untested there. The run an agent makes is not recorded, and nothing makes `ready`'s run happen: a no is shown in the pull request as "not tried". **The testing handoff.** Nothing checks that a test sends the plan's sample request or asserts its response: the implementer is told to and the reviewer to look. "Test in code" has the same meaning as "exists" above. A test is "switched off" when a line containing `@Disabled` or `@Ignore` was added to a test file, a comment included; one switched off another way is not seen. Nothing in the handoff says a test ran or passed except the exit checks, and those record the commit they ran on: later commits are not re-run. What the developer states is checked by nobody; the entry names who stated it. The exit check runs the plan's command through the shell as written. The kit refuses to offer the commands it refuses an agent and screens nothing else, so read the command before you say yes. On Windows it runs in `cmd.exe`, where a `./gradlew` line fails; untested there. `structure` accepts a `Manual` row like any other level, so a requirement can pass with no automated test; the ticket page and the pull request name each one. The hook sees an agent's edits to `log.md`, not what a shell command writes there (`sed -i`), as with every entry a person writes; an agent's edit there may not add or remove an HTML comment mark.
- **Agent share.** It counts lines in commits that carry the trailer. The trailer is an instruction to the agents, not a check: an agent that forgets it is undercounted, and a person can add it by hand. `--since` reads up to 500 pull requests merged into the default branch and says so when it stops there; a rebase merge that fast-forwards is undercounted. A renamed file counts as its full length twice.
- **Ticket fetch.** `getJiraIssue` is the read tool of Atlassian's Rovo MCP server, and `atlassian/getJiraIssue` allows that one tool of a server configured under the name `atlassian`. The tool needs the Jira site with every call (`cloudId`): set `tracker.site` (`yourcompany.atlassian.net`). First run against a real server in December 2026; with another server or name, keep `tracker.source: manual`.
- **VS Code.** It reads `.github/hooks/*.json` in Copilot CLI's format. Use a trusted folder, leave `chat.useHooks` on, and set the chat's **Session Target** to **Copilot**: that session runs the same engine as the CLI, with the same tool names and input. The older Local target (to be removed in February 2027) sends other tool names, which the hook also knows (`replace_string_in_file`, `create_file`, `insert_edit_into_file`, `multi_replace_string_in_file`, `apply_patch`, `create_directory`, `run_in_terminal`, `create_and_run_task`), and never reports which agent is calling, so role limits and the ticket workflow do not apply there. Hooks are a preview feature. Untested by the kit.
- **JetBrains.** Hooks are in preview since March 2026 and need the "Editor preview features" policy on Business and Enterprise plans. User reports, not documentation, say that plugin 1.21.1 reads the hook file but does not run it in Copilot-provider sessions, and that the older provider sends the same tool names as VS Code's Local target. Treat JetBrains as unenforced locally until the check below passes.
- **Checking an IDE.** Ask the agent to create a file named `.env.devgent-check`. A refusal starting `[devgent:dangerous-action]` means the hook works (a no-ticket edit is no test: the ticket workflow binds only the kit's agents). If the edit goes through, the hook did not run or did not know the tool: look for the tool's name in `.git/devgent/audit.jsonl` and report it to the kit. **A write tool the hook does not know is let through**, and so is a hook that never ran; CI and branch protection apply whatever the host.
- **`submit`, `approve`, `ready`.** They assume the remote is named `origin` and rewrite the whole pull request description, so text added to it by hand is lost: keep notes in comments. They ask at a terminal and refuse without one. `gh pr create --fill --body-file -` and `gh pr review --approve` have not been run against GitHub by the kit's tests, which stand GitHub in.
- **Not machine-checked:** one plan awaiting approval per driver, that the tests a plan names exist in the diff, and breaking API changes (pass `--breaking-api-change` to `devgent check` in the workflow file, from your own detector).
- **Investigations.** Redaction is by pattern: it misses names, addresses and anything it has no pattern for. The hook keeps agents out of `raw/` by the direct routes only; a repository-wide search may still reach it if the search tool ignores `.git/info/exclude`. Each export is read into memory (300 MB cap per file). The DQL templates follow Dynatrace's documentation but field names vary by tenant. MCP mode is untested.
- **Onboarding.** The onboarder's own write limit relies on the CLI reporting its name, so it holds when the onboarder runs as a subagent; the onboarding window does not rely on it. The window governs the kit's agents: while it is open they may write the setup files, so keep it short and close it with `--done`. The main session may write them at any time, like any file. The onboarder's questions and split proposal are prompts, not checks: review the diff. Untested on a real team repository.
- **The driver's approval.** With `approval.plan: driver` the approval is one line in `log.md`. The hook judges an edit to `log.md` by what the file would say afterwards, so an agent cannot write the line with its edit tools, in one edit or pieced together from several, and `./devgent agree` refuses to run without a terminal. A shell command the hook does not recognise can still append the line or call the kit's code directly, as with overrides and accepted slices: read `log.md` in the pull request diff. Like every local check it binds agents, not a person editing the file, and CI does not check it (CI never checked plan approval: branch protection did, and with this setting nothing requires a second person before the code). The digest covers `plan.md` only, so a disposition changed in `review.md` after the agreement does not cancel it. `./devgent stats` shows `plan agreed` and no `plan approval` phase. Not yet run on a real ticket.
- **Idea mode.** The agreement is one line in `log.md` that the hook keeps agents from writing; like every local check it binds the kit's agents, not a person editing the file. CI does not check that code came after the agreement, and it checks the idea plan only until the state is `IN_REVIEW` or the pull request is ready. The plan-first rules are enforced by the hook alone. The architect's questions, the `adapt` entries and the quality of the true-up are prompts, not checks. Not yet run with real agents.
- **Refining.** The refiner's questions, its restating and its verdict are prompts, not checks: read the refinement before you paste it. Its write limit relies on the CLI reporting its name, like the scout's. It reads only the story itself, not its comments or linked issues. Untested on a real story.
- **Presets and additions.** A preset rewrites two kinds of line in `.github/devgent.yml` (`approval.plan` and the rules' `plan_first`) by pattern, then checks that the file still parses and matches the preset; a file laid out very differently from the kit's is refused, not guessed at. An addition is prompt text: nothing checks that an agent follows it, and the line saying additions never relax a rule is itself a prompt. The hook stops the kit's agents from running `additions` and `preset <name>`; editing the additions folder is held only by its tier rule, which a repository installed before the folder existed has to add. The stack-specific parts (the Spring skills, the Gradle and Java path patterns) are not adaptable yet: see `BACKLOG.md`. Untested on a real team repository.
- **Routes and guidance.** The route is the scout's suggestion from one triage, read from a `Route:` line that an older scout file does not write; nothing checks it was a good one, and `go` only offers it for a ticket that has no folder yet. The guidance level is a sentence in the prompt: how closely an agent follows it is not checked, and it reaches only sessions `./devgent go` starts. `brief` asks an agent to batch its questions, which the refiner's own file otherwise asks one at a time; the sentence says the driver's choice holds for asking and reporting, and for nothing else. Not yet run with real agents.
- **References.** How an agent uses a reference is a prompt, not a check: nothing verifies that a cited spec says what the plan claims, or that the reviewer compared the diff with it. The kind is what you said it is, and is guessed from the file name only for common spec formats. Nothing tells you a spec has gone stale: the list has the date it was added. The hook stops agents from running `add`, not from writing into the scratch folder, so read `./devgent add` if the list matters. A related ticket is fetched only by the scout and the refiner, which have the tracker's read tool. Not yet run with real agents.
- **Notes.** How an agent uses `notes-<id>.md` is a prompt, not a check: nothing verifies that a point from the notes was confirmed before it was recorded. Read the `Answered by` column and the plan's citations. Only text is read: export a recording or a slide to text first.
- **Replaying past tickets.** `eval/devgent-eval` is a baseline: one run per case, a model as judge that has not been checked against human grading, and nobody answering the agents' questions. Its default agent command has not been run against a real Copilot CLI. See [eval/README.md](eval/README.md).
- **Not built:** dynamic workflows, telemetry export, billed token or cost metrics, calibration exercises.

## Working on the kit

```bash
PYTHONPATH=.github/hooks python3 -m unittest discover -s .github/hooks/tests
PYTHONPATH=eval python3 -m unittest discover -s eval/tests     # the replay harness
./devgent update --source /path/to/devgent     # from a service repository, to try a change before pushing it
```

The tests stay in this repository; they are not installed into service repositories. Record each
change in [CHANGELOG.md](CHANGELOG.md), with any setting a service repository has to add. A
release is a git tag (`v1.2.0`); service repositories pin one with `./devgent update --ref`.

**To discuss: does the kit repository follow its own workflow?** This repository carries the kit's
`.github/devgent.yml`, hook and `gates` workflow, so by its own rules every change to the hooks is a
T2 ticket with an approved plan before code. The worktree support was built directly on a branch
instead, by the maintainer's decision, because the kit has no service code and the people changing
it are the people who would approve it. Decide one of: (a) the kit repository is exempt and this
section says so; (b) it follows the workflow with the maintainer as both driver and approver, and
`CODEOWNERS` names them; (c) it follows the workflow in full with a second approver. Until then, a
PR here without a ticket folder fails the `gates` check and is merged by a human who knows why.
