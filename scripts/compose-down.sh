#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export AGENTS_DIR="${REPO_ROOT}"
export LAB_DIR="${REPO_ROOT}"

# shellcheck source=common.sh
source "${REPO_ROOT}/scripts/common.sh"

COMPOSE_FILE="${REPO_ROOT}/compose/docker-compose.yml"
ENV_FILE="${REPO_ROOT}/stack.env"

require_docker
require_docker_compose

if [[ -f "${ENV_FILE}" ]]; then
  docker_compose -f "${COMPOSE_FILE}" --env-file "${ENV_FILE}" down
else
  docker_compose -f "${COMPOSE_FILE}" down
fi

echo "Compose stack stopped (named volumes es-data / ollama-data preserved)."
