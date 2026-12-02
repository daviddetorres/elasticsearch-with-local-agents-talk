#!/usr/bin/env bash
# One-time host setup before running Compose:
#   - Check Docker (hints if missing)
#   - Install OS packages (curl, Python, Node) when allowed
#   - Install Elastic CLI via npm
#   - Create stack.env from example
#   - Optionally prepare DeepSeek Harness (.dsh-benchmark) in this repo
set -euo pipefail

# --- Paths and defaults ---

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"

WITH_DEEPSEEK_HARNESS=true
WITH_OLLAMA_HOST=false
SKIP_OS_PACKAGES=false

usage() {
  echo "Usage: $0 [--no-deepseek-harness] [--host-ollama] [--skip-os-packages]"
  echo "  --no-deepseek-harness Skip host DSH setup (recommended for Compose-only: container reinstalls dsh)"
  echo "  --no-dsh              Alias for --no-deepseek-harness"
  echo "  --host-ollama         Install Ollama on the host (brew or ollama.com script; Compose still has Ollama)"
  echo "  --skip-os-packages    Skip brew/apt/dnf installs (npm Elastic CLI still runs)"
  echo "  --skip-brew           Alias for --skip-os-packages"
  exit 1
}

# --- Parse CLI flags ---

while [[ $# -gt 0 ]]; do
  case "$1" in
    --no-deepseek-harness | --no-dsh) WITH_DEEPSEEK_HARNESS=false; shift ;;
    --host-ollama) WITH_OLLAMA_HOST=true; shift ;;
    --skip-os-packages | --skip-brew) SKIP_OS_PACKAGES=true; shift ;;
    -h|--help) usage ;;
    *) echo "Unknown option: $1"; usage ;;
  esac
done

# --- Banner ---

echo "=== Local Kibana with agents — host dependencies ==="
echo "Repo: ${REPO_ROOT}"
echo

# --- Helpers: required commands ---

need_cmd() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "Missing required command: $1" >&2
    return 1
  fi
}

# --- Helpers: per-package installers (idempotent) ---

install_brew_pkg() {
  local pkg="$1"
  if brew list "$pkg" >/dev/null 2>&1; then
    echo "  ✓ ${pkg} (already installed)"
  else
    echo "  → brew install ${pkg}"
    brew install "$pkg"
  fi
}

install_apt_pkg() {
  local pkg="$1"
  if dpkg-query -W -f='${Status}' "$pkg" 2>/dev/null | grep -q 'install ok installed'; then
    echo "  ✓ ${pkg} (already installed)"
  else
    echo "  → sudo apt-get install -y ${pkg}"
    sudo apt-get install -y "$pkg"
  fi
}

install_dnf_pkg() {
  local pkg="$1"
  if rpm -q "$pkg" >/dev/null 2>&1; then
    echo "  ✓ ${pkg} (already installed)"
  else
    echo "  → sudo dnf install -y ${pkg}"
    sudo dnf install -y "$pkg"
  fi
}

# --- Platform detection ---

UNAME_S="$(uname -s)"

# True when running inside WSL (Linux kernel hosted on Windows).
is_wsl() {
  [[ -f /proc/version ]] && grep -qiE 'microsoft|wsl' /proc/version 2>/dev/null
}

# True for Git Bash / MSYS / Cygwin (not WSL — those report Linux).
is_windows_shell() {
  case "${UNAME_S}" in
    MINGW* | MSYS* | CYGWIN*) return 0 ;;
    *) return 1 ;;
  esac
}

# --- Docker install hints (print only; we do not install Docker here) ---

print_linux_docker_hints() {
  if command -v apt-get >/dev/null 2>&1; then
    echo "  Install (Debian/Ubuntu): sudo apt-get install -y docker.io docker-compose-plugin"
    echo "  Start: sudo systemctl enable --now docker"
    echo "  Group: sudo usermod -aG docker \"\$USER\"  (log out/in to use docker without sudo)"
  elif command -v dnf >/dev/null 2>&1; then
    echo "  Install (Fedora/RHEL): sudo dnf install -y docker docker-compose-plugin"
    echo "  Start: sudo systemctl enable --now docker"
    echo "  Group: sudo usermod -aG docker \"\$USER\""
  else
    echo "  Install Docker Engine + Compose plugin for your distro, then start the daemon."
  fi
}

print_wsl_docker_hints() {
  echo "  Recommended (WSL2): Docker Desktop on Windows"
  echo "    https://docs.docker.com/desktop/setup/install/windows-install/"
  echo "    Enable WSL integration for your distro (Settings → Resources → WSL integration)"
  echo "    Start Docker Desktop, then re-run this script in WSL"
  echo "  Or install the engine inside WSL:"
  print_linux_docker_hints
}

print_windows_host_docker_hints() {
  echo "  Recommended: use WSL2 for this lab (same scripts as Linux)"
  echo "    PowerShell (Admin): wsl --install -d Ubuntu"
  echo "    In Ubuntu WSL: clone repo, run ./scripts/install-host-deps.sh"
  echo "  Docker: Docker Desktop for Windows (WSL2 backend + distro integration)"
  echo "    https://docs.docker.com/desktop/setup/install/windows-install/"
  echo "  Run compose from the WSL shell, not Git Bash, unless Docker CLI works here."
}

# --- OS package installs (optional host Ollama; Compose has its own Ollama service) ---

