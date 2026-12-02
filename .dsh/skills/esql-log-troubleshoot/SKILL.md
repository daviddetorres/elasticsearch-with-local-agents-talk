---
name: esql-log-troubleshoot
description: Troubleshoot application logs in the local Elasticsearch stack (bench-case-a/b/c). Use when the user mentions logs, errors, checkout failures, error spikes, alerts, Kibana, ES|QL, or indices named bench-case-*.
---

# ES|QL log troubleshooting

Query local Elasticsearch. Do not guess rows. Do not web search.

## How to query

Use the **es_cli** tool with `operation: esql` and a full ES|QL query you design. If that tool is missing, use **bash** with the Elastic CLI:

```bash
elastic --config-file config/elastic-cli/elasticrc.yml --use-context local-kibana-lab \
  stack es esql query --format txt --query '<your ES|QL>'
```

Use `operation: cat_indices` (or `stack es cat indices`) to list indices when discovery helps.

Index names use hyphens: `bench-case-a`, `bench-case-b`, `bench-case-c`.

## Workflow

Follow **config/deepseek-harness/es-log-error-runbook.md** in this repo (also embedded in the log-troubleshoot persona).

1. Interpret the user task (which index, errors vs warnings, time scope, which service).
2. Run ES|QL on the **log index** (not only `cat_indices`) — errors by service, then sample `message` rows.
3. If the question is time-sensitive and data may not be “now”, establish min/max `@timestamp` before ranking events.
4. Base conclusions only on returned rows; distinguish caller (symptom) vs dependency named in messages (root cause).

## Answer

`PRIMARY_SERVICE: <service.name>` plus one sentence citing the counts or fields you got back.
