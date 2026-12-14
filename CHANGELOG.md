# Changelog

What each version of the kit changes for a service repository. A release is a git tag;
`./devgent update --ref <tag>` installs one and stays on it. "Settings" says whether
`.github/devgent.yml` needs a change: a key the file leaves out takes the kit's default, so an
update never requires one unless this file says so.

## Unreleased

Settings: with `tracker.source: atlassian-mcp`, set the new `tracker.site`. The driver now
approves plans unless the file says otherwise: to keep a second person's approval on the draft
pull request, add `approval:` with `plan: second-person` (see "Who approves the plan" below).
If you add `.github/agent-additions/`, add `.github/agent-additions/**` to the patterns of your
`workflow-gates` tier rule. Otherwise none required. A plan already in flight must name a class on every scenario row to pass `structure`:
add a `Class` column to its scenario table (see "The ticket page" below).

### The architect writes the missing samples

- New command `./devgent samples`: starts the architect on the endpoint scenarios that have no
  sample request and response and has it write them into `plan.md`; `--print` shows the task.
  For a plan written before samples existed. Once slices are built, the architect is told to
  take each response from what the scenario asks and not from what the code answers, and to
  name the differences. The plan changes, so its approval comes again.
- `./devgent status` says how many scenarios have a sample.

### A sanity run before the pull request

Settings: to let the kit start the service, set the new `sanity.start` (see below). Without it
`./devgent sanity` uses a service you started yourself. Otherwise none required.

- New command `./devgent sanity [SC-01 ...]`: sends each scenario's sample request from the
  plan to the service running on this machine and compares the answer with the sample response
  (the status, the headers named, every field the body names). The kit makes the comparison, so
  the result is the same whoever runs it. `--var name=value` or `DEVGENT_SANITY_<NAME>` fills a
  `{{name}}` in a sample; `"<any>"` in an expected body matches any value.
- New settings `sanity.start`, `sanity.base_url`, `sanity.ready_path` and `sanity.timeout`. With
  `start` set, the kit starts the service (a profile with the other services stubbed), waits
  for it, sends the samples and stops it. `base_url` must be localhost.
- The implementer is told to run it on the scenarios a slice delivers and to fix what fails.
  `./devgent ready` offers to run it in front of the driver, records each scenario's result
  with the commit, and after a failure asks whether to go on. `./devgent sanity --record` does
  the same by hand; agents cannot record a run or write its entries.
- The testing handoff shows the recorded run per scenario: passed, failed with what differed,
  or not tried.
- No gate reads it.

### Work outside the flow starts directly

- `AGENTS.md`: the section "Before doing anything" is now "Before ticket work" and opens by
  saying who it binds: the kit's agents and any change meant for a pull request. A session
  answering a question or writing a report no longer runs `./devgent status` first.
- `./devgent status` on a branch with no ticket adds one line: work nobody will commit needs
  no ticket.

### A testing handoff for QE

- The pull request description (`./devgent view --md`, which `submit` and `ready` write) now
  carries a "Testing handoff" in the order QE needs it: what the developer states; what the
  plan leaves to a person; the test files the branch deleted or switched tests off in
  (`@Disabled`, `@Ignore`), with the changed files under a tier rule; the test runs the
  developer saw; and, folded away, each requirement and scenario with its named test and
  whether it is in the code. A T0 ticket carries the developer's part and the diff's.
- New command `./devgent handoff`: at a terminal it asks four questions (what was not tested
  and why, where it could break, how to exercise it, what was checked by hand); Enter keeps an
  answer. `./devgent handoff <field> "<text>"` records one (`not-tested`, `risk`, `exercise`,
  `verified`). Each is an entry in `log.md` with the driver's name; a field nobody stated
  shows as "not stated". `./devgent status` reminds the driver once every slice is accepted,
  and `ready` (for T0, `submit`) offers the questions before it writes the pull request.