install_host_ollama_linux_script() {
  if [[ "${WITH_OLLAMA_HOST}" != true ]]; then
    return 0
  fi
  if command -v ollama >/dev/null 2>&1; then
    echo "  ✓ ollama (already installed)"
  else
    echo "  → Ollama install script (https://ollama.com)"
    curl -fsSL https://ollama.com/install.sh | sh
  fi
}

# Shared apt/dnf list: curl + Python + Node for Elastic CLI and lab scripts.
install_linux_pkgs() {
  local label="$1"
  local install_fn="$2"
  echo "${label} (uses sudo):"
  local pkgs=(curl python3 nodejs npm)
  local pkg
  for pkg in "${pkgs[@]}"; do
    "${install_fn}" "$pkg"
  done
  install_host_ollama_linux_script
}

install_os_packages_darwin() {
  if ! command -v brew >/dev/null 2>&1; then
    echo "Homebrew not found — install from https://brew.sh for automated deps on macOS."
    return 0
  fi
  echo "Homebrew packages:"
    install_brew_pkg curl
    install_brew_pkg python
    install_brew_pkg node
    install_brew_pkg docker-compose
  if [[ "${WITH_OLLAMA_HOST}" == true ]]; then
    install_brew_pkg ollama
  fi
}

install_os_packages_linux() {
  if command -v apt-get >/dev/null 2>&1; then
    install_linux_pkgs "apt packages" install_apt_pkg
  elif command -v dnf >/dev/null 2>&1; then
    install_linux_pkgs "dnf packages" install_dnf_pkg
  else
    echo "Linux: install curl, python3, nodejs, and npm with your distro package manager."
    if [[ "${WITH_OLLAMA_HOST}" == true ]]; then
      echo "  Optional host Ollama: https://ollama.com/download/linux"
    fi
  fi
}

install_os_packages_windows_shell() {
  echo "Windows (Git Bash / MSYS): use WSL2 for automated host deps."
  print_windows_host_docker_hints
  echo "  After WSL setup, install Node there for Elastic CLI: sudo apt-get install -y nodejs npm"
}

# Entry point for brew/apt/dnf; skipped entirely when --skip-os-packages.
install_os_packages() {
  if [[ "${SKIP_OS_PACKAGES}" == true ]]; then
    return 0
  fi
  case "${UNAME_S}" in
    Darwin) install_os_packages_darwin ;;
    Linux) install_os_packages_linux ;;
    *)
      if is_windows_shell; then
        install_os_packages_windows_shell
      fi
      ;;
  esac
}

# --- Step 1: Verify Docker or print platform-specific next steps ---

if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
  echo "Docker: OK"
elif is_windows_shell; then
  echo "Docker: not running or not installed (Windows shell)"
  print_windows_host_docker_hints
elif [[ "${UNAME_S}" == "Darwin" ]] && [[ "${SKIP_OS_PACKAGES}" != true ]] && command -v brew >/dev/null 2>&1; then
  echo "Docker: not running or not installed"
  echo "  Install: brew install colima docker docker-compose"
  echo "  Start:   colima start"
elif [[ "${UNAME_S}" == "Linux" ]]; then
  echo "Docker: not running or not installed"
  if is_wsl; then
    print_wsl_docker_hints
  else
    print_linux_docker_hints
  fi
else
  echo "Docker: install Docker Desktop, Colima, or Docker Engine + Compose, then start the daemon."
fi

# --- Step 2: Install curl / Python / Node (and optional host Ollama) ---

install_os_packages

# --- Step 3: Fail fast if Python or npm still missing (needed below) ---

need_cmd python3
need_cmd npm

# --- Step 4: Elastic CLI (global npm; used by es_cli tool and host workflows) ---

if command -v elastic >/dev/null 2>&1; then
  echo "Elastic CLI: $(elastic --version 2>/dev/null || true)"
else
  echo "Installing Elastic CLI (@elastic/cli) globally ..."
  npm install -g @elastic/cli@latest
fi

# --- Step 5: Compose env file (compose-up.sh requires stack.env) ---

if [[ ! -f "${REPO_ROOT}/stack.env" ]]; then
  cp "${REPO_ROOT}/stack.env.example" "${REPO_ROOT}/stack.env"
  echo "Created ${REPO_ROOT}/stack.env from stack.env.example"
fi

# --- Step 6: DeepSeek Harness bootstrap (DSH_HOME=.dsh-benchmark under repo root) ---

if [[ "${WITH_DEEPSEEK_HARNESS}" == true && -f "${REPO_ROOT}/scripts/setup_deepseek_harness.py" ]]; then
  echo "Setting up DeepSeek Harness (DSH_HOME=.dsh-benchmark) ..."
  python3 "${REPO_ROOT}/scripts/setup_elastic_cli_context.py"
  python3 "${REPO_ROOT}/scripts/setup_deepseek_harness.py"
elif [[ "${WITH_DEEPSEEK_HARNESS}" == true ]]; then
  echo "Skipping DeepSeek Harness setup: scripts/setup_deepseek_harness.py missing (use --no-deepseek-harness to silence)"
fi

# --- Done ---

echo
echo "=== Done ==="
echo "Start full stack: ${REPO_ROOT}/scripts/compose-up.sh --pull-model"
echo "Compose env file: ${REPO_ROOT}/stack.env"
