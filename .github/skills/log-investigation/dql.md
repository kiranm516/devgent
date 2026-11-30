# DQL templates

Replace the times, service and ids. Times are UTC. If Dynatrace rejects the `from:`/`to:` form,
delete those two arguments and set the same timeframe in the UI's time picker. If a function
is rejected, drop that line, run the rest and note it in `queries.md`.

Field names vary by setup. Check one record first if unsure: run the raw-rows query with
`| limit 1` and no `fields` line.

## 1. Summary: where are the problems?

```dql
fetch logs, from: toTimestamp("2026-11-30T08:15:00Z"), to: toTimestamp("2026-11-30T08:45:00Z")
| filter k8s.namespace.name == "orders-uat"
| filter loglevel == "ERROR" or loglevel == "WARN"
| summarize count = count(), first = min(timestamp), last = max(timestamp), by: {loglevel, dt.entity.service}
| sort count desc
```

Per message, for one service (the first 120 characters group similar messages):

```dql
fetch logs, from: toTimestamp("2026-11-30T08:15:00Z"), to: toTimestamp("2026-11-30T08:45:00Z")
| filter dt.entity.service == "SERVICE-0123456789ABCDEF"
| filter loglevel == "ERROR" or loglevel == "WARN"
| summarize count = count(), first = min(timestamp), by: {loglevel, message = substring(content, from: 0, to: 120)}
| sort first asc
```

Errors over time (where does it start?):

```dql
fetch logs, from: toTimestamp("2026-11-30T07:00:00Z"), to: toTimestamp("2026-11-30T10:00:00Z")
| filter k8s.namespace.name == "orders-uat" and loglevel == "ERROR"
| summarize count = count(), by: {bin(timestamp, 5m), dt.entity.service}
```

## 2. Raw rows for the services that look wrong

```dql
fetch logs, from: toTimestamp("2026-11-30T08:25:00Z"), to: toTimestamp("2026-11-30T08:40:00Z")
| filter dt.entity.service == "SERVICE-0123456789ABCDEF"
| filter loglevel == "ERROR" or loglevel == "WARN"
| fields timestamp, loglevel, dt.entity.service, k8s.pod.name, trace_id, content
| sort timestamp asc
| limit 1000
```

Add the correlation field (`investigation.correlation.field`) to `fields` if it is a separate
attribute. If the result has exactly 1,000 rows, shorten the window or filter more.

## 3. One request end to end

When the correlation id is an attribute (`investigation.correlation.field`):

```dql
fetch logs, from: toTimestamp("2026-11-30T08:00:00Z"), to: toTimestamp("2026-11-30T09:00:00Z")
| filter txn.id == "TXN-EXAMPLE-0001"
| sort timestamp asc
```

When it is only inside the message text:

```dql
fetch logs, from: toTimestamp("2026-11-30T08:00:00Z"), to: toTimestamp("2026-11-30T09:00:00Z")
| filter contains(content, "TXN-EXAMPLE-0001")
| sort timestamp asc
```

Searching message text is slower: keep the window short. With a Dynatrace trace id, filter on
`trace_id == "..."` instead.

## 4. By business key, when there is no correlation id

```dql
fetch logs, from: toTimestamp("2026-11-30T08:15:00Z"), to: toTimestamp("2026-11-30T08:45:00Z")
| filter k8s.namespace.name == "orders-uat"
| filter contains(content, "ORDER-EXAMPLE-42")
| fields timestamp, loglevel, dt.entity.service, trace_id, content
| sort timestamp asc
| limit 200
```

Then take the correlation or trace id from the failing lines (`./devgent logs digest` lists them
under "Requests with errors") and run query 3 for it.

## 5. Baseline

Run query 1 or 2 again over a healthy window of the same length (the same time the day before,
or just before the problem started) and save it under `raw/baseline/`.
