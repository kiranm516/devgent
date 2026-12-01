---
name: spring-boot-testing
description: How to choose test levels and write tests in a Java / Spring Boot service - unit, web slice, integration, contract, and mutation testing. Use when writing a plan's test matrix, implementing a slice's tests, or reviewing test quality.
---

# Spring Boot testing

Pick the smallest set of tests that proves the risk. Each scenario in the plan maps to one level
and one named test before any code is written.

| Level | Proves | Approach |
| --- | --- | --- |
| Unit | Domain and service rules, edge cases | JUnit 5, AssertJ, Mockito where useful. No Spring context. |
| Web slice | HTTP mapping, validation, status codes, error bodies | `@WebMvcTest` with MockMvc; mock the service |
| Integration | Wiring, serialization; persistence and transactions if the service has a data store | `@SpringBootTest`; Testcontainers for the real database or broker the service uses |
| Contract | Assumptions about another service | OpenAPI or schema validation; consumer and provider contract tests where they exist |

## Choosing a level

- A business rule: unit test. Do not start a Spring context to test an `if`.
- A status code, validation message or error body: web slice.
- A query, transaction boundary, migration or JSON mapping of a real type: integration.
- Anything you believe about another service: contract. A mocked downstream call proves your code
  handles the response you imagined; it does not prove the real contract is compatible.

## What to read for one class

Writing tests for one class, read in this order and stop when you can write the test:

1. The class under test.
2. Only the signatures of the collaborators it calls (constructor parameters and the methods
   used), not their bodies.
3. One existing test as the pattern: same package and level first, else the nearest package in
   the module. Copy its structure: base class, annotations, fixtures and builders, naming,
   assertion style. Do not read a second one.

No test at that level anywhere: use the table above and the conventions' `## Tests` section, and
say so. Needing a file beyond these is worth one line in the report saying why.

## Writing them

- Name tests after the behaviour: `rejectsOrderWithoutCustomerId`, not `testCreate2`.
- Assertions come from the plan's scenarios. Do not derive expected values by running the
  implementation and pasting what it returned.
- One behaviour per test. Assert the outcome (status, body, stored state, published event), not
  that a mock was called, unless the call is the behaviour.
- Cover the failure paths in the scenario table, not only the happy path.
- No `Thread.sleep`; use Awaitility for asynchronous flows. No dependence on test order, wall
  clock (inject a `Clock`) or shared mutable state.
- Do not use an in-memory database to prove behaviour of a different production database.
- Test data is synthetic. Never production data, real credentials or real customer identifiers.

## Red first

Run each new test before the code it proves exists, and report the result.

- A test for **new or changed behaviour** must fail, and for the right reason: the assertion,
  not a compile error or a missing bean. A test that passes before the change proves nothing.
- A test that **pins existing behaviour** (written before a refactor, or for a class that had no
  tests) must pass on the unchanged code. If it fails, you found a defect or misread the
  behaviour: stop and report it; do not adjust the assertion until it passes.

Before changing a class, run the tests it already has and note the result. A test that already
fails is reported, not fixed in passing or deleted.

## Running

Use the repository's own commands (see `.github/copilot-instructions.md`), for example
`./gradlew test --tests '*OrderServiceTest'` for one class and `./gradlew check` for the full
verification. Report the exact command and its real result.

## Test quality

Line coverage is a diagnostic only. Run mutation testing (PIT, `./gradlew pitest` where
configured) on the classes a slice changed: a surviving mutant in changed code is a test that
would not notice the behaviour breaking. Tests ship in the same slice as the code they prove and
are reviewed, but do not count toward the slice's line cap.

The existing build pipeline is the authority for compilation, tests, formatting, static analysis
and secret scanning. Run and explain those checks; never replace or weaken them.
