---
ticket: {{TICKET}}
tier: {{TIER}}
plan_version: 1
---

# Plan: {{TICKET}}

<!--
Frozen once approved: any change to this file cancels the approval.
State, slice status and answers that arrive later go in log.md.
IDs are machine-checked: R-nn requirements, SC-nn scenarios, S-nn slices, D-nn decisions.
Record an unknown as an open question. Never invent a contract or behaviour.
Delete each comment, this one included, once the section under it is filled.
-->

## Problem and outcome

<!-- What is needed and why, in words a product owner reads. Three short paragraphs:
Today: <what happens now>
After: <what happens once this is merged>
Out of scope: <what is deliberately not done>
`./devgent view` shows Today and After side by side. -->

## Triage

<!-- The scout's report, pasted as given: proposed tier and path floor, what was observed
(with evidence), what is assumed, what is unknown. It is the evidence the plan rests on. -->

## Requirements

<!-- Numbered acceptance criteria and constraints, one per bullet:
- R-01: A request without a customer id is rejected with 400.
-->

## Scenarios and API contract

<!-- One row per example. Class is one of: happy path, validation, authorization,
unknown resource, downstream, duplicate; or `other: <what>` when none describes the row.
CI fails a row without one. A class that cannot occur here gets no row but one
line under the table, so a reader can tell "ruled out" from "forgotten":
- Not applicable: downstream, the change adds no outbound call
Every R-nn must appear in a Covers cell. An expected result that depends on a decision names
it (D-01). For endpoints add method, path and auth above the table, and under it one sample per
scenario, in the service's real error format. The scenario's test sends this request and
asserts this response, and QE gets it in the pull request:

### SC-01
```http
POST /orders
Authorization: Bearer {{token}}
Content-Type: application/json

{"items": [{"sku": "A-1", "quantity": 2}]}
```
```http
HTTP/1.1 400
Content-Type: application/problem+json

{"title": "Bad Request", "detail": "customerId is required"}
```
`./devgent sanity` sends each request to the service on this machine and compares the answer:
the status, the headers named, and every field the sample's body names (the answer may hold
more). Write a value the plan cannot know as `{{token}}` in the request (given with `--var`)
and as `"<any>"` in the expected body. One request block and one response block per scenario. A downstream scenario adds what the other service
answers, the response the test stubs: `Customer service answers: 503, empty body`. -->

| ID | Scenario | Class | Covers | Expected result |
| --- | --- | --- | --- | --- |

## Design

<!-- Current flow with evidence (file:line), then the proposed flow.
Add a Mermaid diagram when a trigger applies, and only then:
- the flow crosses more than two components: sequenceDiagram
- a status or lifecycle field gains or changes a transition: stateDiagram-v2
- steps must happen in an order across deploys (migration, backfill, flag): flowchart
- T2: the current and the proposed flow, one diagram each
`./devgent view` draws the rules with their examples, the scenario-to-test coverage and the
slice-to-file map from the tables: never draw those by hand. -->

### Change map

<!-- Every file to change and why, including the documentation the change makes stale
(README, OpenAPI description, changelog). Mark uncertain locations "tentative". -->

| File | Change | Reason |
| --- | --- | --- |

## Test matrix

<!-- Written before the code. Levels: Unit, Web slice, Integration, Contract.
Every SC-nn needs a level and a named test. Where no automated test can cover a scenario, the
level is Manual and the Test cell says what a person checks and why no test can: QE gets that
row in the pull request. -->

| Scenario | Level | Test |
| --- | --- | --- |

## Left for QE

<!-- Optional; the pull request shows it to QE as written. What this change leaves to a person
beyond the Manual rows: two to four charters in the form "Explore <area> with <data or
condition> to discover <risk>", and what needs another service, production-like data or load.
Delete the section when there is nothing. -->

## Slices

<!-- Ordered. Each delivers one coherent behaviour with its tests, within the
production-line cap (`slice.max_production_lines` in .github/devgent.yml). Every R-nn
belongs to a slice: name it, or a scenario that covers it, on a Covers line. The slice's
tests are the test matrix rows of the scenarios it covers. Copy this block per slice:

### S-01: <goal>
- Covers: R-01, SC-01
- Paths: `src/main/java/com/example/orders/OrderService.java`, `src/test/java/com/example/orders/**`
- Exit check: `./gradlew test --tests '*OrderServiceTest'` passes
-->

## Decision list

<!-- The decisions only a human can make: business interpretation, risk acceptance,
commitments to other teams. Usually none to five; if there is none, write "None." here
and do not invent one. One block per decision; CI needs at least two options, a
recommendation and the approver's answer. The approver writes the answer line, or runs
`./devgent answer D-01 A`. An answer that came from outside GitHub names its source after the
letter: the tracker comment, or the person and the date. Copy this block per decision:

### D-01: <the question, answerable with one of the options>
- Why a human: <what makes this not the agent's call>
- A: <option and its consequence>
- B: <option and its consequence>
- Recommendation: <letter>, because <rationale with evidence, path:line>
- Reversible: <yes or no, and until when or at what cost>
- Answer:
-->

<!-- Conditional sections. Add each one whose trigger applies; delete this comment block otherwise.

## Data and migration
(schema or stored data changes) ordering, compatibility, rollback or forward-fix

## Reliability and operations
(new outbound call or asynchronous flow) timeouts, retries, idempotency, logs and metrics

## Security and privacy
(auth behaviour or sensitive data) authorization, input validation, sensitive data, audit

## Alternatives
(required for T2) at least one real alternative and why it lost

## External dependencies
(another team's API, event or decision this ticket needs) Contract status is one of: none,
draft, agreed, live. Say what is built now behind which feature flag, and what waits.

| ID | Provider | What we need | Contract status | Source and date | Feature flag | Waits for it |
| --- | --- | --- | --- | --- | --- | --- |

## Open questions
(anything unresolved) Status is one of: open, answered, risk-accepted

| ID | Question | Owner | Blocking | Answer source | Status |
| --- | --- | --- | --- | --- | --- |
-->
