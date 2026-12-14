# Examples

Worked use cases for the workflow in the [README](../README.md). Each one says who does what and
which command moves the ticket on. The service, ticket ids and class names are made up.

- [The short version](#the-short-version)
- [The people and the agents](#the-people-and-the-agents)
- [1. A small fix (T0)](#1-a-small-fix-t0)
- [2. A feature, start to merge (T1)](#2-a-feature-start-to-merge-t1)
- [3. Answering decisions as the approver](#3-answering-decisions-as-the-approver)
- [4. A risky change with a diagram (T2)](#4-a-risky-change-with-a-diagram-t2)
- [5. The plan turns out to be wrong](#5-the-plan-turns-out-to-be-wrong)
- [6. A review finding only a human can settle](#6-a-review-finding-only-a-human-can-settle)
- [7. Waiting on another team](#7-waiting-on-another-team)
- [8. Picking a ticket up again](#8-picking-a-ticket-up-again)
- [9. Two tickets at once](#9-two-tickets-at-once)
- [10. Investigating a reported issue](#10-investigating-a-reported-issue)
- [11. Onboarding a repository that has its own conventions](#11-onboarding-a-repository-that-has-its-own-conventions)
- [12. Tests for existing code (T0)](#12-tests-for-existing-code-t0)
- [13. An idea, built before it is fully specified](#13-an-idea-built-before-it-is-fully-specified)
- [When a gate says no](#when-a-gate-says-no)

## The short version

A ticket is one command, run again after each stop:

```bash
./devgent go ORD-142     # triage, then "Start ORD-142 from it?" -> plan, plan challenge, draft PR
./devgent approve        # the approver: answers and dispositions, then approves
./devgent go             # each slice: the implementer builds it, you read it, "Accept S-01 and go on?"
                         #   then the diff review, then "mark the pull request ready?"
```

That is the route with `approval.plan: second-person`. With `approval.plan: driver`, what a new
install gets and what a settings file without the key takes, there is no draft PR and no second
command: `go` stops at the complete plan, lists the decisions, open questions and objections
that wait for you, and offers to go through them with the architect, one at a time, with its
recommendation (it writes down what you confirm; a no asks for each at the terminal instead).
Then it asks `Agree to plan v1? [y/N]` and carries on into the slices; `./devgent ready` opens
the pull request at the end
([Who approves the plan](../README.md#who-approves-the-plan)). The use cases below show the
second person's route; where the driver approves, read `./devgent agree` for `submit` and
`approve`.

`go` runs the steps that are mechanical, starts the agent whose turn it is, and stops where a
person decides: starting the ticket, the plan's approval, each slice, and anything sent to GitHub.
Each agent runs in a session of its own, and `go` waits while it is open: when the agent is done,
leave the session (`/exit`) and `go` carries on with the next step, or says what is still
missing. The task it hands the architect or the reviewer names what the plan still lacks.

A repository that does not want the ticket folder in git sets `record.commit: false`: nothing
commits `plan.md`, `log.md` or `review.md`, and the gates read them from disk
([Who approves the plan](../README.md#who-approves-the-plan) says what that costs).

When you are lost:

```bash
./devgent                # where you are, and every command by task
./devgent status         # this ticket: state, slices, the next step
./devgent tickets        # every ticket checked out, and its folder; add -t ORD-142 to any command
./devgent stats          # how long each phase took
./devgent help submit    # one command, with examples
```

Two things sit beside that flow. A story that is not clear yet is refined first, with no ticket
folder: `Use the refiner agent on ORD-142` ([Refining a story](../README.md#refining-a-story)).
An idea whose details will be found while building starts with `./devgent start <id> --idea`
and is planned in full before review, not before the code ([use case 13](#13-an-idea-built-before-it-is-fully-specified)).

The use cases below show the same flow step by step, with the single commands `go` runs for you.
Each of them still works on its own.

## The people and the agents

| Role | Who | Does |
| --- | --- | --- |
| Driver | the developer running Copilot CLI | Starts the ticket, hands work to the agents (or lets `./devgent go` do it), accepts each slice |
| Approver | another human | Answers the decisions, dispositions the objections, approves the plan and later the diff on GitHub |
| `refiner` | agent | Before a ticket starts: checks the story against the definition of ready, asks guided questions and records the confirmed answers. Reads the driver's notes if there are any. Writes only its refinement, and pasted notes as given, in the scratch folder ([Refining a story](../README.md#refining-a-story)) |
| `scout` | agent | Reads the code and the ticket, proposes a tier. Writes only its report, in the scratch folder. |
| `architect` | agent | Writes `plan.md` |
| `reviewer` | agent | Challenges the plan, then reviews the diff, in `review.md` |
| `implementer` | agent | Builds one slice at a time, inside that slice's paths |
| `investigator` | agent | Finds the cause of a reported issue from logs and code; writes only its investigation folder ([use case 10](#10-investigating-a-reported-issue)) |
| `onboarder` | agent | Fills the conventions and settings from the code, asks about anything uncertain, proposes splitting a large conventions file; writes only the setup files ([Onboarding](../README.md#onboarding)) |

`./devgent go` starts the agent whose turn it is. To hand work over yourself, name the agent in
your prompt, for example `Use the scout agent to triage ORD-142: <ticket text>`.

The service below is checked out at `~/src/orders`. `./devgent start` gives each ticket its own
worktree next to it, `~/src/orders.worktrees/<ticket-id>`, and every command after `start` runs
inside that folder; the examples write the `cd` once and then assume it.

## 1. A small fix (T0)

**Use it when** the change is a narrow bug fix or a mechanical refactor that touches none of the
tier path rules.

```bash
./devgent start ORD-150 --tier T0      # worktree ../orders.worktrees/ORD-150 on branch ORD-150, with a task note
cd ../orders.worktrees/ORD-150
```

Fill the three sections of `docs/agent-work/ORD-150/plan.md`, or ask the architect to:

```markdown
## Goal
`OrderMapper.toDto` drops the currency when the amount is zero. Expected: currency is always set.
Reproduced by `OrderMapperTest.zeroAmountKeepsCurrency` (new, failing).

## Files
`src/main/java/com/acme/orders/OrderMapper.java`, `src/test/java/com/acme/orders/OrderMapperTest.java`

## Checks
`./gradlew test --tests '*OrderMapperTest'`
```

Make the change and commit it, then:

```bash
./devgent submit                       # commits the task note, shows the gates, then asks before it
                                       #   pushes and opens the pull request
```

There are no slices, no decision list and no plan approval; normal PR review covers the diff.

If the fix turns out to touch a migration or security configuration, `./devgent tier` shows the
higher floor and the hook refuses the write. Start again at that tier; only a human lowers one.

## 2. A feature, start to merge (T1)

**The ticket:** ORD-142, customers can cancel an order that has not shipped.

### Triage and plan (driver, scout, architect, reviewer)

```bash
./devgent go ORD-142                   # starts the scout: it proposes T1 and saves .scratch/triage-ORD-142.md
                                       # "Start ORD-142 from it? [y/N]" y -> its own worktree (ORD-150 above
                                       #   keeps running next door), the report under ## Triage, then the
                                       #   architect on the plan and the reviewer on the plan challenge
cd ../orders.worktrees/ORD-142
./devgent status                       # names what the plan still lacks
```

Step by step, the same is: "Use the scout agent to triage ORD-142: <ticket text>", then
`./devgent start ORD-142` (it reads the tier and the files from the scout's report; without a
report, `./devgent start ORD-142 --paths <files>`), `cd` into the worktree, "Use the architect
agent to write the plan for ORD-142" and "Use the reviewer agent to challenge the plan". Every
`go` and `next` below has such single steps behind it, and they all still work.

The plan the architect writes looks like this. The IDs are what the gates read: every `R-nn` needs
a scenario and a slice, every `SC-nn` a named test, every slice its paths, every decision a
recommendation.

````markdown
---
ticket: ORD-142
tier: T1
plan_version: 1
---

# Plan: ORD-142

## Problem and outcome

Today: customers call support to cancel an order; only an administrator can cancel one.

After: a signed-in customer cancels their own order while it is placed or paid.

Out of scope: refunds (handled by billing on the existing `OrderCancelled` event).

## Requirements

- R-01: The owner of an order can cancel it while its status is `PLACED` or `PAID`.
- R-02: A shipped order cannot be cancelled; the response is 409.
- R-03: Another customer's order is reported as 404, never 403.

## Scenarios and API contract

`POST /orders/{id}/cancel`, authenticated customer, no body. Errors use the service's
`application/problem+json` format (`GlobalExceptionHandler.java:31`).

| ID | Scenario | Class | Covers | Expected result |
| --- | --- | --- | --- | --- |
| SC-01 | Owner cancels a `PAID` order | Happy path | R-01 | 200, status `CANCELLED`, `OrderCancelled` published |
| SC-02 | Owner cancels a `SHIPPED` order | Validation | R-02 | 409 `order-not-cancellable` |
| SC-03 | Customer cancels someone else's order | Authorization | R-03 | 404 `order-not-found` |
| SC-04 | Owner cancels an order that does not exist | Unknown resource | R-03 | 404 `order-not-found` |
| SC-05 | Owner cancels an already cancelled order | Duplicate | R-01 | per D-01 |

- Not applicable: downstream, the change adds no outbound call

### SC-01
```http
POST /orders/{{paid_order}}/cancel
Authorization: Bearer {{owner_token}}
```
```http
HTTP/1.1 200
Content-Type: application/json

{"id": "<any>", "status": "CANCELLED"}
```

### SC-02
```http
POST /orders/91bc/cancel
Authorization: Bearer {{owner_token}}
```
```http
HTTP/1.1 409
Content-Type: application/problem+json

{"type": "order-not-cancellable", "title": "Conflict", "detail": "Order 91bc is SHIPPED"}
```

### SC-03
```http
POST /orders/7f3a/cancel
Authorization: Bearer {{other_token}}
```
```http
HTTP/1.1 404
Content-Type: application/problem+json

{"type": "order-not-found", "title": "Not Found"}
```

## Design

Today only `OrderAdminController.java:58` can cancel, through `OrderService.cancel`
(`OrderService.java:112`), which does not check the status. Proposed: a customer endpoint that
calls the same method, which gains the status check.

### Change map

| File | Change | Reason |
| --- | --- | --- |
| `src/main/java/com/acme/orders/OrderService.java` | status check in `cancel` | R-01, R-02 |
| `src/main/java/com/acme/orders/OrderController.java` | new endpoint, owner lookup | R-01, R-03 |
| `README.md` | endpoint list | made stale by the change |

## Test matrix

| Scenario | Level | Test |
| --- | --- | --- |
| SC-01 | Integration | OrderCancelIT.ownerCancelsPaidOrder |
| SC-02 | Unit | OrderServiceTest.shippedOrderIsNotCancellable |
| SC-03 | Web slice | OrderControllerTest.otherCustomersOrderIsNotFound |
| SC-04 | Web slice | OrderControllerTest.unknownOrderIsNotFound |
| SC-05 | Unit | OrderServiceTest.cancellingTwiceFollowsTheDecision |

## Slices

### S-01: status check in the service
- Covers: R-01, R-02, SC-02, SC-05
- Paths: `src/main/java/com/acme/orders/OrderService.java`, `src/test/java/com/acme/orders/**`
- Exit check: `./gradlew test --tests '*OrderServiceTest'` passes

### S-02: customer endpoint
- Covers: R-01, R-03, SC-01, SC-03, SC-04
- Paths: `src/main/java/com/acme/orders/OrderController.java`, `src/test/java/com/acme/orders/**`, `README.md`
- Exit check: `./gradlew check` passes

## Decision list

### D-01: What does cancelling an already cancelled order return?
- Why a human: it is a promise to the mobile team, who retry on timeouts
- A: 200 with the cancelled order. Retries are safe; a double tap looks like success.
- B: 409 `order-not-cancellable`. Stricter, but every client must treat 409 after a retry as success.
- Recommendation: A, because the mobile client retries POSTs on timeout (`docs/clients.md:14`)
- Reversible: yes, until the endpoint is in the published OpenAPI description
- Answer:
````

### Approve the plan (approver)

```bash
./devgent submit                       # commits the ticket folder, runs the gates CI will run, then asks
                                       #   before it pushes and opens the draft PR with the decisions in it
./devgent approve                      # the approver, in their checkout of ORD-142: answers D-01, disposes
                                       #   each objection, then asks before it pushes and approves
```

By hand, the approver answers `D-01` with `./devgent answer`, gives each objection in `review.md`
a disposition with `./devgent dispose`, commits, pushes, then submits an approving review on the
draft PR. See [use case 3](#3-answering-decisions-as-the-approver).
From here `plan.md` is frozen: any edit cancels the approval. With `approval.plan: driver` this
whole step is `./devgent agree`, run by the driver, and the same rule holds for the agreement.

### Implement, one slice at a time (driver, implementer)

```bash
./devgent go                           # starts S-01 and the implementer on it; it commits with a
                                       #   `Slice: S-01` trailer and runs:
./devgent slice review S-01 -m "status check in cancel (R-01, R-02); OrderServiceTest 4 passed; no deviation"
                                       # go then shows the report: you read the slice's diff
                                       # "Accept S-01 and go on? [y/N]" y -> S-02, refused until S-01 is accepted
                                       # on a yes: "Run S-01's exit check now, in this shell?" y runs
                                       #   `./gradlew test --tests '*OrderServiceTest'` in front of you
                                       #   and records "passed" with the commit; Enter skips it
```

By hand that is `./devgent slice start S-01`, "Use the implementer agent to build S-01", and
`./devgent slice accept S-01` once you have read it. Accepting is always a person's step.

The samples under `### SC-01` to `### SC-03` are what the tests send and assert:
`OrderControllerTest.otherCustomersOrderIsNotFound` posts SC-03's request with another
customer's token and asserts the 404 and the `order-not-found` type. The unit test for SC-02
takes the sample's values (a `SHIPPED` order) as its input. SC-04 and SC-05 have no sample in
this plan, and the pull request will say so.

While S-01 is active the hook refuses any write outside its `Paths`, so the implementer cannot
drift into the controller early. `slice review` refuses while work is uncommitted, a commit lacks
the trailer, a file is outside the slice's paths or the slice is over the cap, so those surface
before the push and not in CI.

### Review and merge (reviewer, approver)

```bash
./devgent go                           # accepting the last slice set IN_REVIEW; go starts the reviewer in a
                                       #   new session: findings, the reviewed commit and a brief in
                                       #   review.md, committed by the reviewer
./devgent sanity --var owner_token=$T1 --var other_token=$T2 --var paid_order=7f3a
                                       # starts the service (`sanity.start`), sends SC-01 to SC-03's
                                       #   sample requests and compares each answer with its sample:
                                       #   SC-01  passed   Owner cancels a `PAID` order
                                       #   SC-02  failed   POST /orders/91bc/cancel: status 500, expected 409
                                       # the implementer runs the same command while building; `ready`
                                       #   offers to run it in front of you and records that run
./devgent handoff                      # four questions for QE; your answers lead the pull request:
                                       #   What did you not test, and why?   > two cancels at once: no test
                                       #   Where could this break?           > the event when billing is down
                                       #   How does QE try it?               > dev, any PAID order of user qa-1,
                                       #                                       POST /orders/{id}/cancel
                                       #   What did you check by hand?       > cancelled one locally, saw the event
./devgent view --md                    # the description as QE will read it
./devgent ready                        # commits log.md, runs the gates, then asks before it pushes and
                                       #   marks the PR ready (go runs it once the review leaves nothing open);
                                       #   it offers the four questions if you skipped them
./devgent stats                        # how long each phase took
```

QE opens the pull request and reads the "Testing handoff" at the top of its description: the
driver's four answers, the samples to try, any test file the branch deleted or switched off,
that S-01's exit check passed in front of a person, and each requirement with its test. See
[The testing handoff](../README.md#the-testing-handoff).

The approver reads the review brief and the diff and approves on GitHub. After the merge, the
driver writes the retrospective in `log.md` and runs `./devgent state DONE`.

## 3. Answering decisions as the approver

**Use it when** a driver asks you to approve a plan.

```bash
./devgent start ORD-142                 # the branch exists on origin: this checks it out into a worktree of your own
cd ../orders.worktrees/ORD-142
./devgent view --open                   # read the plan as one page
./devgent approve                       # then answer and approve, in one command
```

`approve` shows each open decision with its options and the recommendation, and each objection,
and asks for your answer. It commits them, then asks before it pushes and submits your approving
review. The rest of this use case is the same thing by hand, for when you would rather read and
answer on the page, or approve in GitHub's review screen.

(`gh pr checkout 87` in a spare checkout works too; the worktree just keeps your own work untouched.)

The page is generated from the ticket's three markdown files and is never committed. Read it top
to bottom:

- **Needs you** lists everything waiting for a human: unanswered decisions, objections without a
  disposition, blocking questions, slices awaiting review, findings marked `decide`.
- **Decisions** shows each one as a card: the options with their consequences, why it is yours,
  the recommendation and its rationale, and whether you can change your mind later.
- **Assumptions** lists what the plan takes as true without proof: what the scout assumed or did
  not know, change-map locations marked tentative, and open questions. Read it before you approve.
- **Behaviour** shows each requirement as a rule with the scenarios that are its examples, after
  the plan's Today and After side by side. An example with a dashed border waits on a decision.
  Under it, a tile per class of scenario says whether the plan has an example, rules the class
  out with a reason, or says nothing: a red dashed tile is the last.
- **Coverage** shows each scenario against the test levels, with the named test in its cell. A
  filled dot means the test already exists in the tree; a red dashed row is a scenario nothing
  tests.
- **Slices** has a card per slice, in reading order: the scenarios it delivers, their tests, its
  commits, the files they changed with tests first, the implementer's report and the findings on
  those files. Under the cards, the change map says which slice may write each file and which
  slice has.
- **Drift** lists what moved from the plan: a changed file the change map does not list, a
  planned file no commit changed though its slice is accepted, a commit that names no slice, what
  the plan's latest version added, changed or removed, and every override.

Pick an option on each card, add a note if you want one on record, and press **Copy commands**:

```bash
./devgent answer D-01 A 'agreed with mobile on 2026-11-12'
```

The product owner and the business analyst cannot open the pull request. Send them the page made
for them, and record what comes back yourself, with where it came from:

```bash
./devgent view --business       # one file: behaviour, decisions, open questions. Attach it to the ticket.
./devgent answer D-01 A 'product owner, comment on ORD-142, 2026-11-24'
```

Editing the `- Answer:` line by hand, or in GitHub's web editor, does the same thing. An answer
does not have to be one of the letters: `./devgent answer D-01 neither, see Q-02` is recorded as
written. Then:

1. Give each objection a disposition: `./devgent dispose O-01 accepted`, `rejected` with a reason
   or `deferred` to a named person (or write it in the table in `review.md`).
2. Commit and push both files.
3. Submit an approving review on the PR. Approve after the commit: the approval is tied to the
   exact `plan.md` you reviewed.

`./devgent check` passes the `structure` gate once every decision and objection is settled.

## 4. A risky change with a diagram (T2)

**Use it when** the work touches a path rule: a database migration, security configuration, CI or
deployment files, or a breaking API change. `./devgent tier` reports the floor; the scout cannot go
below it.

A T2 plan adds two things to use case 2:

- an `## Alternatives` section with at least one real alternative and why it lost, and
- a Mermaid diagram wherever a trigger in the template applies. Here the steps must happen in an
  order across two deploys, so the architect draws the order:

````markdown
## Data and migration

```mermaid
flowchart LR
  A[V14: add nullable cancelled_at] --> B[Deploy 1: write both columns]
  B --> C[Backfill job]
  C --> D[Deploy 2: read cancelled_at only]
  D --> E[V15: drop cancelled flag]
```

Rollback is safe up to and including the backfill. After V15 the fix is forward only.
````

GitHub renders the diagram in the PR, and `./devgent view` renders it next to the decisions. The
other triggers are a flow across more than two components (sequence diagram) and a new or changed
state transition (state diagram). The behaviour and coverage views and the slice map are
generated for you; nobody draws those by hand.

## 5. The plan turns out to be wrong

**Use it when** the implementer finds that the code does not match what the plan assumed. In S-02
it discovers that `OrderController` has no access to the customer id the plan relies on.

The implementer stops and logs it; it does not improvise:

```
- 2026-11-14 mismatch S-02: OrderController gets no customer id; AuthContext is only wired into the admin API
```

Then:

`./devgent status`, `next` and `go` now say so, and name the command that sends the ticket back:

```bash
./devgent state PLANNING "mismatch S-02"     # a person's step: you have read the mismatch
./devgent go                                 # starts the architect on revising the plan, then asks
                                             #   before it pushes the new version for approval
./devgent approve                            # the approver, on the new version
./devgent go                                 # sets IMPLEMENTING again; the implementer continues S-02
```

The architect edits `plan.md`, raises `plan_version` and logs why. The edit cancels the approval,
so the hook blocks source edits again until the approver has approved the new version. Slices
already accepted stay accepted. By hand, the architect's step is "Use the architect agent to
revise the plan for the S-02 mismatch".

## 6. A review finding only a human can settle

**Use it when** the diff review reports a finding with action `decide`.

The reviewer marks each finding `fix` (one correct fix that changes no planned behaviour; the
implementer applies it) or `decide`:

```markdown
| ID | Severity | File:line | Failure scenario | Recommended fix | Type | Action | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| F-01 | major | `OrderService.java:118` | Two concurrent cancels both publish `OrderCancelled` | Optimistic lock on `Order.version` | defect | fix | open |
| F-02 | minor | `OrderController.java:74` | A cancel by support staff is rejected as "not the owner" | Allow the `SUPPORT` role | question | decide | open |
```

`F-02` appears under **Needs you** in `./devgent view`. A human replaces `open` in its Status cell
with `fix` or `won't fix: support uses the admin API`. For the fixes, the driver reopens the slice,
which by now is accepted, and names the findings:

```bash
./devgent slice start S-01 --reopen "F-01"   # human only; the state goes back to IMPLEMENTING
./devgent go                                 # starts the implementer on "Fix F-01 in slice S-01": a new
                                             #   commit with the `Slice: S-01` trailer, then it runs
./devgent slice review S-01 -m "F-01: optimistic lock on Order.version; OrderServiceTest 5 passed"
                                             # go asks "Accept S-01 and go on?"; a yes puts the ticket
                                             #   back IN_REVIEW and starts the reviewer on round 2
```

The `review` gate fails until the latest round shows `F-01` as `fixed` and `F-02` decided (and,
if the decision was `fix`, fixed). After two fix rounds the gate fails on a third: the open
findings go to the human, who decides them or overrides the gate.

## 7. Waiting on another team

**Use it when** the plan depends on something nobody in the room can answer. The architect records
it instead of guessing:

```markdown
## Open questions

| ID | Question | Owner | Blocking | Answer source | Status |
| --- | --- | --- | --- | --- | --- |
| Q-01 | Does billing refund on `OrderCancelled` for partially paid orders? | Priya (billing) | yes | | open |
```

```bash
./devgent state BLOCKED "Q-01, waiting on Priya (billing)"
```

The `structure` gate fails while a blocking question is open. When the answer arrives, set the
status to `answered` with its source, or the approver writes `risk-accepted`, and move on with
`./devgent state PLANNING`.

**When the other team's API is not ready** the ticket need not wait. The architect plans what
this service can finish now behind a feature flag that stays off: its own interface, a stub
behind it, and a scenario for the flag being off. The real client and switching the flag on are
a follow-up ticket, started once the contract is agreed. The question is then not blocking.
When the other team has a spec, even a draft, hand it to the agents so the stub and the
scenarios use its names: `./devgent add ../specs/billing-api.yml --note "draft, 2026-11-20"`
([References](../README.md#references-specs-related-tickets-design-notes)).

```markdown
## External dependencies

| ID | Provider | What we need | Contract status | Source and date | Feature flag | Waits for it |
| --- | --- | --- | --- | --- | --- | --- |
| X-01 | Shipping API | delivery estimate by postcode | draft | Priya, refinement 2026-12-10 | `orders.delivery-estimate` (off) | the Shipping client and enabling the flag: ORD-155 |

## Open questions

| ID | Question | Owner | Blocking | Answer source | Status |
| --- | --- | --- | --- | --- | --- |
| Q-02 | Which error does Shipping return for an unknown postcode? | Priya (shipping) | no (ORD-155) | | open |
```

The [refiner](../README.md#refining-a-story) records the dependency, its contract status and
the contact before the ticket starts.

## 8. Picking a ticket up again

**Use it when** you, a colleague or a new agent session comes back to a ticket.

```bash
./devgent tickets                       # every ticket checked out here, its state and its folder
./devgent status -t ORD-142             # from any folder of the repository; or cd into its worktree
./devgent start ORD-142                 # on another machine: checks out origin/ORD-142 into a new worktree
```

```
ticket        ORD-142
state         IMPLEMENTING
tier          T1   plan version 1
plan approval yes
slice cap     100 production lines per slice (net; test code does not count)
slice S-01    accepted
slice S-02    awaiting-review

S-02: customer endpoint
  covers      R-01, R-03, SC-01, SC-03, SC-04
  exit check  `./gradlew check` passes
  paths       src/main/java/com/acme/orders/OrderController.java, src/test/java/com/acme/orders/**, README.md
  report      POST /orders/{id}/cancel (R-01, R-03); OrderCancelIT and OrderControllerTest 6 passed; no deviation

next: review S-02, then `./devgent slice accept S-02` (or `./devgent slice start S-02` for a fix round)
```

The ticket folder is the memory, not the chat. `./devgent view --open` gives the same picture with
the decisions and their answers, which is the quickest way to learn why the code looks the way it
does. `./devgent go -t ORD-142` picks the ticket up where it stopped: here it shows S-02's
report and asks whether to accept it.

## 9. Two tickets at once

**Use it when** a ticket is waiting (plan approval, a slice review, another team) and you want to
move another one on in the meantime.

```bash
cd ~/src/orders                          # the main checkout, on main
./devgent start ORD-142 --tier T1        # -> ../orders.worktrees/ORD-142
./devgent start ORD-150 --tier T0        # -> ../orders.worktrees/ORD-150; ORD-142 is untouched
./devgent tickets
```

```
  ORD-142        T1  PLANNING      0 of 2 slices accepted     /home/me/src/orders.worktrees/ORD-142
  ORD-150        T0  TRIAGED                                  /home/me/src/orders.worktrees/ORD-150

Resume one from anywhere in the repository with `-t`: `./devgent next -t ORD-150`
```

Open one Copilot CLI session per worktree. Each session sees only its own ticket: the hook
resolves the ticket from the worktree it runs in, and a write into the other ticket's folder is
refused as outside the repository. Both tickets share the main checkout's `.git`, so fetches, the
audit log and the approval cache are common; branches, working files and pull requests are separate.

When ORD-150 is merged and its state is `DONE`, `./devgent status` inside it prints the clean-up:

```bash
git -C ~/src/orders worktree remove ~/src/orders.worktrees/ORD-150
```

For a quick fix you would rather make in the checkout you are in, `./devgent start ORD-151 --tier T0 --here`
switches that checkout to the new branch instead of creating a worktree.

## 10. Investigating a reported issue

A tester reports: "Checkout failed with 'Something went wrong' around 2 pm today in UAT, order
ORD-77812." There is no bug number yet. Nobody knows whether it is a code bug.

The repository was set up once (Install step 6). The request id is logged as `txnId=...` in the
message, so `.github/devgent.yml` has:

```yaml
investigation:
  timezone: UTC
  correlation:
    name: txnId
    pattern: 'txnId=([A-Za-z0-9-]{8,64})'
    header: X-Txn-Id
  app_packages: [com.acme]
```

**Start (driver).**

```bash
cd ~/src/orders
./devgent investigate --title "checkout failed in UAT"
# investigation id: inv-20261130-checkout-failed-in-uat
```

The driver pastes the tester's message under `## Issue as reported` in
`.investigations/inv-20261130-checkout-failed-in-uat/report.md`, then in Copilot CLI:

```
Use the investigator agent on inv-20261130-checkout-failed-in-uat
```

**Intake (investigator).** It fills `## Facts for the search` and asks one question:

> The report says "around 2 pm". In which time zone? And do you have the txnId? It is in the
> `X-Txn-Id` response header in the browser's network tab.

The driver answers: IST, and no txnId. The investigator records the assumption (14:00 IST = 08:30
UTC, ±15 min) and writes Q1 in `queries.md`: a summary of errors and warnings by service from
08:15 to 08:45 UTC in the UAT namespace. It asks the driver to run it.

**First round (driver, investigator).** The driver runs Q1 in Dynatrace Logs, chooses Download
table, JSON, and saves `raw/q1.json`. The summary shows `payments` with 85 errors from 08:30.
The investigator asks for Q2: raw error and warning rows from `payments` and `orders-api`,
08:25 to 08:50. The driver saves it as `raw/q2.json`, and the investigator runs
`./devgent logs digest --in inv-20261130-checkout-failed-in-uat`. Part of `digest.md`:

```
| # | Level | Count | First | Last | Services | Example | Message |
| E01 | WARN | 38 | 08:29:54.000Z | 08:48:16.200Z | orders-api | f2:541 | Retrying payment call txnId=TXN-00000156 attempt 2 |
| E02 | ERROR | 85 | 08:30:43.500Z | 08:49:00.200Z | payments | f2:586 | Payment authorization failed txnId=TXN-00000257 for card <card> |
| E03 | ERROR | 1 | 08:31:55.000Z | 08:31:55.000Z | payments | f2:651 | Connection pool exhausted for psp-client (max 20) txnId=TXN-00000201 |

### S01: SocketTimeoutException x85 (08:30:43.500Z to 08:49:00.200Z; payments; example f2:586)
ResourceAccessException: I/O error on POST request for "https://psp.example.net/auth": Read timed out
    at com.acme.payments.PspClient.authorize(PspClient.java:88)  <- app
Caused by: java.net.SocketTimeoutException: Read timed out
```

**Drill down (investigator).** It follows the tester's order with
`./devgent logs grep "ORD-77812"`, finds its txnId, and runs `./devgent logs trace TXN-00000201`
to see the request go from `orders-api` to `payments` and time out. It reads
`PspClient.java:88` and the client's timeout settings in `application-uat.yml`.

**Second round (optional).** To tell a new problem from an old one, it asks for Q3: the same
summary for the previous day, saved under `raw/baseline/`. The digest marks E02 and E03 `new`.

**Report (investigator).** `report.md` ends up with, in short:

- Observed: payment-provider calls time out from 08:30:43 (`f2:586`), 85 times by 08:49; the pool
  is exhausted at 08:31:55 (`f2:651`); the tester's request is one of them (`f2:651`).
- Inferred: the provider slowed down; the 2 s read timeout and a 20-connection pool turned that
  into failed checkouts.
- Root cause, medium confidence: the UAT payment provider stub was slow; the client gives up
  after 2 s (`application-uat.yml:41`).
- Classification: configuration or environment. Not a product bug in our code.
- Outputs: a note to the tester (retry after the stub is fixed; send the txnId next time) and a
  bug draft for the team that runs the stub.

`Status: CONCLUDED`. The driver sends the note and files the stub bug as ENV-311, writes
`Bug: ENV-311` in the report, and `./devgent investigate --list` shows it. No code changed, so
there is no ticket and no pull request. Had the code been at fault, the report would be the
evidence for a normal ticket's triage.

## 11. Onboarding a repository that has its own conventions

The `orders` team already had a 9,000-character `.github/copilot-instructions.md` before
installing the kit. Install kept it as it was, so it lacks the kit's sections, and doctor says:

```
warn  .github/copilot-instructions.md has no `## Commands`, `## Commits` section: ...
info  .github/copilot-instructions.md is 9214 characters, sent with every Copilot request; ...
```

**Open onboarding (driver).** On the install branch:

```bash
./devgent onboard
# Conventions: .github/copilot-instructions.md
#   written by your team; backed up to .devgent-backup/copilot-instructions-20261201-101500.md
#   missing sections the kit's agents rely on: Commands, Commits
#   template sections it does not have: Error handling, Observability
#   size: 9214 characters, 196 lines (over 4000: worth splitting; largest sections below)
#       4310  Testing
#       2650  Release process
#       1120  Architecture
#        ...
# Onboarding is open for 24 hours, or until `./devgent onboard --done`: ...
```

Then in Copilot CLI:

```
Use the onboarder agent to onboard this repository
```

**First run: propose (onboarder).** It reads the team's file, the build, `application*.yml`,
`logback-spring.xml`, the `@RestControllerAdvice`, a sample of tests, the CI workflow and recent
commit subjects. It writes `.devgent-backup/proposal.md`, shows it, and stops. In short:

```markdown
## Found
| Value | Evidence |
| --- | --- |
| Java 21, Spring Boot 3.3 | build.gradle:4, gradle/libs.versions.toml:2 |
| Verification: ./gradlew check | .github/workflows/ci.yml:31 |
| Error handler: ApiExceptionHandler, RFC 7807 ProblemDetail | src/main/java/com/acme/orders/web/ApiExceptionHandler.java:18 |
| app_packages: [com.acme.orders] | OrdersApplication.java:1 |
| Correlation id txnId, header X-Txn-Id, pattern 'txnId=([A-Za-z0-9-]{8,64})' | logback-spring.xml:9, TxnIdFilter.java:22 |

## Questions
1. Commit subjects start with a Jira key ("ORD-142: ..."). The kit also needs a `Slice: S-nn`
   trailer on slice commits. Keep the Jira prefix and add the trailer? (guess: yes)
2. The team file says "Java 17" (line 4); the build says 21. Which is right? (guess: 21, the file
   is stale)
3. Logs have no zone in the date pattern (logback-spring.xml:9). What zone do the servers run in?
4. Where is txnId lost? The Kafka consumers do not read it (OrderEventsListener.java:30). Others?
5. Which Dynatrace namespace is UAT, which is production?
6. Production host names to block?

## Split proposal
| Block | Size | To | Why |
| --- | --- | --- | --- |
| Testing | 4,310 | .github/instructions/tests.instructions.md (applyTo: "**/src/test/**") | only for test files |
| Release process | 2,650 | .github/skills/orders-release/SKILL.md | a procedure, needed only when releasing |
| Architecture | 1,120 | docs/architecture.md, plus a one-line pointer | background for people |
| "Use 4-space indent, no wildcard imports" | 60 | stays; follow-up ticket for Checkstyle | a linter can check it |
```

**Answer (driver).** The driver writes the answers under the questions in the proposal file: yes;
21; UTC; also the nightly batch; `orders-uat` and `orders-prod`; `api.orders.acme.example`. They
accept the split except Architecture, which stays. Then:

```
Use the onboarder agent to apply the onboarding answers
```

**Second run: apply (onboarder).** It adds `## Commands`, `## Commits` (Jira prefix and the
`Slice:` trailer), `## Error handling` and `## Observability`, fixes the Java version, sets
`investigation.correlation`, `app_packages`, `timezone` and `production_hosts` in
`.github/devgent.yml`, and moves Testing and Release process unchanged. The rest of the team's
lines stay as written. `./devgent doctor` reports the conventions as filled in.

**Finish (driver).** `git diff` to review, `./devgent onboard --done`, commit with the install and
open the pull request. Once it is merged, `rm -r .devgent-backup`.

## 12. Tests for existing code (T0)

**Use it when** a class has too few tests and the ticket changes no production code. Test files
set no tier floor, so this is T0 even for a class in `security/` or `client/`.

```bash
./devgent start ORD-171 --paths src/test/java/com/acme/orders/security/TokenServiceTest.java
                                       # tier T0 (path floor T0): test files set no floor
cd ../orders.worktrees/ORD-171
```

The task note names the class, the behaviours to pin and the check:

```markdown
## Goal
`TokenService` has no unit tests. Pin: an expired token is rejected, a token for another audience
is rejected, a valid token yields the customer id. No production change.

## Files
`src/test/java/com/acme/orders/security/TokenServiceTest.java`

## Checks
`./gradlew test --tests '*TokenServiceTest'`, then `./gradlew pitest` on `TokenService` if configured
```

```bash
# "Use the implementer agent on ORD-171: write the tests in the task note"
```

The implementer follows the `spring-boot-testing` skill. These tests pin existing behaviour, so
each must pass on the unchanged code; one that fails is a defect to report, not an assertion to
adjust. It commits with the AI trailer `./devgent status` prints, and normal PR review covers the
diff. If a test shows the class is wrong, the fix is a separate ticket at the tier its path needs.

```bash
./devgent share     # tests: every line from the agent's commit
./devgent submit    # asks, then pushes and opens the pull request with your `pr.labels`
```

## 13. An idea, built before it is fully specified

**Use it when** the team agreed to try something and the details will be found while building.

```bash
./devgent start IDEA-export --idea     # idea plan, tier T1
cd ../orders.worktrees/IDEA-export
./devgent go                           # starts the architect on the approach
```

The team talked this through last week. The driver saved the notes before `start` as
`.scratch/notes-IDEA-export.md`, and `start` copied them into the worktree:

```
Export sync 3 Dec (Kavya, Ravi, me)
- CSV first, Excel later if someone asks
- Ravi: do it in the request, a job is overkill for now
- cancelled orders: not decided
```

**Ideate (driver, architect).** The architect reads the notes first and asks for a confirm, not
for the same answers again:

```
From your notes I take: the export is CSV only, Excel is out of scope for now. Confirm, or correct it.
Open in your notes: whether cancelled orders are exported. I will list it under "Decide as we build".
Your notes prefer running it in the request. I checked that against the code:
```

Then it asks one question at a time and offers approaches, the one from the notes among them:

```
Q-01: Where should the export run?
A. In the request: simple, but a large customer times out (OrderController.java:88 has a 30 s limit).
B. As a background job with a download link: two more slices, no time limit.
I would take A for now and keep the writer separate so B stays possible. Which one?
```

The driver picks A. The idea plan ends up as:

```markdown
## Approach
Considered: in the request (A), background job (B). Chosen: A, by the driver, because the first
users have under 5,000 orders. Fixed: the CSV writer is its own class, so B can reuse it.

## Slices
### S-01: CSV writer for orders
- Paths: `src/main/java/com/example/orders/export/**`, `src/test/java/com/example/orders/export/**`
- Exit check: `./gradlew test --tests '*OrderCsvWriterTest'` passes

## Decide as we build
- Column order and date format: settled in S-01, with the driver.
- Whether cancelled orders are exported: before the endpoint slice.
```

```bash
./devgent agree                        # shows the slices and asks for your yes; building can start
./devgent go                           # S-01, then your read and accept
```

**Adapt (driver, architect).** After S-01 the driver decides cancelled orders are exported
with a status column. The architect adds `S-02: export endpoint`, records the decision under
`Approach`, raises `plan_version` to 2 and logs:

```
- 2026-12-10 adapt S-02: endpoint slice added; cancelled orders are exported with a status column (driver)
```

No new agreement is needed. `./devgent go` starts S-02.

**True up (architect, reviewer, approver).** With S-02 accepted, `./devgent go` starts the
architect on the true-up: the file becomes the full plan for what was built. Then the ticket
follows [use case 2](#2-a-feature-start-to-merge-t1) from the plan challenge on: `./devgent
submit`, the approver's `./devgent approve`, the diff review, `./devgent ready`. Where the driver
approves plans, `./devgent agree` on the full plan stands for `submit` and `approve`.

## When a gate says no

| Message contains | What it means | What to do |
| --- | --- | --- |
| `ticket` | A source edit in a checkout with no ticket folder | `./devgent go <id>` or `./devgent start <id>`, then work inside the worktree it creates |
| `plan-approval` | No approving review covers the current `plan.md` | `./devgent submit`, then ask the approver (`./devgent approve`). If you edited the plan after approval, it needs approving again. |
| `plan-approval`, "before the driver agrees to the plan" | `approval.plan: driver`, and the driver has not agreed to this plan, or `plan.md` changed after they did | The driver reads the plan, or the change, and runs `./devgent agree`; agents cannot |
| `plan-approval`, "the driver's agreement does not cover" | A slice needs a file under a plan-first tier rule (CI and deployment, the workflow's own gates), which a second person approves even where the driver approves plans | `./devgent submit`, then a second person's `./devgent approve`; or move that file to a ticket of its own |
| `override`, "would leave log.md with" | An agent's edit to `log.md` would create an override, a slice acceptance or an agreement | Those are a person's: `./devgent override`, `./devgent slice accept`, `./devgent agree` |
| `plan-approval`, "before the driver agrees to the idea plan" | An idea ticket nobody has agreed to yet | The driver reads `plan.md` and runs `./devgent agree`; agents cannot |
| `plan-approval`, "idea mode does not cover" | A slice of an idea ticket needs a file under a plan-first tier rule (CI and deployment, the workflow's own gates) | True the plan up now and get it approved (`./devgent submit`, `./devgent approve`), or move that file to a ticket of its own |
| `slice-paths` | A write outside the active slice's `Paths` | Wrong slice, or the plan missed a file: see [use case 5](#5-the-plan-turns-out-to-be-wrong) |
| `tier-floor` | The files touched need a higher tier than the plan declares | Raise the tier in `plan.md` and plan to that tier. In idea mode the architect raises it and the work goes on; what the tier adds is due at the true-up |
| `slice-size` | A slice changed more production lines than the cap | Split the slice in the plan |
| `structure` | The plan or the review is incomplete | `./devgent status` names the first item and `./devgent check` lists them all once the folder is committed (with `record.commit: false` it reads the folder from disk); `./devgent view` shows the ones that need a human |
| `review` | The diff was not reviewed, the code changed after the review, a blocker or major finding is not fixed, or a `decide` finding is not settled | Fix or decide the findings, then run the reviewer again on the current commit |
| `dangerous-action` | An agent tried a human-only or destructive command | Run it yourself if it is right; this gate has no override |
| `onboarding is not open` | The onboarder tried to write a setup file before the driver opened onboarding | Run `./devgent onboard` yourself; agents cannot |
| `raw-logs` | An agent tried to read an investigation's `raw/` folder directly | It should read logs through `./devgent logs digest\|show\|grep\|trace`, which redact them. No override |

A human can override the other gates with a reason (`./devgent override <gate> <reason>`); every
override is read in the retrospective. `./devgent override slice-size:S-03 <reason>` (or
`slice-paths:S-03`) covers one slice and leaves the gate checking the others. Agents never look for a way around a gate.
