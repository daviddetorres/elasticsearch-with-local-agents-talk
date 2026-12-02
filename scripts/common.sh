#!/usr/bin/env bash
# Shared helpers sourced by compose-up.sh / compose-down.sh.
#
# Expects stack.env in the repo root (see stack.env.example). When sourced before
# compose-up loads env, defaults below still apply via : "${VAR:=...}".
#
# Provides:
#   require_docker          — fail fast if CLI or daemon missing
#   require_docker_compose  — docker compose plugin or docker-compose binary
#   docker_compose          — invoke Compose (use instead of bare `docker compose`)
#   wait_for_es             — poll cluster health on localhost published port
#   set_kibana_system_password — POST password for Kibana's ES user
#   wait_for_kibana         — poll /api/status; tail logs on timeout
#   wait_for_deepseek_harness — poll web UI; fail with logs if container exits
set -euo pipefail

# --- Repo root and optional early stack.env (compose-up re-sources with export) ---

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${ROOT_DIR}/stack.env"

if [[ -f "${ENV_FILE}" ]]; then
  # shellcheck disable=SC1090
  source "${ENV_FILE}"
fi

# --- Defaults (only set if unset; match compose-up.sh / stack.env.example) ---

: "${STACK_VERSION:=9.5.0}"
: "${ELASTIC_PASSWORD:=changeme}"
: "${KIBANA_SYSTEM_PASSWORD:=changeme}"
: "${ES_CONTAINER:=es-for-kibana}"
: "${KIBANA_CONTAINER:=kibana-local}"
: "${DOCKER_NETWORK:=elastic-local}"
: "${ES_PORT:=9200}"
: "${KIBANA_PORT:=5601}"
: "${OLLAMA_PORT:=11434}"
: "${DEEPSEEK_HARNESS_WEB_PORT:=3080}"
: "${DEEPSEEK_HARNESS_CONTAINER:=dsh-local}"
: "${XPACK_ENCRYPTEDSAVEDOBJECTS_ENCRYPTIONKEY:=abcdefghijklmnopqrstuvwxyz123456}"
: "${XPACK_SECURITY_ENCRYPTIONKEY:=abcdefghijklmnopqrstuvwxyz123456}"
: "${XPACK_REPORTING_ENCRYPTIONKEY:=abcdefghijklmnopqrstuvwxyz123456}"
: "${OLLAMA_MODEL:=llama3.2:3b}"
: "${DSH_DEFAULT_MODEL:=}"
: "${LLM_SETUP:=false}"
: "${OLLAMA_HOST:=ollama}"
: "${AGENT_BUILDER_OLLAMA_MODEL:=}"

# Host URLs (Compose publishes ES/Kibana to 127.0.0.1; harness uses in-network names).
KIBANA_URL="http://127.0.0.1:${KIBANA_PORT}"
ES_URL="http://127.0.0.1:${ES_PORT}"

# --- Docker ---

require_docker() {
  if ! command -v docker >/dev/null 2>&1; then
    echo "docker not found. Install Colima + docker CLI, then: colima start"
    exit 1
  fi
  if ! docker info >/dev/null 2>&1; then
    echo "Docker daemon not reachable. Start Colima: colima start"
    exit 1
  fi
}

# Homebrew `docker` CLI alone does not include Compose; need plugin or docker-compose.
require_docker_compose() {
  if docker compose version >/dev/null 2>&1; then
    return 0
  fi
  if command -v docker-compose >/dev/null 2>&1 && docker-compose version >/dev/null 2>&1; then
    return 0
  fi
  echo "Docker Compose not available (need 'docker compose' or 'docker-compose')." >&2
  echo "  macOS + Colima: brew install docker-compose" >&2
  echo "  Or install Docker Desktop (includes the compose plugin)." >&2
  exit 1
}

docker_compose() {
  if docker compose version >/dev/null 2>&1; then
    docker compose "$@"
  else
    docker-compose "$@"
  fi
}

# --- Elasticsearch readiness (Phase A gate before Kibana) ---

wait_for_es() {
  echo "Waiting for Elasticsearch at ${ES_URL} ..."
  for _ in $(seq 1 90); do
    if curl -sf -u "elastic:${ELASTIC_PASSWORD}" "${ES_URL}/_cluster/health" >/dev/null 2>&1; then
      echo "Elasticsearch is up."
      return 0
    fi
    sleep 3
  done
  echo "Elasticsearch did not become ready in time."
  exit 1
}

