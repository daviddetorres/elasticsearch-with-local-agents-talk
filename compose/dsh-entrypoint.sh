#!/usr/bin/env bash
# Container entrypoint for the deepseek-harness Compose service.
#
# Runs on every container start/restart:
#   1. Minimal OS packages (python3 for setup scripts)
#   2. Elastic CLI globally (es_cli harness plugin)
#   3. setup_elastic_cli_context.py + setup_deepseek_harness.py → DSH_HOME
#   4. exec dsh web (port 3080, published to host as DEEPSEEK_HARNESS_WEB_PORT)
#
# Mounts (see deepseek-harness.yaml):
#   /workspace  — this repo (LAB_DIR): config/, scripts/, stack.env
#   /agents/dsh-entrypoint.sh — read-only copy of this file
#
# In-container URLs use Docker DNS (elasticsearch, ollama), set in Compose env —
# not 127.0.0.1 on the host.
set -euo pipefail

# --- Work in the mounted repo ---

cd /workspace

if [[ -f /workspace/stack.env ]]; then
  set -a
  # shellcheck disable=SC1091
  source /workspace/stack.env
  set +a
fi

# --- Step 1: OS deps (node:22-bookworm-slim has npm; add Python + curl) ---

apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq curl python3 ca-certificates >/dev/null

# --- Step 2: Elastic CLI for the es_cli dsh plugin (global npm install) ---

if ! command -v elastic >/dev/null 2>&1; then
  npm install -g @elastic/cli@latest
fi

# --- Step 3: Generate elasticrc.yml + .dsh-benchmark (settings, plugins, local dsh CLI) ---
# Uses stack.env + config/experiment.json; respects DSH_HOME from Compose env.
#
# @deepseek-ai/dsh ships native Node addons per OS/CPU. Host-side setup (install-host-deps)
# must not reuse cli/node_modules here — Linux arm64 inside the container needs its own npm install.

DSH_DOCUMENTS_DIRECTORY="${DSH_DOCUMENTS_DIRECTORY:-/workspace/dsh-documents}"
export DSH_DOCUMENTS_DIRECTORY
mkdir -p "${DSH_DOCUMENTS_DIRECTORY}"

python3 scripts/setup_elastic_cli_context.py

DSH_HOME="${DSH_HOME:-/workspace/.dsh-benchmark}"
CLI_DIR="${DSH_HOME}/cli"
CLI_PLATFORM_MARKER="${CLI_DIR}/.installed-for-platform"
CURRENT_PLATFORM="linux-$(uname -m)"

# Wipe cli/node_modules only when OS/CPU changed (e.g. host macOS npm install on mounted .dsh-benchmark).
# Avoid rm on every restart — otherwise npm reinstall leaves :3080 open with no HTTP server (ERR_EMPTY_RESPONSE).
if [[ -d "${CLI_DIR}/node_modules" ]]; then
  if [[ ! -f "${CLI_PLATFORM_MARKER}" ]] || [[ "$(cat "${CLI_PLATFORM_MARKER}" 2>/dev/null)" != "${CURRENT_PLATFORM}" ]]; then
    echo "Removing ${CLI_DIR} (platform mismatch or missing marker; was not installed for ${CURRENT_PLATFORM}) ..."
    rm -rf "${CLI_DIR}"
  fi
fi

python3 scripts/setup_deepseek_harness.py
python3 scripts/ensure_dsh_workspace.py

if [[ -x "${CLI_DIR}/node_modules/.bin/dsh" ]]; then
  echo "${CURRENT_PLATFORM}" > "${CLI_PLATFORM_MARKER}"
fi

# --- Step 4: Verify dsh was installed under DSH_HOME by setup_deepseek_harness.py ---

DSH_BIN="${DSH_HOME}/cli/node_modules/.bin/dsh"
if [[ ! -x "$DSH_BIN" ]]; then
  echo "dsh CLI missing after setup" >&2
  exit 1
fi

echo "DeepSeek Harness web → port ${DEEPSEEK_HARNESS_WEB_PORT:-3080} (published on host)"
echo "Ollama (in compose): ${OLLAMA_BASE_URL}"
echo "Elasticsearch (in compose): ${ES_URL}"

# Ollama OpenAI-compatible API expects a dummy API key in many clients.
export OLLAMA_API_KEY="${OLLAMA_API_KEY:-ollama-local}"

# dsh binds one interface IP (no 0.0.0.0). Default 127.0.0.1 is unreachable via published ports.
DSH_WEB_BIND_HOST="${DSH_WEB_BIND_HOST:-$(hostname -i 2>/dev/null | awk '{print $1}')}"
if [[ -z "${DSH_WEB_BIND_HOST}" ]]; then
  echo "Could not resolve container IP for dsh web (--host). Set DSH_WEB_BIND_HOST." >&2
  exit 1
fi

echo "Binding dsh web on ${DSH_WEB_BIND_HOST}:${DSH_WEB_PORT:-3080} (host publish → 127.0.0.1:${DEEPSEEK_HARNESS_WEB_PORT:-3080})"

# Replace shell with dsh web (PID 1 child becomes the harness process).
exec "$DSH_BIN" web --no-open --host "${DSH_WEB_BIND_HOST}" --port "${DSH_WEB_PORT:-3080}"
