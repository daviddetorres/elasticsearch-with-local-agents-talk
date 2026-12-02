# Runbook — application log errors in Elasticsearch (lab)

Use with **es_cli** on indices `bench-case-a`, `bench-case-b`, `bench-case-c`. Goal: find **PRIMARY_SERVICE** (root cause `service.name`), not cluster health or unrelated system indices.

## What counts as evidence

| Source | Use for |
|--------|---------|
| **ES\|QL** on the user’s log index | Error counts, `service.name`, `message`, `response.status_code`, `@timestamp` |
| **`{"index":"bench-case-a"}`** (no query) | Default probe: errors grouped by `service.name` |
| **`cat_indices`** | Confirm the log index exists — **not** document-level errors |

**Ignore:** Elastic CLI lines like `Warning: using plaintext HTTP…` — not application errors.  
**Ignore:** `.internal.*`, `.ds-*`, Kibana/system indices when answering about **bench-case-*** logs.

## ES|QL rules (not SQL)

- Chain with ` | `; aliases are `STATS n = COUNT(*)`, never `count(*) as n`.
- Strings use double quotes; fields use dots: `log.level`, `service.name`.

## Investigation sequence

Run **at least two** es_cli calls before answering: (1) rank errors, (2) read sample messages or time window.

### 1. Confirm index (optional)

```json
{"operation":"cat_indices","index":""}
```

Only check that `bench-case-*` appears. Then continue with ES|QL on the index the user named.

### 2. Error volume by service (required)

Index-only default:

```json
{"index":"bench-case-a"}
```

Or explicit ES|QL:

```json
{
  "index": "bench-case-a",
  "operation": "esql",
  "query": "FROM bench-case-a | WHERE log.level == \"error\" | STATS n = COUNT(*) BY service.name | SORT n DESC | LIMIT 20"
}
```

### 3. Data time range (when user asks “when” or data is not live)

```json
{
  "index": "bench-case-a",
  "operation": "esql",
  "query": "FROM bench-case-a | STATS min_ts = MIN(@timestamp), max_ts = MAX(@timestamp), total = COUNT(*), errors = COUNT(*) WHERE log.level == \"error\""
}
```

Optional bucket:

```json
{
  "index": "bench-case-a",
  "operation": "esql",
  "query": "FROM bench-case-a | WHERE log.level == \"error\" | STATS n = COUNT(*) BY bucket = DATE_TRUNC(30 minutes, @timestamp) | SORT bucket DESC | LIMIT 20"
}
```

### 4. Sample error rows (required for root cause)

```json
{
  "index": "bench-case-a",
  "operation": "esql",
  "query": "FROM bench-case-a | WHERE log.level == \"error\" | KEEP @timestamp, service.name, response.status_code, message | SORT @timestamp DESC | LIMIT 15"
}
```

Read **`message`** for upstream dependency names (e.g. another service in the text). The service with the **most** ERROR lines is often a **symptom** (caller), not the **root cause** (failing dependency named in messages).

### 5. If ES|QL fails

Read the parsing hint in the tool output. Retry with simpler syntax (step 2 template). Do **not** answer from imagination.

## Answer format

After query rows support your conclusion:

```text
PRIMARY_SERVICE: <service.name from evidence>
One sentence citing fields/values from the last relevant query (counts, status codes, message text).
```

- `<service.name>` must appear in **ES|QL result rows** or be the upstream named in **`message`** when the failing tier does not log errors itself.
- Do not answer `PRIMARY_SERVICE` with an index name from `cat_indices`.

## Case B (`bench-case-b`) — Kubernetes OOM

Mixed **logs** and **metrics** in one index. Use `event.dataset` / `metricset.name`:

- **Usage ramp:** `metricset.name == "container"` → `kubernetes.container.memory.usage.bytes` by `kubernetes.deployment.name`
- **Limits (KSM):** `metricset.name == "state_container"` → `kubernetes.container.memory.limit.bytes`
- **OOM reason:** `kubernetes.container.status.last_terminated.reason == "OOMKilled"` (kubelet logs or state metrics)
- **App errors:** still use `log.level == "error"` and `service.name`; root cause is often **cart-db** despite **cart** having more ERROR rows

## Common mistakes (lab)

| Mistake | Fix |
|---------|-----|
| Only `cat_indices`, then guess | Run ES|QL on log documents |
| Treat HTTP warning as app error | Ignore; query `log.level == "error"` |
| Pick top error-count service as root cause | Inspect messages for upstream / dependency |
| SQL-style `stats … as` | Use `STATS alias = COUNT(*)` |
