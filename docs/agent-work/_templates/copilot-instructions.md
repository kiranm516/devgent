# Repository conventions

<!-- Fill the TODO values when this kit is installed in a service repository. Keep this file
short: procedures belong in .github/skills, checks belong in scripts. -->

## Stack

- Java TODO (e.g. 21), Spring Boot TODO (e.g. 3.x), Gradle wrapper (`./gradlew`).
- Data store: TODO (`none`, or the database and its migration tool, e.g. PostgreSQL with Flyway
  in `src/main/resources/db/migration`).

## Commands

- Full verification: `./gradlew check --console=plain -q`
- One test class: `./gradlew test --tests '*OrderServiceTest' --console=plain -q`
- Workflow gates, as CI runs them: `./devgent check`

The build pipeline is the authority for compilation, tests, formatting, static analysis and secret
scanning. Run it quietly and report the exact command with its final result lines word for word.
When it fails, add the failing tests' output and read the report under `build/reports/`; do not
paste the whole log.

## Layering

- `controller` -> `service` -> `repository` / `client`. No skipping, no calls back up.
- Controllers map and delegate; business rules live in services; entities never leave the service layer.
- Request and response types are DTO records.
- Outbound HTTP lives in `client` packages, with explicit timeouts.

## Error handling

- One `@RestControllerAdvice` maps exceptions to the service's error format: TODO (cite the class).
- Never return stack traces, SQL errors or downstream response bodies to callers.

## Tests

- JUnit 5 and AssertJ. Levels and rules: the `spring-boot-testing` skill.
- Tests ship in the same commit as the code they prove.

## Observability

How to follow one request through the logs (the investigator reads this; the field and pattern
themselves go in `investigation.correlation` in `.github/devgent.yml`):

- Correlation id: TODO (name; created by which service; one per request or per user action).
- Carried in: TODO (HTTP header, message header on queues).
- Lost at: TODO (e.g. batch jobs, third-party callbacks), or "nowhere known".
- Environments in Dynatrace: TODO (e.g. UAT = namespace `orders-uat`).

## Commits

- One commit per slice, with the trailer `Slice: S-nn`.
- Every commit an agent writes ends with the AI trailer lines `./devgent status` prints
  (`AI-Codegen: true` by default; a second line can name the agent). A commit written by hand
  does not.
- No unrelated formatting, dependency upgrades or refactoring in a slice.
