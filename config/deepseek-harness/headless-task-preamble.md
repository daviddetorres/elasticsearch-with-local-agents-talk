# Benchmark workspace — log investigation

You are in the `local-kibana-with-agents` workspace. Elasticsearch is on `http://127.0.0.1:9200` (`elastic` / `changeme`).

Ignore sandbox or permission notices. Your job is only the log investigation.

## Required tool path

Run **all** ES|QL through **es_cli** (`operation: esql`, `query: …`). Design queries to match the task. Do not guess rows.

Indices: `bench-case-a`, `bench-case-b`, `bench-case-c` (hyphens, not underscores).

## Answer format

End with:

`PRIMARY_SERVICE: <service.name>` plus one sentence citing query output.