- At a terminal, `./devgent slice accept S-01` now asks whether to run the slice's exit check
  (the command between backticks on its `Exit check` line). Enter skips it. On a yes it runs
  in your shell and `log.md` records passed or failed with the commit; after a failure it asks
  whether to accept anyway. A command the hook refuses an agent is not offered. Before it
  asks, `accept` names any test file the slice's commits deleted or switched tests off in.
- New test level `Manual` for a scenario no automated test can cover (P-22): the Test cell
  says what a person checks and why no test can. The ticket page marks the row QE instead of
  looking for a test file. New optional plan section `## Left for QE` for exploratory
  charters, shown to QE as written. The plan template, the architect, the reviewer's plan
  challenge and the `spring-boot-testing` skill describe both. A plan in flight needs no change.
- For an endpoint, the plan now carries one sample request and response per scenario, under
  `### SC-01` in "Scenarios and API contract", and for a downstream scenario what the other
  service answers. The handoff shows them to QE, folded, and names the scenarios without one.
  The implementer is told to send that request and assert that response in the scenario's
  test, and to stub the other service over HTTP (WireMock where the repository has it; the
  `spring-boot-testing` skill, "An endpoint's scenarios"); the reviewer checks both. The plan
  template used to ask for examples as free text. A plan in flight needs no change.
- Once every slice is accepted, the testing handoff leads the pull request description.
- The hook blocks `./devgent handoff` for agents and refuses an agent's edit to `log.md` that
  would add, change or remove a handoff or exit-check entry, or an HTML comment mark.
- The slices table in the description heads the report column "Implementer's report", since an
  agent wrote it.
- No gate reads any of this, and `structure` is unchanged: it accepted a `Manual` row before.

### Fixes

- On Windows, `./devgent go`, `status` and `check` crashed with `UnicodeDecodeError` and
  `'NoneType' object has no attribute 'strip'` when a diff held a character outside the
  console's code page. The kit now reads the output of `git` and `gh` as UTF-8 everywhere, and
  a byte that is not UTF-8 no longer stops it.
- When the kit's own files are in a ticket's diff, as after a `./devgent update` committed on
  the ticket branch, `tier-floor` now says so and says how to clear it: update the kit on the
  base branch and merge that in.

### Knowing what comes next in `./devgent go`

- The task `go` hands the architect or the reviewer for an incomplete plan now names what
  `./devgent status` says is missing. They have no shell, so an architect started on a plan
  that looked complete used to report "already written" and stop.
- Before it starts an agent, `go` says to leave the session (`/exit`) when the agent is done,
  and that it then carries on. When a session ends with its step still open, `go` says so.
- `./devgent status` and `./devgent next` say how to start the agent whose turn it is: `go`, or
  the prompt to type in a new session.
- With `approval.plan: driver`, `go` lists the decisions, open questions and plan objections
  that wait for the driver and offers a session with the architect on them: one at a time, with
  its recommendation, and it writes down what the driver confirms. A no asks for them at the
  terminal as before. The agreement itself is still the driver's typed yes.

### Keeping the ticket folder out of git

- New setting `record.commit` (default `true`: nothing changes). With `false`, a ticket's folder
  is never committed: `./devgent start` lists it in `.git/info/exclude`, `start`, `agree`,
  `submit` and `ready` commit nothing from it, and `./devgent check`, `submit` and `ready` run
  the gates on the files on disk. `./devgent status` says so, and the agents are told not to
  commit the folder.
- **Gate change:** with `record.commit: false` on the default branch, the CI `gates` check has
  no plan to read and passes with one skipped row. The local hook and the local gates still
  apply; on GitHub the pull request's own review is the only check.
- It needs `approval.plan: driver`; `second-person` with `record.commit: false` is refused as a
  settings error. A file under a `plan_first` rule cannot be built in that mode until the rule
  says `plan_first: false`.

### Who approves the plan

