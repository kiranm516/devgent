---
ticket: {{TICKET}}
tier: {{TIER}}
mode: idea
plan_version: 1
---

# Idea plan: {{TICKET}}

<!--
Idea mode: the driver and the architect work out an approach, the driver agrees to it
(`./devgent agree`), and the slices are built one at a time. This file may change between
slices; say what changed in log.md (`adapt S-02: <what and why>`) and raise plan_version.
Before review this file becomes the full plan (the true-up): the sections of
`docs/agent-work/_templates/plan.md`, describing what was built, challenged by the reviewer and
approved on GitHub. IDs are machine-checked: S-nn slices now; R-nn, SC-nn and D-nn at the true-up.
Record an unknown as an open point. Never invent a contract or behaviour.
Delete each comment, this one included, once the section under it is filled.
-->

## Problem and outcome

<!-- What is wanted and why, in words a product owner reads. Three short paragraphs:
Today: <what happens now>
After: <what should happen, as far as it is known>
Out of scope: <what is deliberately not done> -->

## Approach

<!-- The approaches considered, two or three, each with what it costs and what it risks, with
evidence from the code (file:line). Then the one the driver chose and why, in the driver's
terms. What is fixed: the things every slice can rely on. -->

## Slices

<!-- The first slices only: what is clear enough to build now. Add slices as the work shows
what comes next; never plan a slice nobody can describe yet. Each delivers one coherent
behaviour with its tests, within the production-line cap. Copy this block per slice:

### S-01: <goal>
- Paths: `src/main/java/com/example/orders/OrderService.java`, `src/test/java/com/example/orders/**`
- Exit check: `./gradlew test --tests '*OrderServiceTest'` passes
-->

## Decide as we build

<!-- What is left open on purpose, one bullet each: the open point, what is fixed around it,
and which slice is expected to settle it. Move a point out of this list when it is settled,
with what was decided and who decided it. Write "None." when nothing is open. -->
