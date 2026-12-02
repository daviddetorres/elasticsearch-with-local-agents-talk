#!/usr/bin/env bash
# Start the local agent lab via Docker Compose (ES → Kibana + DeepSeek Harness + Ollama).
#
# Phased startup:
#   1. Elasticsearch + Ollama
#   2. deepseek-harness (+ Kibana unless --no-kibana or COMPOSE_UP_KIBANA=false)
#   3. Optional: ollama pull (--pull-model), benchmark indices (--load-cases)
#   4. Optional: Agent Builder Ollama connector (LLM_SETUP=true or --agent-builder)
#
# Config: stack.env in this repo (copy from stack.env.example).
set -euo pipefail

# --- Paths exported for Compose volume interpolation ---

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export AGENTS_DIR="${REPO_ROOT}"   # dsh-entrypoint.sh mount
export LAB_DIR="${REPO_ROOT}"      # harness /workspace mount

# shellcheck source=common.sh
source "${REPO_ROOT}/scripts/common.sh"

# --- CLI defaults ---

PULL_MODEL=false
LOAD_CASES=false
WITH_AGENT_BUILDER=false
WITH_KIBANA=""
OLLAMA_MODEL_CLI=""
COMPOSE_FILE="${REPO_ROOT}/compose/docker-compose.yml"
ENV_FILE="${REPO_ROOT}/stack.env"

usage() {
  echo "Usage: $0 [--pull-model] [--load-cases] [--agent-builder] [--model <ollama-tag>] [--no-kibana] [--with-kibana]"
  echo "  --pull-model   ollama pull OLLAMA_MODEL into the Ollama container (see stack.env / config/experiment.json)"
  echo "  --model <tag>  override OLLAMA_MODEL for this run (e.g. qwen3:8b)"
  echo "  --load-cases   run scripts/load_benchmark_cases.py after the stack is up (skips cases with no generator)"
  echo "  --agent-builder  LLM_SETUP=true, start Kibana, pull Agent Builder model, run setup_llm_connector.py"
  echo "  --no-kibana    skip Kibana (saves RAM; dsh + ES|QL lab still works). Default: stack.env COMPOSE_UP_KIBANA or true"
  echo "  --with-kibana  start Kibana even if COMPOSE_UP_KIBANA=false"
  exit 1
}

# --- Parse flags ---

while [[ $# -gt 0 ]]; do
  case "$1" in
    --pull-model) PULL_MODEL=true; shift ;;
    --load-cases) LOAD_CASES=true; shift ;;
    --agent-builder) WITH_AGENT_BUILDER=true; shift ;;
    --no-kibana) WITH_KIBANA=false; shift ;;
    --with-kibana) WITH_KIBANA=true; shift ;;
    --model)
      [[ $# -lt 2 ]] && usage
      OLLAMA_MODEL_CLI="$2"
      shift 2
      ;;
    -h|--help) usage ;;
    *) echo "Unknown option: $1"; usage ;;
  esac
done

# --- Step 1: stack.env (needed for Colima RAM defaults and Compose) ---

if [[ ! -f "${ENV_FILE}" ]]; then
  echo "Missing ${ENV_FILE}. Run: cp ${REPO_ROOT}/stack.env.example ${ENV_FILE}" >&2
  exit 1
fi

# shellcheck disable=SC1090
set -a
source "${ENV_FILE}"
set +a

if [[ "${WITH_AGENT_BUILDER}" == true ]]; then
  LLM_SETUP=true
  WITH_KIBANA=true
  PULL_MODEL=true
  export AGENT_BUILDER_OLLAMA_MODEL="${AGENT_BUILDER_OLLAMA_MODEL:-llama3.2:3b}"
fi

# --- Step 2: Docker daemon (and Colima on macOS if installed) ---

require_docker
require_docker_compose

COLIMA_MEMORY="${COLIMA_MEMORY:-8}"
COLIMA_CPU="${COLIMA_CPU:-4}"

if command -v colima >/dev/null 2>&1; then
  if ! colima status 2>&1 | grep -q 'running'; then
    echo "Starting Colima (memory=${COLIMA_MEMORY}GiB, cpu=${COLIMA_CPU}) ..."
    colima start --memory "${COLIMA_MEMORY}" --cpu "${COLIMA_CPU}"
  else
    case "${OLLAMA_MODEL:-}" in
      *r1*|*qwen3:8b*|*qwen2.5:7b*)
        if [[ "${COLIMA_MEMORY}" -gt 8 ]] 2>/dev/null; then
          echo "Note: Colima is already running. For ${COLIMA_MEMORY}GiB RAM apply with:" >&2
          echo "  colima stop && colima start --memory ${COLIMA_MEMORY} --cpu ${COLIMA_CPU}" >&2
        fi
        ;;
    esac
  fi
fi

# Defaults when keys are omitted from stack.env (Compose ${VAR:-default} uses these too).
export STACK_VERSION="${STACK_VERSION:-9.5.0}"
export ES_CONTAINER="${ES_CONTAINER:-es-for-kibana}"
export KIBANA_CONTAINER="${KIBANA_CONTAINER:-kibana-local}"
export DOCKER_NETWORK="${DOCKER_NETWORK:-elastic-local}"
export OLLAMA_CONTAINER="${OLLAMA_CONTAINER:-ollama-local}"
export DEEPSEEK_HARNESS_CONTAINER="${DEEPSEEK_HARNESS_CONTAINER:-dsh-local}"
export DEEPSEEK_HARNESS_WEB_PORT="${DEEPSEEK_HARNESS_WEB_PORT:-3080}"
export OLLAMA_PORT="${OLLAMA_PORT:-11434}"
if [[ -n "${OLLAMA_MODEL_CLI}" ]]; then
  export OLLAMA_MODEL="${OLLAMA_MODEL_CLI}"