- New setting `approval.plan`: `driver` or `second-person`. With `driver`, the driver approves a
  T1 or T2 plan with `./devgent agree`: it asks for each open decision and plan objection,
  records `agreed plan by <name> [plan v<n> <digest>]` in `log.md` and commits the ticket
  folder. Nothing goes to GitHub before the code, `./devgent go` asks for the agreement where
  it used to stop for the approver, and `./devgent ready` opens the pull request if the branch
  has none. The plan challenge, the slice-by-slice acceptance, the diff review and the CI gates
  are unchanged. For small teams and for trying the kit out, where waiting for a second person
  on every plan costs more than it finds.
- **Gate change:** with `approval.plan: driver` the hook's `plan-approval` check accepts the
  driver's agreement in place of the GitHub approving review, as long as `plan.md` has not
  changed since (a digest of the file is in the entry). Files under a `plan_first` tier rule
  (`ci-and-deployment` and `workflow-gates` by default) still need the approving review;
  `./devgent agree` and `./devgent status` name the slices that reach such files. The hook
  refuses an agent's edit that would leave the entry in `log.md` and blocks `./devgent agree`,
  which also refuses to run without a terminal. A shell command the hook does not recognise
  can still write the entry, as with overrides: see the README's known limits.
- **Gate change, every ticket:** the hook judges an edit to `log.md` by what the file would
  say afterwards. An override, slice-accepted or agreed entry that the file does not hold yet
  is refused however the edit spells it, so one put together from two harmless edits no
  longer passes. The earlier check on the words in the call stays.
- **Gate change, every ticket:** `./devgent start` commits the ticket folder it creates
  (`<id>: ticket started, tier T1`). The hook and CI already refused a `plan.md` that declares
  a lower tier than an earlier commit did; with nothing committed until the plan was sent, a
  plan edited down to T0 before that opened source edits with no approval.
- **Gate change:** the hook and the driver's commands never read `approval.plan` or the
  `plan_first` rules looser than the default branch has them. Switching a repository to
  `driver`, or setting `plan_first: false`, counts once that change is merged; on a ticket's
  branch it changes nothing, and `./devgent status` says so. A stricter value counts at once.
- The onboarder asks who approves a plan and names the matching preset; it never chooses.
  `doctor` no longer says the plan-approval gate needs `gh`, which is true only for a second
  person's approval. The `CODEOWNERS` template lists `.github/agent-additions/`.
- Docs: `docs/examples.md` shows the driver's route beside the second person's and adds the
  new refusals to "When a gate says no"; the README's stats, idea mode and update sections and
  `eval/README.md` say what changes where the driver approves. The overview, idea mode and
  who-does-what diagrams show both approvers.
- `./devgent agree` asks `Agree to ...? [y/N]` every time, in idea mode too, and needs a
  terminal: it used to record the idea agreement as soon as it was run.
- A settings file without the key takes `driver`, as the kit's own settings file does, which a
  new install copies. A repository installed before the key existed therefore stops needing a
  draft pull request and an approving review before the code when it updates. To keep a second
  person's approval, add `plan: second-person` or run `./devgent preset reviewed`.
- `./devgent stats` times planning up to the first agreement and shows it as `plan agreed`; a
  revised plan agreed again later does not move it.
- The replay harness (`eval/`) approves as whoever the case repository's settings name: it
  writes the driver's agreement where `approval.plan` is `driver`.

### Making it yours

- New: `./devgent preset [solo|small-team|reviewed]` shows the presets and the one the settings
  match, or writes one into `.github/devgent.yml`: who approves a plan (`approval.plan`) and
  whether CI, deployment and the kit's own files still need a second person (`plan_first` on
  those rules). Every other setting and comment is kept. `./devgent install <repo> --preset
  <name>` writes it on a first install; without it a new install is `small-team`.