# Kibana connects to ES as kibana_system; password must match KIBANA_SYSTEM_PASSWORD in Kibana env.
set_kibana_system_password() {
  echo "Setting kibana_system password ..."
  curl -sf -u "elastic:${ELASTIC_PASSWORD}" \
    -X POST "${ES_URL}/_security/user/kibana_system/_password" \
    -H 'Content-Type: application/json' \
    -d "{\"password\":\"${KIBANA_SYSTEM_PASSWORD}\"}" >/dev/null
}

# --- Kibana readiness (Phase B; first boot can take several minutes) ---

wait_for_kibana() {
  echo "Waiting for Kibana at ${KIBANA_URL} ..."
  for _ in $(seq 1 90); do
    if curl -sf "${KIBANA_URL}/api/status" >/dev/null 2>&1; then
      echo "Kibana is up."
      return 0
    fi
    sleep 5
  done
  echo "Kibana did not become ready in time."
  docker logs "${KIBANA_CONTAINER}" 2>&1 | tail -20 || true
  exit 1
}

# Logs appended after a restart still include older lines; skip N lines to read only this boot.
harness_logs_since_line() {
  local container="$1"
  local skip_lines="${2:-0}"
  if [[ "${skip_lines}" -gt 0 ]]; then
    docker logs "${container}" 2>&1 | tail -n +"$((skip_lines + 1))"
  else
    docker logs "${container}" 2>&1
  fi
}

harness_log_ready() {
  local container="$1"
  local after_log_lines="${2:-0}"
  harness_logs_since_line "${container}" "${after_log_lines}" | grep -qE '^dsh web: (http|listening)'
}

harness_print_open_url() {
  local container="$1"
  local after_log_lines="${2:-0}"
  local token_url
  token_url="$(
    harness_logs_since_line "${container}" "${after_log_lines}" |
      grep -E '^dsh web: http' |
      tail -1 |
      sed 's/^dsh web: //'
  )"
  if [[ -n "${token_url}" ]]; then
    token_url="$(echo "${token_url}" | sed -E "s|http://[^/:]+:|http://127.0.0.1:|")"
    echo "DeepSeek Harness is up. Open: ${token_url}"
  else
    echo "DeepSeek Harness is up. Check: docker logs ${container} | grep 'dsh web:'"
  fi
}

# Optional first arg: log line count before restart (compose-restart.sh). Waits for a new
# dsh web token in logs from this boot only — avoids printing a stale URL from prior runs.
wait_for_deepseek_harness() {
  local after_log_lines="${1:-0}"
  local harness_url="http://127.0.0.1:${DEEPSEEK_HARNESS_WEB_PORT}"
  local container="${DEEPSEEK_HARNESS_CONTAINER:-dsh-local}"
  local attempt=0
  echo "Waiting for DeepSeek Harness at ${harness_url} ..."
  if [[ "${after_log_lines}" -gt 0 ]]; then
    echo "  Waiting for new dsh web URL in container logs after restart ..."
  else
    echo "  First start: entrypoint runs npm install @deepseek-ai/dsh (often 3–10 min, logs: docker logs -f ${container})"
  fi
  for _ in $(seq 1 120); do
    attempt=$((attempt + 1))
    if harness_log_ready "${container}" "${after_log_lines}"; then
      harness_print_open_url "${container}" "${after_log_lines}"
      return 0
    fi
    local code
    code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 "${harness_url}/" 2>/dev/null || echo 000)"
    # After restart, HTTP may respond before logs flush; still require a fresh token line.
    if [[ "${after_log_lines}" -eq 0 ]] && [[ "${code}" == "200" || "${code}" == "401" ]]; then
      harness_print_open_url "${container}" "${after_log_lines}"
      return 0
    fi
    local status
    status="$(docker inspect -f '{{.State.Status}}' "${container}" 2>/dev/null || echo missing)"
    if [[ "${status}" == "exited" ]]; then
      echo "DeepSeek Harness container exited. Recent logs:" >&2
      docker logs "${container}" 2>&1 | tail -40 >&2 || true
      exit 1
    fi
    if (( attempt % 6 == 0 )); then
      local hint=""
      if harness_logs_since_line "${container}" "${after_log_lines}" | grep -q "Installing @deepseek-ai/dsh"; then
        hint=" — still npm-installing dsh in container"
      elif [[ "${status}" != "running" ]]; then
        hint=" — container status: ${status}"
      else
        hint=" — HTTP ${code}, waiting for dsh web"
      fi
      echo "  ... ${attempt} checks (~$((attempt * 5))s)${hint}"
    fi
    sleep 5
  done
  echo "DeepSeek Harness did not respond in time at ${harness_url} (10 min)." >&2
  docker logs "${container}" 2>&1 | tail -40 >&2 || true
  exit 1
}
