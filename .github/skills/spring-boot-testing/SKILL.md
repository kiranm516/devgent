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
| Manual | What no automated test in this repository can: behaviour across deployed services, production-like data or load | The Test cell says what a person checks and why no test can; QE gets the row. The exception, not a way around a test |

## Choosing a level

- A business rule: unit test. Do not start a Spring context to test an `if`.
- A status code, validation message or error body: web slice.
- A query, transaction boundary, migration or JSON mapping of a real type: integration.
- Anything you believe about another service: contract. A mocked downstream call proves your code
  handles the response you imagined; it does not prove the real contract is compatible.

## An endpoint's scenarios

The plan gives each endpoint scenario a sample request and response under `### SC-nn`. They are
the test's input and its assertion, and QE receives the same samples in the pull request, so a
test that sends something else proves a different thing than QE was told.

- At the web slice or integration level, send the sample request as written: method, path,
  headers, body. A unit test of the rule behind it takes the sample's values as its input.
- Assert the sample response: the status, the content type, and each field of the body the
  scenario is about (`jsonPath`, or a JSON comparison that ignores generated ids and times).
  The status alone is not the scenario.
- Where the service calls another one, stub that service over HTTP with WireMock, at the
  integration level, so the real client, its serialization, its timeout and its error handling
  run. The stub answers what the plan says the other service answers: a 503, a slow response
  (`withFixedDelay`) for the timeout scenario, a body with a field missing. Mocking the client
  class skips all of that and does not count for a downstream scenario.
- Verify the outbound call when the scenario depends on it (`verify(postRequestedFor(...))`):
  the path, and the fields the other service needs.
- Use what the repository already has: WireMock where it is a dependency, else its existing
  stub server (OkHttp's `MockWebServer`). `MockRestServiceServer` is not one: it replaces the
  client's request factory, so nothing goes over HTTP, a timeout never happens, and it does not
  work with `WebClient` or Feign. Adding WireMock where there is none is a dependency change:
  put it in the plan as a decision, do not add it in a slice.

`./devgent sanity` sends the same samples to the service once it runs on the machine, started
by `sanity.start` in `.github/devgent.yml`: a profile that points the clients at WireMock
(standalone, or started by the application in that profile) so no other service is needed. It
is a second check from outside the test suite, not a replacement for the tests.

A stub proves the service handles the answer the plan wrote down. It does not prove the other
service sends that answer: that is a contract test, or a row left for QE.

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