- New: `.github/agent-additions/<agent>.md` holds what a team adds to a kit agent.
  `./devgent additions`, install and update write it into the agent file as a last section
  between markers, so it survives updates and the agent file still counts as unchanged.
  `doctor` warns when the two differ, when a file names no kit agent, and when one is over
  4,000 characters (it is then not written).
- The kit's `workflow-gates` tier rule covers `.github/agent-additions/**`.
- The hook blocks agents from `./devgent additions` and `./devgent preset <name>`.

### One way in, for any driver

- The scout's report carries a `Route:` line: `ticket`, `refine`, `idea` or `investigate`, with
  a few words on why. `./devgent go <id>` offers it before the ticket is started: refining
  starts the refiner first, idea starts the ticket in idea mode, investigate names
  `./devgent investigate`. Each is a yes or no of the driver's; a report without the line is a
  normal ticket, as before.
- New: `./devgent guide brief|full|off` sets how much the agents `go` starts explain and how
  they ask, for the driver alone. `brief`: only what the driver alone can answer, the rest in
  one list with a recommended answer each, a short report. `full`: why each question matters,
  and what happened and the next command at every stop. It is kept in `.git`, never committed
  (`DEVGENT_GUIDE` sets it for one shell), `./devgent status` shows it, and it is one sentence
  in the agent's task: no gate reads it. Agents cannot set it.
- `./devgent go` shows what a slice's commits changed (files and line counts) before it asks
  `Accept S-01 and go on? [y/N/d]`; `d` shows the whole diff and asks again.

### References

- New: `./devgent add <file> --as spec|ticket|design|note` hands a ticket's agents what the
  driver has beside the ticket: an API spec of a service the change depends on, a related
  ticket, design thoughts, notes. Each goes into `<scratch>/refs-<ticket-id>/` and is listed in
  `index.md` there with its kind, source, date and the driver's note. `-` reads pasted text,
  a bare ticket id lists a related ticket for the scout or the refiner to fetch, `-t` names a
  ticket that is not started yet, `--remove` takes one away, and with nothing to add it lists
  them. Text only, up to 2 MB; never committed.
- New skill `ticket-references`: how far each kind is trusted and how it is cited. A spec is
  the contract for what it states, so a supplied spec turns an unknown contract into cited
  evidence; what it leaves out stays an open question, and a disagreement with the code is
  asked. A design is one approach to weigh; a related ticket is context; a note is a lead. The
  scout, refiner, architect, implementer and reviewer name the skill, and the reviewer checks
  the plan and the diff against each cited spec.
- `./devgent start` copies the references into the new worktree, `./devgent status` counts
  them, and `./devgent go` names the list in each agent's task.
- The hook blocks agents from `./devgent add`.
- `notes-<ticket-id>.md` works as before.

### Ticket fetch

- New setting `tracker.site`: your Jira site (`yourcompany.atlassian.net`) or its cloud id. The
  Atlassian MCP server's `getJiraIssue` needs it as `cloudId`; without it the scout guessed (it
  tried the GitHub organisation's name) and the fetch failed. The scout and the refiner pass it,
  and ask the driver instead of guessing when it is empty. `doctor` warns when
  `tracker.source` is `atlassian-mcp` and `tracker.site` is empty.

### Fixes

- `./devgent go` starts the agent on Windows when the CLI is an npm shim (`copilot.cmd`). It
  failed with "cannot start `copilot` (FileNotFoundError)" because Windows starts only an `.exe`
  from a bare name; the program is now looked up on `PATH` the way a shell does.
- `./devgent go` on a ticket started without the scout's report (`start --paths` or `--tier`)
  starts the scout first, puts the report it saves under `## Triage`, and carries on with the
  architect. It used to start the architect, which could only ask for the report.

### Idea mode

