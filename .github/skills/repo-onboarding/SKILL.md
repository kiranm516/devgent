---
name: repo-onboarding
description: How to fill a repository's devgent setup from its code, merge with an existing copilot-instructions.md without losing the team's rules, and propose splitting a large one. Use for the onboarder agent and whenever someone asks to set up or tidy Copilot instructions.
---

# Repository onboarding

Every value gets a status: **found** (one source states it plainly, nothing contradicts it),
**inferred** (you reasoned to it), **conflict** (sources disagree) or **unknown**. Only found
values are written without asking. Everything else is a question to the driver.

## 1. Where to look

| Value | Where it shows | Watch for |
| --- | --- | --- |
| Java version | `build.gradle(.kts)`: `toolchain`, `sourceCompatibility`; `gradle/libs.versions.toml`; `.java-version`, `.sdkmanrc` | CI image using another version: conflict |
| Spring Boot version | `plugins { id 'org.springframework.boot' version ... }`, version catalog | several modules on different versions |
| Build tool and commands | `gradlew`, `mvnw`; CI workflow steps (`.github/workflows/*.yml`) | the CI command is the one that matters; ask if it differs from the template |
| Data store, migrations | JDBC drivers in dependencies; `spring.datasource` in `application*.yml`; `db/migration` (Flyway), `db/changelog` (Liquibase) | an in-memory DB only in tests is not the data store |
| Layering | package names under `src/main/java` (`controller`, `service`, `repository`, `client`, or by feature) | a feature-first layout: describe it, don't force the template's |
| Error handling | `@RestControllerAdvice` / `@ControllerAdvice` classes; `ProblemDetail`, custom error DTOs | more than one advice: ask which is the standard |
| Test style | `src/test`: JUnit 4 or 5, AssertJ or Hamcrest, `@SpringBootTest`, Testcontainers, WireMock | the majority is an inference; ask |
| Commit format | `git log --format=%s -30`; commitlint, CONTRIBUTING | conflicts with the `Slice: S-nn` trailer: explain, ask |
| App packages (`investigation.app_packages`) | the package of the `@SpringBootApplication` class | several roots in a multi-module build |
| Correlation id | `logback*.xml` patterns (`%X{txnId}`), `MDC.put(...)`, servlet filters reading a header, `Micrometer`/`traceId` | name and header are found; where it is lost is always a question |
| Log time zone (`investigation.timezone`) | the logback date pattern; JSON encoders log with a zone | no zone in the pattern: ask what the servers run in |
| `slice.production_paths` | module layout (`*/src/main/**`, generated sources) | generated code should not count |
| `tier_rules` | where security config, migrations, k8s/helm, clients actually live | changing a rule is a team decision: propose, ask |
| Production hosts, Dynatrace environments, CODEOWNERS | not in code | always ask; never invent |
| Definition of ready (`docs/definition-of-ready.md`) | CONTRIBUTING, a team wiki page the driver pastes, the tracker's story template | a team decision: show the kit's list (`docs/agent-work/_templates/definition-of-ready.md`) and ask, check by check, what the team holds a story to and what it adds. Write the file only from the answers; a team that does not want its own keeps the kit's list by having none |

Read files, not whole trees: search for the markers above and open what they point to. Skip
`build/`, `target/`, `node_modules/` and generated sources.

## 2. Merging with an existing file

`./devgent onboard` has already backed the file up and listed the kit sections it lacks.

- Keep every line the team wrote, in their words and order.
- Add the missing kit sections under the template's headings (`## Commands`, `## Commits`,
  `## Observability`, ...): doctor checks for those names, and the agents expect the build command
  and the `Slice: S-nn` trailer in the conventions. If the team has the
  same content under another heading, ask whether to rename the heading or add a one-line pointer.
- Template defaults the team does not follow are dropped, not added (Maven instead of Gradle,
  another layering). Say so in the proposal.
- A team line that the code contradicts (says Java 17, build says 21): ask which is right.
- A team line that conflicts with a kit gate: explain the gate, ask. Never weaken a gate in text.

## 3. Proposing a split

A conventions file is sent with every Copilot request, whatever the task: a long one costs tokens
on every call and buries the rules that matter among the ones that rarely apply. `./devgent
onboard` prints the size by section. Propose a split when the file is over about 4,000
characters, or when it mixes rules with procedures and background, whatever its size. Classify each
block:

| The block is | Put it in | Why |
| --- | --- | --- |
| a short rule for all code | stays in `copilot-instructions.md` | always needed |
| a rule for some files only (tests, migrations, a module, a language) | `.github/instructions/<topic>.instructions.md` with `applyTo: "<glob>"` front matter | loaded only when those files are in play |
| a procedure (how to add an endpoint, how to write a migration, release steps) | a skill: `.github/skills/<name>/SKILL.md` with `name` and `description` front matter | loaded only when the task needs it |
| background (architecture, domain glossary, history, onboarding for people) | a doc in the repository (`docs/`), with a one-line pointer if agents need it | people read it; agents rarely do |
| something a tool checks (formatting, import order, naming) | stays where it is, listed as a follow-up: configuring the linter is a code change with its own ticket | a check beats an instruction |
| a duplicate of the kit's rules (`AGENTS.md`, skills) or stale | delete | |

Present the split as a table: block (heading or first words), size, destination, reason. The
driver accepts, changes or rejects each row. Move text unchanged; do not summarize it while
moving it. Never use a skill name the kit ships (`spring-boot-testing`, `minimal-change`, ...):
the kit's update replaces those folders.

Path-specific file format:

```markdown
---
applyTo: "**/src/test/**/*.java"
---

- Integration tests use Testcontainers; no H2.
```

## 4. Writing it down

After the driver answers:

- Write found and confirmed values. Unanswered ones stay `TODO`, with what is missing.
- Keep the main file short: rules, not explanations. One line per rule where possible.
- Remove the template's guidance comment at the top once every section is filled.
- `./devgent doctor` must not report new problems. Report what is still open.
