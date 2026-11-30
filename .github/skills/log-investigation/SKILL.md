---
name: log-investigation
description: How to investigate a reported issue from logs without changing code - intake questions that narrow the search, Dynatrace DQL queries (summary first, then raw rows, then one request end to end), reading the redacted digest from `./devgent logs`, mapping stack traces to code, classifying the cause and writing the bug draft or note. Use for the investigator agent and whenever someone asks why an error happened from logs.
---

# Log investigation

The goal is a root cause with evidence, or a precise statement of what is missing. Pull as few
logs as will answer the question: the less you pull, the less you read and the less sensitive
data moves around.

## 1. Intake: the facts that narrow the search

Take these from the issue report and write them in `report.md` under `## Facts for the search`.
Ask the driver only for those that are missing, in this order:

1. **Correlation id** of a failing request (see `investigation.correlation` in
   `.github/devgent.yml` for its name, header and an example of its format). With it, one query
   finds the whole request. Tell the reporter where to find it if they don't know (an error screen,
   a response header, the browser's network tab).
2. **When**, with the time zone. "Around 2 pm" from someone in India is 08:30 UTC. If the zone is
   unknown, write the assumption down and widen the window. Plain-text logs without a zone are
   read in `investigation.timezone` (UTC unless set); if the digest's Notes say times had no zone,
   check that setting before trusting a window.
3. **Environment** (which cluster, namespace or stage) and **service**, if known.
4. **What was done** (screen, API, steps) and **what was seen** (error text, HTTP status).
5. A business key (order number, account, tenant) to search for when there is no correlation id.
   Keep its value out of `report.md`; refer to it as "the reporter's order".

Also note: did it happen once or repeatedly? To one user or to all? Since when? "Started after
Tuesday's deploy" changes the next query.

## 2. Queries

Write each query in `queries.md` before it runs, with why. Times are UTC. Use the fields your logs
carry: `dt.entity.service` and `k8s.namespace.name` are common; `service.name`,
`k8s.workload.name` and `dt.process.name` are alternatives. Exact DQL templates are in
[dql.md](dql.md).

Order of queries:

1. **Summary**: counts by level and service over the window. A few dozen rows. Shows where the
   errors are without pulling them.
2. **Raw rows**: errors and warnings for the one or two services the summary points at, sorted by
   time, with only the fields needed.
3. **One request end to end**: every line for one correlation id or trace id, any level, any
   service.
4. **Baseline** (when you need to know what is new): the summary or raw-rows query over the same
   length of time before the problem started, saved under `raw/baseline/`. The digest marks
   messages that do not appear in it as `new`.

Size: the Dynatrace UI downloads at most 1,000 rows. A result of exactly 1,000 rows is cut off;
narrow the query (a shorter window, one service, ERROR only) instead of reading what was kept.

### Source: manual

Ask the driver to run the query in Logs (Advanced mode, or a Notebook), then **Download table,
JSON**, saved as `raw/q<n>.json` in the investigation folder. JSON keeps the fields (CSV works,
but flattens them). Then stop and wait for the driver to say it is there.

### Source: dynatrace-mcp

You run the query through the MCP server's tools (`verify_dql` first, then `execute_dql`). The
kit does not see or redact what the server returns, so:

- Run summary queries freely; they return counts, not content.
- Raw-row queries: name the `fields` you need, `limit 200`, and never select payload fields.
- Ask the driver before a query that spans more than a day or more than a few services.
- Record every query in `queries.md` as if it were manual, with its row count.

## 3. Reading the digest

`./devgent logs digest --in <id>` writes `digest.md`. Read it top down:

- **Sources**: one row per file, and a warning if a file looks cut off.
- **Errors and warnings**: one row per kind of message (numbers, ids and times masked), in order of
  first appearance, with a count and an example reference. The first error in time is often the
  cause; the most frequent is often a consequence (retries, cascading failures).
- **Stack traces**: grouped by exception chain and where the innermost exception was thrown.
  Frames in `investigation.app_packages` are marked `<- app`: those are the lines of code to read.
- **Timeline**: counts per time bucket. Look for where the errors start, not where they peak.
- **Requests with errors**: correlation or trace ids that had a problem. `logs trace` one of them.

Then drill down:

```
./devgent logs show --in <id> f2:1534 --context 3   # the record in full, with neighbours
./devgent logs grep --in <id> "Timeout|refused" --level ERROR
./devgent logs trace --in <id> <correlation id>     # one request across services
./devgent logs digest --in <id> --around 2026-11-30T08:31:00Z --window 5m --id <correlation id>
```

## 4. From logs to code

- For each `<- app` frame, open the file and line. Read what the code was doing and what it logs
  on the paths around it.
- A missing log line is evidence only if the code logs at that point at that level, and the
  correlation id reaches that service (message queues and async jobs often drop it).
- Check configuration that differs by environment (`application-<env>.yml`, feature flags) before
  calling something a code bug.
- Recent changes: `git log --since=<date> -- <path>` on the files involved, if the problem started
  at a known time.

## 5. Classification

Pick one, with the reason:

| Class | Typical evidence |
| --- | --- |
| product bug | the code does the wrong thing for valid input; the stack points at app code |
| configuration or environment | wrong URL, credentials, certificate, timeout, missing flag, a dependency down |
| data | the code is right but the record it read is inconsistent or missing |
| test script or test environment | the test did something a real user cannot, or the environment was mid-deploy |
| requirement gap | the code does what it was built to do; the expectation differs |
| duplicate | the same signature as a known issue (say which) |
| not a defect | expected behaviour (validation, authorization) |
| need more information | the logs cannot decide it; say exactly what would |

## 6. Report

Fill `report.md`. Observed facts cite `f2:1534` or `path:line`; inferences say what they rest on.
Confidence: high when the logs show the failure and its cause, medium when they show the failure
and the code explains it, low otherwise.

The bug draft must stand on its own for someone who never saw the logs: what failed, where, when,
how often, the evidence, the suspected code, and how to reproduce if known. Never include customer
data, tokens or payloads; give timestamps, services, correlation ids and error text instead.