- New: `./devgent start <id> --idea` starts a ticket whose details are found while building. The
  architect works out an approach with the driver and writes an idea plan (problem and outcome,
  approach, first slices, what is left open); the driver's `./devgent agree` stands in for the
  plan approval while the slices are built; the plan may change between slices (`adapt` entries
  in `log.md`); and once every slice is accepted the architect trues the file up into the full
  plan, which is challenged and approved on GitHub before review. Slices are still built one at
  a time and each is read and accepted by a person.
- **Gate change:** for a plan with `mode: idea`, the hook's `plan-approval` check accepts the
  agreement entry in place of a GitHub approval, and CI's `structure` gate checks only the idea
  plan until the state is `IN_REVIEW` or the pull request is ready. Tickets without `mode: idea`
  are judged as before.
- New tier-rule key `plan_first`: the rule's files are not built in idea mode and need the full
  plan approved first. Without the key, the rules named `ci-and-deployment` and `workflow-gates`
  take true and every other rule false, so an existing settings file needs no change.
- `./devgent agree` is human-only: the hook refuses it to agents, and refuses an agent edit of
  `log.md` that contains `agreed idea`.
- `./devgent status` shows the mode and who agreed. `./devgent stats` marks idea tickets, times
  their planning to the agreement and counts `adapt` entries; the CSV gains `mode` and
  `adaptations` columns at the end.
- New template `docs/agent-work/_templates/idea.md`.

### Notes the driver already has

- New convention: `notes-<id>.md` in the scratch folder holds what the driver brings from a
  meeting, a chat or their own thinking. The refiner, the scout and the architect (idea mode
  included) read it when it is there, and take pasted notes or a named file the same way. Notes
  are leads: a point an agent uses is shown to the driver as a statement to confirm, with where
  it came from, before it is recorded; a contradiction with the story or the code is a question.
  Raw notes are never copied into the ticket folder. Prompts only: no gate reads the file.
- The refiner saves pasted notes as `notes-<id>.md`, records `Notes read:` in the refinement and
  the source of an answer under `Answered by`.
- The architect reads `refinement-<id>.md` too, so an idea ticket picks up a refinement done
  earlier; before, only the scout read it.
- `./devgent start` copies `notes-<id>.md` and `refinement-<id>.md` from the scratch folder of
  the checkout it runs in into the new worktree's, and says so. A file already there is kept.

### Refining a story before the ticket

- New agent `refiner` and skill `story-readiness`: check a story against a definition of ready
  before any planning or code, with no ticket folder. The agent asks the driver one guided
  question at a time, restates each answer as a statement the driver confirms, parks what nobody
  present can answer as an open question with who can answer it, and saves the refined story, a
  verdict and a draft for the tracker as `refinement-<id>.md` in the scratch folder. The verdict
  is advice; no gate reads it. The agent never writes to the tracker.
- New template `docs/agent-work/_templates/definition-of-ready.md`, the kit's default list. A
  team's own list is `docs/definition-of-ready.md`; the onboarder asks about it.
- The scout reads a refinement file when one exists and carries its open questions into the
  triage report.
- Stories that wait on another team's API: the architect plans what this service can finish now
  behind a feature flag that stays off (its own interface, a stub, a flag-off scenario) and
  leaves the real client and enabling the flag to a follow-up ticket. The plan template gains a
  conditional `## External dependencies` section (provider, contract status, source and date,
  feature flag, what waits). No gate reads it.
- Settings: `models.refiner` is a new optional key.

### The CLI starts the agents

- New: `./devgent go` carries a ticket forward until a person is needed. It runs each mechanical
  step, starts the agent whose turn it is (scout, architect, reviewer, implementer) in its own
  session in the ticket's worktree with `DEVGENT_ROLE` set, and asks before accepting each slice.
  `--print` shows the agent command without running it. The hook blocks agents from `go`.