else
  export OLLAMA_MODEL="${OLLAMA_MODEL:-llama3.2:3b}"
fi

if [[ -z "${WITH_KIBANA}" ]]; then
  case "${COMPOSE_UP_KIBANA:-true}" in
    false|0|no|NO) WITH_KIBANA=false ;;
    *) WITH_KIBANA=true ;;
  esac
fi

chmod +x "${REPO_ROOT}/compose/dsh-entrypoint.sh"

echo "Repo:    ${REPO_ROOT}"
echo "Compose: ${COMPOSE_FILE}"

# --- Step 3: Phase A — ES + Ollama only ---

echo "Starting Elasticsearch + Ollama ..."
docker_compose -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}" up -d elasticsearch ollama

# --- Step 4: Elasticsearch ready ---

wait_for_es

if [[ "${WITH_KIBANA}" == true ]]; then
  set_kibana_system_password
fi

# --- Step 5: Phase B — harness (+ optional Kibana) ---

if [[ "${WITH_KIBANA}" == true ]]; then
  echo "Starting Kibana + DeepSeek Harness ..."
  docker_compose -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}" up -d kibana deepseek-harness
  echo "Waiting for Kibana (may take several minutes on first start) ..."
  wait_for_kibana
else
  echo "Starting DeepSeek Harness (Kibana skipped — use --with-kibana or COMPOSE_UP_KIBANA=true to enable) ..."
  docker_compose -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}" up -d deepseek-harness
fi

wait_for_deepseek_harness

# --- Step 6: Optional Ollama model pull (large download; failures are non-fatal) ---

if [[ "${PULL_MODEL}" == true ]]; then
  echo "Pulling Ollama model ${OLLAMA_MODEL} ..."
  docker_compose -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}" exec -T ollama \
    ollama pull "${OLLAMA_MODEL}" || true
  if [[ -n "${DSH_DEFAULT_MODEL:-}" && "${DSH_DEFAULT_MODEL}" != "${OLLAMA_MODEL}" ]]; then
    echo "Pulling dsh default model ${DSH_DEFAULT_MODEL} ..."
    docker_compose -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}" exec -T ollama \
      ollama pull "${DSH_DEFAULT_MODEL}" || true
  fi
  AB_OLLAMA_MODEL="${AGENT_BUILDER_OLLAMA_MODEL:-${DSH_DEFAULT_MODEL:-llama3.2:3b}}"
  if [[ "${LLM_SETUP}" == true ]]; then
    if [[ "${AB_OLLAMA_MODEL}" != "${OLLAMA_MODEL}" && "${AB_OLLAMA_MODEL}" != "${DSH_DEFAULT_MODEL:-}" ]]; then
      echo "Pulling Agent Builder model ${AB_OLLAMA_MODEL} ..."
      docker_compose -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}" exec -T ollama \
        ollama pull "${AB_OLLAMA_MODEL}" || true
    fi
  fi
fi

# --- Step 7: Optional benchmark fixtures (needs ES; data views need Kibana ready) ---

if [[ "${LOAD_CASES}" == true ]]; then
  echo "Loading benchmark cases into Elasticsearch ..."
  if [[ "${WITH_KIBANA}" == true ]]; then
    python3 "${REPO_ROOT}/scripts/load_benchmark_cases.py" --create-data-views
  else
    python3 "${REPO_ROOT}/scripts/load_benchmark_cases.py"
    echo "  (skipped Kibana data views; start Kibana and re-run with --create-data-views if needed)"
  fi
fi

# --- Step 8: Optional Agent Builder + Ollama GenAI connector ---

case "${LLM_SETUP:-false}" in
  true|1|yes|YES) LLM_SETUP=true ;;
  *) LLM_SETUP=false ;;
esac

if [[ "${LLM_SETUP}" == true ]]; then
  if [[ "${WITH_KIBANA}" != true ]]; then
    echo "LLM_SETUP=true requires Kibana — re-run with --with-kibana or COMPOSE_UP_KIBANA=true" >&2
    exit 1
  fi
  echo "=== Agent Builder: Ollama GenAI connector + bench-troubleshoot agent ==="
  python3 "${REPO_ROOT}/scripts/setup_llm_connector.py"
fi

# --- Done: URLs for humans ---

echo
echo "Compose stack is up."
if [[ "${WITH_KIBANA}" == true ]]; then
  echo "  Kibana:             ${KIBANA_URL}  (elastic / ${ELASTIC_PASSWORD})"
  if [[ "${LLM_SETUP}" == true ]]; then
    echo "  Agent Builder:      ${KIBANA_URL}/app/agent_builder/agents  (agent: bench-troubleshoot)"
  fi
else
  echo "  Kibana:             (not started)"
fi
echo "  Elasticsearch:      ${ES_URL}"
echo "  Ollama:             http://127.0.0.1:${OLLAMA_PORT}"
echo "  DeepSeek Harness:   http://127.0.0.1:${DEEPSEEK_HARNESS_WEB_PORT} (use token URL from wait step above)"
echo
echo "Stop: ${REPO_ROOT}/scripts/compose-down.sh"
