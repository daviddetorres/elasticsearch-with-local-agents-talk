# Docker Compose

Four containers on one network: **Elasticsearch**, **Kibana**, **Ollama**, **DeepSeek Harness**. YAML files live here; lifecycle scripts live in [`../scripts/`](../scripts/).

## File map

| File | Purpose |
|------|---------|
| [docker-compose.yml](./docker-compose.yml) | Project name, `include` of services, shared network + volumes |
| [elasticsearch.yaml](./elasticsearch.yaml) | Single-node ES, healthcheck, persistent `es-data` |
| [kibana.yaml](./kibana.yaml) | Kibana → ES; encryption keys from env |
| [ollama.yaml](./ollama.yaml) | Ollama API; persistent `ollama-data` for models |
| [deepseek-harness.yaml](./deepseek-harness.yaml) | Node image, mounts lab + entrypoint, publishes :3080 |
| [dsh-entrypoint.sh](./dsh-entrypoint.sh) | Harness container bootstrap then `dsh web` |

**Environment:** [`../stack.env.example`](../stack.env.example) → copy to **`../stack.env`** (repo root). 

## Scripts (../scripts)

### `compose-up.sh`

1. Loads **`../stack.env`** as Compose `--env-file`.
2. Uses **`../scripts/common.sh`** for `wait_for_es`, `set_kibana_system_password`, `wait_for_kibana`.
3. Sets **`LAB_DIR`** to this repo (harness **`/workspace`** mount).
4. **Phase A:** `up -d elasticsearch ollama` → set `kibana_system` password.
5. **Phase B:** `up -d` (Kibana + deepseek-harness).
6. Optional **`--pull-model`**, **`--load-cases`** (runs `load_benchmark_cases.py` + Kibana data views).
7. Optional **`LLM_SETUP=true`** or **`--agent-builder`** → `setup_llm_connector.py` (Ollama GenAI connector + Agent Builder agent; requires Kibana).

### `compose-down.sh`

`docker compose down` using the same compose file and **`../stack.env`**.

### `install-host-deps.sh`

Creates **`../stack.env`** from `stack.env.example`; optional DSH setup via `setup_*.py` in **`../scripts/`**.

## Quick start

```bash
cp stack.env.example stack.env
./scripts/compose-up.sh --pull-model
```

Stop: `./scripts/compose-down.sh`

## Requirements

- Docker Compose **v2.20+** (`include` in root file). Colima + Homebrew: `brew install docker docker-compose` (scripts use `docker compose` or `docker-compose`).
- Harness bootstrap expects **`scripts/setup_*.py`** and **`config/deepseek-harness/`** under this repo.