- The scout saves its report as `triage-<ticket-id>.md` in the scratch folder, with a `Files
  likely to change` list. `./devgent start <id>` then needs no `--paths` or `--tier`: it reads
  both from the report, raises the tier to the path floor if the scout read it too low, and puts
  the report under `## Triage` in the plan. `./devgent go <id>` asks before it starts the ticket
  from the report and carries on with the architect. **Role change:** the scout gains the `edit`
  tool for this one file. The hook refuses it any other write when it knows the session is the
  scout's (a subagent, or one `go` started); a scout started by hand as the main session is held
  only by its instructions.
- A plan mismatch is part of the flow `status`, `next` and `go` know: they point to `./devgent
  state PLANNING "mismatch S-nn"` when the implementer logged one, start the architect on the
  revision, and set `IMPLEMENTING` again once the new version is approved.
- New setting `launch.command` (default `copilot --agent {agent} -i {prompt}`): how `go` starts
  a session. Not yet run against a real Copilot CLI; check it with `./devgent go --print`.

### A command line you can find your way in

- `./devgent` alone shows where you are and every command grouped by task; `./devgent help
  <command>` and `<command> --help` show a command's options with examples; a mistyped command
  suggests the ones it resembles; `./devgent completion` prints bash completion.
- New: `./devgent tickets` lists every ticket checked out in a worktree, and every ticket command
  takes `-t <ticket-id>` to act on one from any folder of the repository.
- New: `./devgent stats` times a ticket phase by phase (planning, plan approval, implementing,
  review, diff approval), the turnaround from start to a ready pull request, and how long slices
  waited to be read; `--all` and `--since <date>` cover every ticket, with the driver and
  medians, and `--csv` prints them for a spreadsheet. When the first slice starts, the CLI asks
  GitHub when the pull request was opened and approved and writes both into `log.md`, so plan
  approval is timed however the approval was given. `./devgent state APPROVED` does the same
  for the diff approval and for a pull request marked ready in the GitHub UI.
- The hook's block on human-only commands now holds for an option before the action (`slice -t
  ABC-1 accept`), a quoted subcommand and `python -m devgent.__main__`; the CLI no longer accepts
  abbreviated options.
- **Log format:** entries the commands write now carry the time, `- 2026-12-02T14:05Z slice S-01
  started`; an entry with the date alone still parses. `start`, the first `submit` and `ready`
  add an entry each (`ticket started ... by <driver>`, `ticket sent`, `ticket ready`), and the first
  slice start adds `plan approved by <reviewer>`; `stats` reads them.
  Tickets in flight keep working once their branch carries the updated kit (merge the default
  branch in): the hook and CI of a branch still on the older kit do not read entries with a time.
  Their earlier phases show as `~` or `-`.

### One command per handoff

Fewer steps between a ticket and its pull request. Every older command still works, and
approving on GitHub by hand is unchanged.

- New: `./devgent next` runs the driver's mechanical step that is due (`submit`, starting the
  next slice, `ready`), or says whose turn it is and the prompt for the agent.
- New: `./devgent submit` commits the ticket folder, runs the gates, pushes and opens the pull
  request (a draft for T1 and T2) with the ticket's summary as its description.
- New: `./devgent approve` is the approver's step in one command: it asks for each open answer
  and disposition, commits, pushes and submits the approving review. `./devgent dispose O-01
  accepted|rejected|deferred [reason or owner]` writes one disposition, as `answer` writes one
  answer.
- New: `./devgent ready` runs the gates as CI does for a ready pull request, pushes, refreshes
  the description and marks the pull request ready. Failing gates are shown and named in the
  question, and do not stop it: CI stays the judge.
- These four list what they are about to send to GitHub and wait for a yes at a terminal; the
  local commit of the ticket folder needs no question. The hook blocks agents from `next`,
  `submit`, `approve`, `ready` and `dispose`.
- `./devgent start <id> --paths <files>` takes the tier from the path floor for the files the
  scout listed; `--tier` is now optional and is raised to the floor when it is below it. Joining
  a ticket that already exists needs neither.
- **Behaviour change:** accepting the last slice sets the state to `IN_REVIEW`, so the `review`
  gate starts to apply then instead of when the driver set the state by hand.
- `./devgent status` no longer calls a plan "not ready for approval" because the approver's
  answers or dispositions are open: it points to `submit`. The `gh pr create` hint it printed
  is gone; `submit` adds the `pr.labels`.

### The ticket page

- `./devgent view` replaces the requirement-to-test drawing with two views. **Behaviour** shows
  each requirement as a rule with the scenarios that are its examples, the plan's `Today:` and
  `After:` paragraphs side by side, and which examples wait on an unanswered decision.
  **Coverage** shows each scenario against the test levels with the named test in its cell,
  whether that test exists in the tree yet, the slice that delivers it, and every scenario
  nothing tests. The page opens with links to its parts.
- The page gains **Assumptions**: what the scout assumed or did not know (read from the report
  under `## Triage`), change-map locations marked tentative and open questions, in one list of
  what the plan takes as true without proof.
