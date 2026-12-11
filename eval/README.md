# Replaying past tickets

`devgent-eval` answers one question before a team adopts the kit, and again after each change to
it: given tickets we already finished, how close do the agents get on their own?

It takes merged pull requests that each have a ticket. For each one it rebuilds the service
repository as it was before the pull request, installs today's kit over it, gives the agents the
ticket and nothing else, and runs the whole ticket flow with nobody at the keyboard. Then it
compares what the agents left with what was merged and writes one HTML page.

It is a baseline, not a benchmark: one run per case, a model as judge, and no person answering
questions. Use it to see where the agents stand and where they fail, and expect a difference of a
case or two between runs to be noise.

This folder is not installed into service repositories. It needs Python 3.8+, git, the agent CLI
(Copilot CLI by default), and `gh` only for `add --pr`. Linux and macOS; not tried on Windows.

## Set up once per team

An eval set is a folder your team owns, outside the kit, ideally its own private repository: it
holds ticket text.

```bash
/path/to/devgent/eval/devgent-eval init ~/orders-evalset
cd ~/orders-evalset
```

Edit `eval.json`:

| Key | What to put there |
| --- | --- |
| `repo` | A local clone of the service repository that has the pull requests' commits |
| `test_cmd` | Builds and tests the service from its root, e.g. `./gradlew test`. Empty: tests are not run |
| `agent_cmd` | How one unattended agent session starts; `{prompt}` becomes the prompt. Default: `copilot -p {prompt} --allow-all-tools` |
| `judge_cmd` | How the judge starts. Empty: the same as `agent_cmd`. A different model family from the implementer's is better |
| `test_paths` | Which changed files are tests (default `**/src/test/**`) |
| `overlay` | A folder of files laid over the installed kit (default `overlay/`), see below |
| `session_timeout_min`, `case_timeout_min`, `test_timeout_min`, `max_sessions` | Limits per session and per case |
| `fix_rounds` | Review rounds in which `fix` findings go back to the implementer (default 1) |
| `jira` | `base_url` and `acceptance_field`, only so `add` can read a ticket |

**The overlay.** The old commit usually predates the kit, so installing gives it the kit's
default `.github/devgent.yml` and an unfilled conventions file. Copy your repository's current
`.github/devgent.yml`, `.github/copilot-instructions.md`, and any skills or instructions of your
own into `overlay/` at the same paths. The agents then work with the settings your team uses today.

## Add cases

Pick 10 to 20 merged pull requests: one ticket each, small to medium, with tests, no large
migrations or dependency bumps. Prefer ones whose tests work through the HTTP layer; a unit test
that names a class only the merged code has cannot run against the agent's version.

```bash
devgent-eval add ORD-142 --pr 318              # asks gh for the merge commit
devgent-eval add ORD-150 --merged 4f2a9c1      # or name the merge or squash commit
devgent-eval add ORD-160 --base 77be012        # a ticket with no merged work: run and reported, not compared
```

Each case is `cases/<KEY>/case.json` (base and merged commit) and `cases/<KEY>/ticket.md`, the
ticket as the agents see it. With `jira.base_url` set and `JIRA_TOKEN` in the environment
(`JIRA_USER` too for Jira Cloud), `add` writes the summary, description and acceptance field for
you, without comments. Otherwise paste the ticket yourself, or pass `--ticket-file`.

Read every `ticket.md` before running. It should be the ticket as it was when work began: remove
anything added later, links to the pull request, and comments that discuss the fix.

The base is the commit before the merge commit, which is right for merge commits and squash
merges. For a pull request rebase-merged as several commits, pass `--base` yourself.

```bash
devgent-eval validate            # the test command on each merged commit
```

A case whose merged commit fails `test_cmd` here (an expired dependency, a service the tests
need) would fail for any change: fix the command or drop the case.

## Run

```bash
devgent-eval run                 # every case
devgent-eval run ORD-142         # one ticket, or several
devgent-eval run --no-judge --no-tests ORD-142   # only the flow
devgent-eval report --summary    # the latest run again, without ticket text, diffs and plans
```

Cases run one after another. Results go to `runs/<run-id>/`, and `report.html` there is rewritten
after every case. `--run-id <name>` names the run; running more cases with the same name adds to
it. `--kit <path>` installs another kit checkout, which is how a changed prompt or skill is tried
on the same cases.

## What a run does

| Step in the kit's flow | In a replay |
| --- | --- |
| The ticket | `ticket.md`, copied into the scratch folder; the scout is told to read it as the pasted ticket |
| Driver commands (`tier`, `start`, `slice start`, `slice accept`, `state`) | The harness runs them with the kit installed in the case repository |
| Confirming the tier | The higher of the scout's proposal and `./devgent tier --paths` on the files it named |
| Plan objections | Each is accepted, and the architect revises the plan once |
| Decisions | Each gets its recommended option through `./devgent answer` |
| Plan approval | Recorded locally for the committed `plan.md`, as whoever the case repository's settings name: the approval cache a GitHub approving review would fill (`approval.plan: second-person`), or the driver's `agreed plan` entry in `log.md` (`driver`). Editing the plan cancels it, as in production |
| `fix` findings | Go back to the implementer for `fix_rounds` rounds |
| `decide` findings, blocking open questions | Nobody answers; they are reported, and a blocking open question ends the run |
| Push, pull request, CI | Never happen. The case repository has no remote and `gh` is replaced by a stub that refuses. `./devgent check` runs locally at the end |

Each agent step is a fresh session started with the README's own prompt form ("Use the scout
agent to ...") and `DEVGENT_ROLE` set, so the hook holds it to its role. Every session is told
that nobody can answer and that it should record its questions and carry on.

The case repository holds only the base commit's history. The merged change is never in it.

A run ends as `COMPLETED`, or stops with the reason: `STUCK` (three attempts at one step changed
nothing), `NEEDS_HUMAN`, `BLOCKED`, `TIMEOUT`, `BUDGET`, `FLOW_REFUSED`, `SETUP_FAILED`.

## Reading the report

- **Finished the flow.** The ticket reached the end of review without a person.
- **Service tests / the pull request's tests.** `test_cmd` on the agent's change, then again with
  the merged pull request's test files laid over it. The second is the strongest signal there is
  and also the most fragile: open the output before reading a failure as a wrong change.
- **Criteria met.** The judge reads the ticket and both diffs without knowing which is which,
  lists the acceptance criteria and marks each met, partial or missed. The merged pull request is
  graded too. If it scores well under 100%, the judge or the ticket text is the problem, and the
  agent's figure means as little.
- **PR files also changed.** Of the production files the pull request changed, the share the
  agent changed too. Low with passing tests can mean a different, valid design.
- **Asked.** Decisions, objections and findings that would have gone to a person. Many on a small
  ticket means the agents ask too much; none on a vague ticket means they guess.

Because nobody answers questions, the agents do a little worse here than with a driver and an
approver. That is the same for every case and every kit version, so comparisons hold.

## Limits

- Not verified against a real Copilot CLI: the default `agent_cmd` is the documented form and the
  flow is tested with a scripted stand-in (`tests/fake_agent.py`). Run one case first and read
  its `sessions/*.log`.
- Tokens and cost are not measured; the report has sessions and time.
- The model may have seen the merged code if the repository is public or the change is old.
- The agents run shell commands unattended in a folder under `runs/`. The hook is a guard rail,
  not a sandbox: use a machine or container you would let an agent loose on.
- No repeat runs, held-out cases or judge calibration yet. Add them when the figures start to
  decide something.

## Tests

```bash
PYTHONPATH=eval python3 -m unittest discover -s eval/tests
```
