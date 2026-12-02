# Local Kibana with agents

Orchestration for **Elasticsearch + Kibana + Ollama + DeepSeek Harness**. 

## Quick start (Docker Compose)

```bash
cp stack.env.example stack.env
./scripts/install-host-deps.sh          # optional: Elastic CLI
# colima start # if using colima
./scripts/compose-up.sh --pull-model --load-cases # --with-kibana to start also Kibana
# ./scripts/compose-up.sh --pull-model --model qwen3:8b  # Example to load other model manually
# python3 scripts/setup_deepseek_harness.py && ./scripts/compose-restart.sh deepseek-harness
```

Harness model picker is driven by [`config/experiment.json`](config/experiment.json) (`qwen3:8b`, `qwen2.5:7b`, …). Re-run `setup_deepseek_harness.py` (or restart the harness container) after editing that file.

| Service | URL |
|---------|-----|
| Kibana | http://127.0.0.1:5601 |
| Elasticsearch | http://127.0.0.1:9200 |
| Ollama | http://127.0.0.1:11434 |
| DeepSeek Harness | http://127.0.0.1:3080 |

Stop: `./scripts/compose-down.sh`

**Config:** `stack.env` in **this repo** (not `local-kibana-stack`). See [stack.env.example](./stack.env.example).

## Documentation

| Doc | Description |
|-----|-------------|
| [Architecture overview](docs/architecture/README.md) | Components and how they connect |
| [Compose stack](compose/README.md) | Service YAML files and lifecycle scripts |

## Scripts

| Script | Purpose |
|--------|---------|
| `scripts/install-host-deps.sh` | Host: Docker hints, Node, `@elastic/cli`, create `stack.env` |
| `scripts/compose-up.sh` | Start ES, Kibana, Ollama, DeepSeek Harness |
| `scripts/compose-down.sh` | Stop Compose stack |
| `scripts/compose-restart.sh` | Restart service(s) with `stack.env` (e.g. harness after setup) |
| `scripts/common.sh` | Wait for ES/Kibana, set `kibana_system` password |
| `scripts/load_benchmark_cases.py` | Bulk-load `fixtures/cases/` into Elasticsearch (after Compose up) |
| `scripts/setup_llm_connector.py` | Ollama GenAI connector + `bench-troubleshoot` Agent Builder agent |