- **Slices** is now a card per slice in reading order: the scenarios it delivers, their tests,
  its commits, the files they changed with tests first, the report and the review findings on
  those files. The change map under the cards says which slice has changed each file.
- The page gains **Drift**: changed files the change map does not list, planned files no commit
  changed though their slice is accepted, commits that name no slice, what the plan's latest
  version added, changed or removed against the one before, and overrides. It reports; no gate
  reads it.
- New: `./devgent view --business` writes the page for a product owner or business analyst, who
  have no GitHub access: behaviour, decisions and open questions in one file with no script and
  nothing loaded from the network, stamped with the plan version and commit. Attach it to the
  tracker ticket. Their answer comes back through a person, who records it with its source.
- The plan template's scenario table gains a `Class` column, and a class that cannot occur gets
  a `- Not applicable: <class>, <reason>` line under the table. The page then shows which
  classes have an example, which are ruled out, and which nobody mentioned.
- **Gate change:** `structure` fails a scenario row that names no class. The classes are happy
  path, validation, authorization, unknown resource, downstream and duplicate; `other: <what>`
  is for a row none of them describes. CI does not check that every class has a row or a
  `Not applicable` line: the reviewer's plan challenge does, from the code, and raises the
  missing ones as one objection for the approver to disposition.

### Replaying past tickets

- `eval/devgent-eval` replays merged pull requests through the kit's agents and compares the
  result with what was merged: `init`, `add <KEY> --pr <number>`, `validate`, `run [KEY ...]`,
  `report`. Each case is the service repository at the commit before the pull request, today's kit
  installed over it, and the ticket text; the harness runs the driver's commands, takes each
  decision's recommendation, accepts plan objections and approves the plan, and records each of
  those. The report has, per case: how the flow ended, the service's tests and the pull request's
  own tests on the agent's change, a model's grading of both diffs against the ticket's acceptance
  criteria, the files both changed, and what a person would have been asked. Nothing is pushed:
  the case repository has no remote and `gh` is stubbed. It lives in the kit repository only and
  is not installed. See [eval/README.md](eval/README.md).

### Gates

- The local hook holds only the kit's six agents to the ticket workflow (`ticket`,
  `plan-approval`, `tier-floor`, `slice-paths`, `role`, the onboarding window, no writes outside
  the repository). Copilot's default agent and a repository's own agents can explore, analyse and
  write reports or HTML pages without a ticket, anywhere, not only in the scratch folder. The
  safety checks still apply to every agent: human-only commands, production hosts, credential
  files (now also outside the repository), `.git`, raw logs and human-only `log.md` entries. CI
  gates every pull request as before. A top-level kit agent is recognised through `DEVGENT_ROLE`.
- Checking an IDE now uses a credential-file write (`.env.devgent-check`), since a no-ticket edit
  by the default agent is no longer refused.
