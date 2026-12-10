# Definition of ready

<!--
What a story needs before this team plans and builds it. The refiner agent checks a story
against this list and asks about everything that is not met.
This is the kit's default list. To make it yours, copy it to `docs/definition-of-ready.md`
(the onboarder does this and asks you about each line) and change it there: add your team's
checks, delete the ones you do not hold stories to. Keep one check per row.
Delete this comment in your copy.
-->

| Check | A story meets it when |
| --- | --- |
| Outcome | it says who needs the change and what is different for them afterwards |
| Functional scope | every behaviour is an acceptance criterion a tester could check: the input, the rule, the result |
| Out of scope | it names what is deliberately not done, where a reader could expect it |
| Refusals and failures | for each that can happen, it says what the caller sees: invalid input, not allowed, not found, a downstream system failing, the same request twice |
| API contract | for a new or changed endpoint: who may call it, the request and response fields, and which of them are required |
| Data | new or changed stored fields are named, and it says what happens to existing records |
| Dependencies | each other team's API, event or decision is named with its contract status (none, draft, agreed, live), a contact, what can be built without it, and whether that part ships behind a feature flag until the dependency is live |
| Limits | volume, response time, audit or sensitive-data constraints are stated as numbers or rules where they matter |
| No vague wording | no "fast", "appropriate", "etc.", "as needed": each is replaced by a rule or a number |
| No open questions | none is open, or each has someone who can answer and says what it blocks |
| Left open on purpose | for an idea story: what will be decided during development is listed, with what is fixed around it |

## Team additions

<!-- Your own checks, in the same shape. For example:
| Design | the screen design is linked and approved |
| Test data | a test account or data set for acceptance is named |
-->

| Check | A story meets it when |
| --- | --- |
