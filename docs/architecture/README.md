# Architecture overview

This folder is the **conceptual map** for the local Kibana stack project: what runs on your machine, what each piece does, and how traffic flows when you benchmark **log troubleshooting** with a local open-weights model.

Operational how-tos stay in the [lab README](../../../local-kibana-stack/README.md).  Here we only explain the building blocks and how they plug together.

## What you are building toward

You want a **repeatable local lab** where:

1. **Elasticsearch** holds synthetic (or real) log data you can query with **ES|QL**.
2. **Kibana** is the UI on the same cluster (Discover, dashboards, and optionally Agent Builder).
3. **Ollama** serves a **local open-weights** model on your machine (no cloud API required for inference).
4. **DeepSeek Harness** (`dsh`, [deepseek-harness](https://github.com/deepseek-ai/deepseek-harness)) is the **orchestrator**: it drives the chat loop, calls the model, runs tools (ES|QL against Elasticsearch), and keeps traces for benchmarks.
5. **Elastic CLI** (`elastic`, [@elastic/cli](https://www.npmjs.com/package/@elastic/cli)) is the **official client** exposed to the harness as the **`es_cli`** plugin—all ES|QL goes through `elastic stack es esql query`.

The benchmark question is: *can a small local model, with the right harness and prompts, find the right failing service in log data?* Ground truth and scoring live in the lab repo; the architecture below is what makes that experiment possible.

## High-level picture

```mermaid
flowchart TB
  U[You: prompts and review]
  DSH[DeepSeek Harness: tool loop]
  OLL[Ollama: local model]
  CLI[Elastic CLI]
  KB[Kibana]
  ES["Elasticsearch: ESQL"]

  U --> DSH
  DSH -->|chat API| OLL
  OLL -->|completions| DSH
  DSH -->|es_cli| CLI
  CLI --> ES
  U -->|browser| KB
  KB --> ES
```

**Important split:** For benchmark paths, the **harness runs ES|QL via Elastic CLI** (`es_cli` tool). Kibana is still part of the stack (same cluster, same credentials) but is not required for every scored run. **Agent Builder** in Kibana (Ollama GenAI connector) is a second orchestration surface—documented in the lab README—not the default harness loop in this overview.

## Components

### Elasticsearch

**Role:** System of record for log documents and the query engine.

- Stores benchmark indices such as `bench-case-a`, `bench-case-b`, and `bench-case-c`.
- Answers **ES|QL** via the query API (in this project, typically `http://127.0.0.1:9200/_query` with basic auth).
- Does not run the LLM; it only returns aggregated or raw rows the model must interpret.

**In one sentence:** Elasticsearch is where truth lives; the investigator must query it, not invent counts.

### Kibana

**Role:** Web front end and platform services on top of the same Elasticsearch cluster.

- Default local URL: `http://127.0.0.1:5601` (see `stack.env` in the lab).
- Lets you inspect indices, run Discover/Lens, and (when `LLM_SETUP=true`) register a GenAI connector and use **Agent Builder** so orchestration happens *inside* Kibana instead of in `dsh`.
- Shares credentials and cluster state with Elasticsearch; it is not a separate database.

**In one sentence:** Kibana is how humans (and optionally in-product agents) interact with the cluster; ES|QL benchmarks can bypass Kibana and still hit the same data.

### Ollama

**Role:** Local **model server** for open-weights checkpoints (Llama, Qwen, DeepSeek-derived tags, and others you `ollama pull`).

- Listens on the host (default `http://127.0.0.1:11434`).
- Exposes an **OpenAI-compatible** HTTP API so harnesses and scripts do not need vendor-specific SDKs for chat completions.
- Runs inference on CPU or GPU; model choice and latency drive benchmark results in Phase 2–3 of this project.

**In one sentence:** Ollama is the brain on your laptop; it proposes queries and conclusions but does not execute ES|QL unless something else (harness tool, shell script, or Kibana) runs them.

### DeepSeek Harness (`dsh`)

**Role:** **Orchestrator** for agentic troubleshooting—the piece that replaces “you paste curl output into chat” with an automated tool loop.

- Maintains conversation state, system prompts, and **tool definitions** (presets under `config/deepseek-harness/`): **`es_cli`** (Elastic CLI via `plugins/es-cli.js`).
- Calls **Ollama** for each model turn; when the model requests a tool, the harness executes it and feeds results back until the task finishes or limits are hit.
- Can run **headless** for scored benchmarks (`benchmark_deepseek_harness.sh`) or **web UI** for interactive tries (`deepseek_harness_web.sh`) in the lab repo.
- Project-local config is rooted at `.dsh-benchmark/` (`DSH_HOME`) so global harness state does not collide with other projects.

**In one sentence:** DeepSeek Harness is the conductor—Ollama plays, Elasticsearch is the instrument, and `dsh` decides when to query and what the model sees next.

### Elastic CLI

**Role:** Official command-line interface to Elasticsearch (and Kibana) for humans, CI, and agents.

- Installed on the host (`npm install -g @elastic/cli`); not inside the Docker stack.
- The lab generates a **project-local context** (`config/elastic-cli/elasticrc.yml`, gitignored) from `stack.env` via `setup_elastic_cli_context.py`.
- The **`es_cli`** harness plugin runs `elastic --config-file … --use-context local-kibana-lab stack es …` (see `config/deepseek-harness/plugins/es-cli.js`).
- **`es_cli` tool** (DeepSeek Harness): `operation: esql` + `query` runs `stack es esql query --format txt`; `operation: cat_indices` lists indices for discovery.

**In one sentence:** Elastic CLI is the supported path for agent ES|QL; the orchestrator invokes it as the **`es_cli`** tool.

See [Elastic CLI setup in the lab](../../config/elastic-cli/README.md).

## How they connect (typical benchmark path)

| Step | From | To | What happens |
|------|------|-----|----------------|
| 1 | You | `dsh` | Start stack, load cases, run benchmark or open web UI |
| 2 | `dsh` | Ollama | Chat completion: system prompt + user task + prior tool results |
| 3 | Ollama | `dsh` | Assistant message, optionally **tool calls** (e.g. `es_cli`) |
| 4 | `dsh` | Elasticsearch | Execute ES|QL via **`es_cli`** (Elastic CLI); return tabular text to the model |
| 5 | Loop | 2–4 | Repeat until the model answers (e.g. `PRIMARY_SERVICE: …`) |
| 6 | Harness / scripts | `reports/` | Traces and scores compared to ground truth (harness does not read ground truth during the run) |

Parallel human path: browser → **Kibana** → same **Elasticsearch** indices for visual validation, without going through Ollama.

## Boundaries (what each layer must not do)

| Layer | Should | Should not |
|-------|--------|------------|
| **Elasticsearch** | Store logs; answer ES|QL | Call LLMs or interpret “root cause” |
| **Kibana** | Visualize; optional in-product agents | Replace the harness for Pattern 5 benchmarks unless you explicitly configure Agent Builder |
| **Ollama** | Generate text and structured tool calls | Execute queries or access the cluster without a caller |
| **DeepSeek Harness** | Tool loop, policy, logging | Store primary log data (that stays in ES) |
| **Elastic CLI** | Talk to ES/Kibana with typed commands | Run LLM inference or replace the harness |

## Other orchestrators in this repo (context only)

The lab compares several **patterns** (desktop script, IDE agent, Kibana Agent Builder, `dsh`, Deep Agents Code). This document centers on **Elasticsearch + Kibana + Ollama + DeepSeek Harness** because that is the stack you asked to grow first. For side-by-side taxonomy and sequence diagrams.

## Running everything (Compose)

```bash
./scripts/install-host-deps.sh
./scripts/compose-up.sh --pull-model
```

Details: [compose/README.md](../../compose/README.md).

## Next steps (not in this doc yet)

Future docs in this folder might cover: harness preset anatomy, benchmark phases, and wiring Ollama into Kibana Agent Builder. 