- The hook no longer treats an agent named `explore` (Copilot's built-in explorer) as the scout.

### Install

- The install manifest is now `.github/hooks/devgent/MANIFEST`, without the `.json` extension.
  Copilot reads every JSON file under `.github/hooks/` as a hook configuration and reported the
  manifest as an invalid one ("Invalid hook config version", "hooks must be an object").
  `./devgent update` moves an existing `MANIFEST.json`; commit the rename with the update.

## v0.1.0 (2026-12-01)

The first tagged release. Pin it with `./devgent update --ref v0.1.0`.

Settings: none required. `review.max_fix_rounds` is now enforced (it was guidance), and a plan
already in flight must name every requirement on a slice's `Covers` line to pass `structure`.

### Measuring, labels, models and ticket source

- New: `./devgent share` reports how much of the changed production and test code came from
  commits an agent wrote. Agents end their commits with the trailer in `ai_share.trailer`
  (default `AI-Codegen: true`), plus the optional second line in `ai_share.source_trailer`, where `{agent}` becomes the
  name of the agent that wrote the commit;
  `./devgent status` prints them. `--since <date>` counts every pull
  request merged since then, from the pull requests' own commits, so it works with squash merges.
  The `gates` job adds the table to each pull request's summary.
- New setting `pr.labels`: `status` adds the labels to the `gh pr create` command it suggests and
  `doctor` checks that they exist.
- New setting `models` and `./devgent models`: a model per agent, written into the agent files'
  front matter and kept across updates. Agents cannot run it.
- New setting `tracker`: with `source: atlassian-mcp` the scout fetches the ticket itself through
  the Atlassian MCP server, read-only, including `tracker.acceptance_field`.
- New setting `slice.test_paths` (default `**/src/test/**`). **Behaviour change:** test code no
  longer sets a tier floor, so a ticket that only adds or changes tests can be T0 in any
  package. Deleting a test file still takes the tier of its path (CI checks it); renaming or
  moving one counts as deleting it. To keep
  the old behaviour set `test_paths: []`. A path that is also under `production_paths` stays
  production code.
- `spring-boot-testing` skill: a "Red first" section. A test for new behaviour must fail before
  the code exists; a test pinning existing behaviour must pass on the unchanged code. The
  implementer runs a class's existing tests before changing it.
- The reviewer's correctness pass checks that new code is reachable.
- The hook recognises the file and terminal tools of VS Code and JetBrains agents, and checks
  the command and arguments of a task they create, which
  read the same `.github/hooks/devgent.json`, and answers a host that sends snake_case input in
  the nested form it expects. In VS Code set the session target to Copilot. Untested on both;
  the README's known limits say what is documented, what is reported and how to check.
- New setting `scratch.dir` (default `.scratch`): agents may write notes and reports there with no
  ticket, and the kit keeps the folder out of git. It must be one hidden top-level folder.
- `AGENTS.md`: a rule to search narrow first, and where scratch files go.
- New: `./devgent context` prints how much instruction text every request carries, per agent,
  and `--base <ref>` compares it with another commit. Use it before and after splitting a large
  conventions file or pruning prompts.
- `spring-boot-testing` skill: a "What to read for one class" section (the class, its
  collaborators' signatures, one existing test as the pattern). The implementer's slice report
  names the pattern test and the number of files read.
- Smaller context: the `log.md` template's comment lists only the lines written by hand, and the
  `log-investigation` and `repo-onboarding` skill descriptions are shorter.
- Settings: none required. To use them, copy the `ai_share`, `pr`, `models`, `tracker` and
  `scratch` sections and `slice.test_paths` from the kit's `.github/devgent.yml`. `copilot-instructions.md` has a new line on the
  AI trailer under `## Commits`; that file is yours, so copy it in.
- Docs: README sections on the agent share and on models and context cost; use case 12 in
  `docs/examples.md` (tests for existing code as a T0 ticket).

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
