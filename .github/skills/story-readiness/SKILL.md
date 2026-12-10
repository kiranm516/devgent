---
name: story-readiness
description: How to check a story against the project's definition of ready, ask guided questions that close its gaps, restate the answers as precise statements and write the refined story. Use for the refiner agent, and whenever someone asks whether a story is ready, clear or complete enough to start.
---

# Story readiness

A story is ready when someone who was not in the room could plan it without guessing. The work
is to find each place a planner would have to guess, and get a person to decide it.

## 1. The checks

Read `docs/definition-of-ready.md`. It is this project's list. If the file is missing, use
`docs/agent-work/_templates/definition-of-ready.md` (the kit's default list) and say so in the
refinement file: `Checked against: the kit's default list`.

Give every check one result:

| Result | When |
| --- | --- |
| met | the story states it; quote the words |
| not met | the story is silent, vague or contradicts itself: this becomes a question |
| not applicable | the check cannot apply to this story; say why in a few words |

"Met" needs a quote from the story or an earlier confirmed answer. Your own reading of what the
author probably meant is "not met".

Read the story for these too, whatever the list says:

- **Vague words**: fast, soon, appropriate, user-friendly, flexible, etc., as needed, should
  handle, and similar. Each hides a rule or a number.
- **Hidden plurals**: "the user", "the report", "the status" when the code shows several kinds.
- **Missing other half**: a create with no word on edit or delete, a happy path with no word on
  refusal, a new field with no word on existing records.
- **Contradictions** between title, description, acceptance criteria and attachments.

Ground a question in the code when it helps (`path:line`): what the service does today, the
error format it already returns, whether a field exists. Read narrowly. Never read code to
choose a design; that is the architect's work, later.

## 2. Asking

One question per turn. Order: scope first (what is in, what is out), then rules, then refusals
and failures, then dependencies, then limits such as volume and timing. Within that, the
question that blocks the most goes first.

Shape of a question:

```
Q-03 (of about 6): What happens when the customer has no delivery address?
Why I ask: the story says "show the estimate for the customer's address"; Customer.address is
optional (src/main/java/.../Customer.java:41).
A. Reject with a validation error: the caller must fix the customer first.
B. Return the order without an estimate: the screen shows "not available".
C. Something else: tell me.
Existing behaviour that may guide you: order creation already rejects a missing address
(OrderValidator.java:58).
You can also say "don't know" or name who decides.
```

- Offer two to four real options, each with what it means for the user. No option you invented
  only to fill the list.
- Say why you ask, with the story's words or the code that raised it.
- A default is offered only when the story or the code points to one, and it is labelled as a
  suggestion.
- Never ask what the story or an earlier answer already settles.
- Keep to what a person in refinement can answer. A question about classes, tables or libraries
  belongs to planning.

## 3. Restating

Turn each answer into one statement a tester could check, in the story's vocabulary:

| The driver says | You record |
| --- | --- |
| "B I guess, just don't show it" | AC-04: When the customer has no delivery address, the order is returned without an estimate and the estimate field is absent. |
| "should be quick" then, asked, "under two seconds for the list" | AC-07: The order list responds within 2 seconds for a customer with up to 500 orders. (The 500 came from a follow-up question.) |
| "shipping team owns that, ask Priya" | Open question Q-05, who can answer: Priya (shipping team) |

Show the statement and wait: `I will record: <statement>. Confirm, or correct it.` Only a
confirmed statement is recorded. If restating needs a detail the driver did not give (the 500
above), that detail is the next question, not your addition.

Record who answered as the driver names them, once per session if it is the same person, and
the date if the driver gives one.

## 4. The verdict

| Verdict | When |
| --- | --- |
| `ready` | every applicable check is met and no question is open |
| `ready with assumptions` | the functional scope is settled; what is open blocks one part at most, has someone who can answer, and the driver confirmed the story may start without it |
| `needs refinement` | the scope or a rule is still unclear, or an open question blocks the whole story |

The verdict is advice to the team. It starts and stops nothing.

## 5. The refinement file

Save it as `refinement-<id>.md` in the scratch folder (`scratch.dir` in `.github/devgent.yml`,
`.scratch/` by default). Keep the headings: the scout reads this file at triage.

```markdown
# Refinement: ORD-142 Delivery estimate on the order

Readiness: ready with assumptions (1 open, blocks one part)
Checked against: docs/definition-of-ready.md
Answers from: Kavya (product owner), 2026-12-10

## Refined story

Outcome: <who needs it, what changes for them>

In scope
- AC-01: <statement a tester could check>

Out of scope
- <what is deliberately not done>

Dependencies
| Provider | What we need | Contract status | Contact | Expected |
| --- | --- | --- | --- | --- |
| Shipping API | estimate by postcode | draft | Priya | sprint 14 |

Decide during development
- <for an idea story: what is left open on purpose, and what is fixed around it>

## Checks

| Check | Result | Evidence |
| --- | --- | --- |

## Answers

| ID | Question | Recorded as | Answered by |
| --- | --- | --- | --- |
| Q-03 | No delivery address? | AC-04 | Kavya |

## Open questions

| ID | Question | Who can answer | Blocks | Suggested default |
| --- | --- | --- | --- | --- |
| Q-05 | Which error does the Shipping API return for an unknown postcode? | Priya (shipping team) | the Shipping client only | none |

## Draft for the tracker

<The refined story as plain text the driver can paste into the story, then one short message
per person who has open questions, ready to send. Nothing was posted.>
```

Contract status is one of `none`, `draft`, `agreed`, `live`. `Blocks` is `the whole story`, one
named part, or `nothing`. Leave out a section that has nothing in it, except `Open questions`:
write `None.` there, so a reader can tell "none" from "forgotten".
