#!/usr/bin/env bash
# Restart Compose service(s) with the same env as compose-up.sh (stack.env + paths).
# When deepseek-harness is restarted, waits for dsh web and prints the token URL (like compose-up).
#
# Usage:
#   ./scripts/compose-restart.sh deepseek-harness
#   ./scripts/compose-restart.sh kibana deepseek-harness
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export AGENTS_DIR="${REPO_ROOT}"
export LAB_DIR="${REPO_ROOT}"

# shellcheck source=common.sh
source "${REPO_ROOT}/scripts/common.sh"

COMPOSE_FILE="${REPO_ROOT}/compose/docker-compose.yml"
ENV_FILE="${REPO_ROOT}/stack.env"

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 <service> [service ...]" >&2
  echo "Example: $0 deepseek-harness" >&2
  exit 1
fi

require_docker
require_docker_compose

if [[ ! -f "${ENV_FILE}" ]]; then
  echo "Missing ${ENV_FILE}. Run: cp ${REPO_ROOT}/stack.env.example ${ENV_FILE}" >&2
  exit 1
fi

# shellcheck disable=SC1090
set -a
source "${ENV_FILE}"
set +a

export DEEPSEEK_HARNESS_CONTAINER="${DEEPSEEK_HARNESS_CONTAINER:-dsh-local}"
export DEEPSEEK_HARNESS_WEB_PORT="${DEEPSEEK_HARNESS_WEB_PORT:-3080}"

restart_harness=false
harness_log_lines=0
for svc in "$@"; do
  if [[ "${svc}" == "deepseek-harness" ]]; then
    restart_harness=true
    break
  fi
done

if [[ "${restart_harness}" == true ]]; then
  harness_log_lines="$(docker logs "${DEEPSEEK_HARNESS_CONTAINER}" 2>&1 | wc -l | tr -d ' ')"
fi

docker_compose -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}" restart "$@"

if [[ "${restart_harness}" == true ]]; then
  wait_for_deepseek_harness "${harness_log_lines}"
fi
