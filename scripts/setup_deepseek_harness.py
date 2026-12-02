#!/usr/bin/env python3
"""Prepare project-local DeepSeek Harness (dsh) config for Ollama + local ES/Kibana.

Writes everything under DSH_HOME (default ``.dsh-benchmark/`` at repo root):

  settings.yaml       — Ollama provider, model list, default agent preset
  .credentials.yaml   — dummy Ollama API key (OpenAI-compatible clients expect one)
  cordis.patch.yml    — slim tool catalog: es_cli only, noisy tools disabled
  plugins/es-cli.js   — copy of repo plugin; node_modules → cli/node_modules
  .agent-presets/     — log-troubleshoot preset (persona + bash)
  AGENTS.md, skills/  — investigator instructions for the harness workspace

Also installs ``@deepseek-ai/dsh`` under ``DSH_HOME/cli/`` (npm) and refreshes
``config/elastic-cli/elasticrc.yml`` via ``setup_elastic_cli_context``.

Run on the host (``install-host-deps.sh``) and on every harness container start
(``compose/dsh-entrypoint.sh`` deletes ``cli/`` first so Linux gets its own native deps).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

try:
    import yaml
except ImportError:
    yaml = None  # type: ignore

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness_setup_lib import load_experiment, load_stack_env  # noqa: E402

# Prefer these for es_cli tool loops (Ollama + OpenAI compat). Reasoning-only tags often never tool-call.
TOOL_FRIENDLY_MODELS = (
    "orieg/gemma3-tools:4b-ft",
    "qwen2.5:3b",
    "llama3.2:3b",
    "qwen2.5:7b",
    "qwen3:8b",
)

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config" / "deepseek-harness"
DEFAULT_DSH_HOME = ROOT / ".dsh-benchmark"
# Provider id in settings.yaml; must stay consistent with build_settings()
PROVIDER_ID = "local-ollama"
CLI_PACKAGE = "@deepseek-ai/dsh"


def npm_env(dsh_home: Path) -> dict[str, str]:
    """Isolate npm cache under DSH_HOME; drop inherited npm_config_* to avoid host leakage."""
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.lower().startswith("npm_config_")
    }
    env["npm_config_cache"] = str(dsh_home / "npm-cache")
    env["npm_config_update_notifier"] = "false"
    env["npm_config_fund"] = "false"
    env["npm_config_audit"] = "false"
    return env


def local_dsh_bin(dsh_home: Path) -> Path:
    return dsh_home / "cli" / "node_modules" / ".bin" / "dsh"


def ensure_local_dsh_cli(dsh_home: Path) -> Path:
    """Install @deepseek-ai/dsh once under DSH_HOME/cli (skipped if .bin/dsh already exists)."""
    bin_path = local_dsh_bin(dsh_home)
    if bin_path.is_file() or bin_path.is_symlink():
        return bin_path

    cli_dir = dsh_home / "cli"
    cli_dir.mkdir(parents=True, exist_ok=True)
    (dsh_home / "npm-cache").mkdir(parents=True, exist_ok=True)
    pkg = cli_dir / "package.json"
    if not pkg.is_file():
        pkg.write_text(
            json.dumps({"name": "dsh-benchmark-cli", "private": True, "version": "0.0.0"}, indent=2)
            + "\n"
        )

    print(f"Installing {CLI_PACKAGE} into {cli_dir} (first start can take several minutes) ...", flush=True)
    proc = subprocess.run(
        ["npm", "install", "--no-fund", "--no-audit", f"{CLI_PACKAGE}@latest"],
        cwd=cli_dir,
        env=npm_env(dsh_home),
    )
    if proc.returncode != 0:
        raise SystemExit(f"npm install {CLI_PACKAGE} failed with exit code {proc.returncode}")
    if not (bin_path.is_file() or bin_path.is_symlink()):
        raise SystemExit(f"dsh binary missing after install: {bin_path}")
    return bin_path


def load_profile() -> dict:
    """DeepSeek Harness section from config/experiment.json (models, Ollama URLs, timeouts)."""
    exp = load_experiment()
    profile = exp.get("deepseek_harness")
    if not isinstance(profile, dict):
        raise SystemExit("Missing deepseek_harness profile in config/experiment.json")
    return profile


def yaml_dump(data: dict) -> str:
    if yaml is not None:
        return yaml.safe_dump(data, sort_keys=False)
    return json.dumps(data, indent=2)


def indent_block(text: str, spaces: int) -> str:
    """Indent markdown persona for embedding in cordis.patch.yml under system-prompt."""
    pad = " " * spaces
    return "\n".join(f"{pad}{line}" if line else "" for line in text.splitlines())


# Built-in dsh tools we turn off so small Ollama models focus on es_cli + bash.
HOME_TOOLS_TO_DISABLE = (
    "tool-web",
    "web-search-deepseek",
    "tool-workflow",
    "tool-subagent",
    "tool-subagent-fork",
    "tool-subagent-control",
    "tool-goal",
    "tool-todo",
    "tool-skill",
    "tool-fs",
    "tool-fs-search",
    "tool-jobs",
    "plan-mode",
    "agent-instructions",
    "workflow-ptc",
)


def resolve_documents_directory() -> str:
    """Default workspace path for dsh (Compose sets DSH_DOCUMENTS_DIRECTORY in-container)."""
    return os.environ.get("DSH_DOCUMENTS_DIRECTORY", str(ROOT / "dsh-documents"))


def harness_plugin_file_uri(dsh_home: Path, plugin_filename: str) -> str:
    """``file://`` path for cordis ``insert`` — must match the Compose mount (/workspace)."""
    env_home = os.environ.get("DSH_HOME", "")
    if env_home.startswith("/workspace"):
        base = Path(env_home)
    elif dsh_home.name == ".dsh-benchmark" or dsh_home.resolve().name == ".dsh-benchmark":
        # Repo root is mounted at /workspace in compose/dsh-entrypoint.sh.
        base = Path("/workspace/.dsh-benchmark")
    else:
        base = dsh_home.resolve()
    return (base / "plugins" / plugin_filename).as_uri()


def log_troubleshoot_preset_insert_yaml() -> str:
    """Cordis insert row for the log-troubleshoot agent preset (plugins from agent.cordis.yml)."""
    plugins_src = CONFIG_DIR / "agent-presets" / "log-troubleshoot" / "agent.cordis.yml"
    raw = plugins_src.read_text().strip()
    # Strip file header comments; list items must indent under `plugins:` (10 spaces).
    plugin_lines = [
        line
        for line in raw.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    plugins_body = indent_block("\n".join(plugin_lines), 10)
    return (
        "    - id: preset-log-troubleshoot\n"
        "      name: '@deepseek-ai/dsh-agent-preset'\n"
        "      config:\n"
        "        id: log-troubleshoot\n"
        "        order: 0\n"
        "        plugins:\n"
        f"{plugins_body}\n"
    )


def write_home_cordis_patch(dsh_home: Path, *, es_cli_plugin: Path) -> None:
    """Generate DSH_HOME/cordis.patch.yml — global harness composition for this lab."""
    persona = (CONFIG_DIR / "investigation-persona.md").read_text()
    disable_rows = "\n".join(
        f"- id: {tool_id}\n  disabled: true" for tool_id in HOME_TOOLS_TO_DISABLE
    )
    lab_overrides = (CONFIG_DIR / "web-lab-overrides.yml").read_text().strip()
    preset_strips = (CONFIG_DIR / "preset-strip-delegation.yml").read_text().strip()
    # Runtime env avoids baking host paths into cordis (breaks Compose when setup runs on macOS).
    docs_fallback = json.dumps(str(ROOT / "dsh-documents"))
    patch = (
        "# Generated by setup_deepseek_harness.py — slim catalog + es_cli.\n"
        "- id: workspace-controller\n"
        "  config:\n"
        f"    documentsDirectory: !!js process.env.DSH_DOCUMENTS_DIRECTORY ?? {docs_fallback}\n"
        "- id: system-prompt\n"
        "  name: '@deepseek-ai/dsh-system-prompt'\n"
        "  config:\n"
        "    includeHarnessIdentity: false\n"
        "    includeRuntimeContext: false\n"
        "    persona: |-\n"
        f"{indent_block(persona.strip(), 6)}\n"
        "    toolOrder:\n"
        "      - es_cli\n"
        '      - "<unlisted-tools>"\n'
        f"{disable_rows}\n"
        f"{lab_overrides}\n"
        f"{preset_strips}\n"
        "- insert:\n"
        "    - id: tool-es-cli\n"
        f"      name: {json.dumps(harness_plugin_file_uri(dsh_home, 'es-cli.js'))}\n"
        f"{log_troubleshoot_preset_insert_yaml()}"
    )
    (dsh_home / "cordis.patch.yml").write_text(patch + "\n")


def resolve_default_dsh_model(profile: dict, cli_model: str | None = None) -> str:
    """Harness default chat model (tool calling). OLLAMA_MODEL may differ (e.g. pull r1, default gemma-tools)."""
    if cli_model:
        return cli_model
    stack = load_stack_env()
    if stack.get("DSH_DEFAULT_MODEL"):
        return stack["DSH_DEFAULT_MODEL"]
    models = profile.get("models") or []
    pull_tag = stack.get("OLLAMA_MODEL") or os.environ.get("OLLAMA_MODEL") or ""
    if "r1" in pull_tag.lower():
        for candidate in TOOL_FRIENDLY_MODELS:
            if candidate in models:
                return candidate
    return models[0] if models else "llama3.2:3b"


def _model_patch_lines(profile: dict) -> str:
    """Ollama model list for cordis; mark reasoning checkpoints as non-reasoning for tool routes."""
    cw = profile.get("context_window", 16384)
    lines: list[str] = []
    for mid in profile.get("models") or []:
        lines.append(f"          - id: {mid}")
        lines.append(f"            contextWindow: {cw}")
        if "r1" in mid.lower():
            lines.append("            reasoningEfforts:")
            lines.append("              off:")
    return "\n".join(lines)


def write_web_profile_cordis_patch(
    dsh_home: Path, *, profile: dict, model: str | None = None
) -> None:
    """Regenerate profiles/web/cordis.patch.yml (Ollama provider + default log-troubleshoot preset)."""
    web_dir = dsh_home / "profiles" / "web"
    web_dir.mkdir(parents=True, exist_ok=True)
    ollama = profile.get("ollama", {})
    base_url = os.environ.get("OLLAMA_BASE_URL") or ollama.get(
        "base_url", "http://127.0.0.1:11434/v1"
    )
    api_key_env = ollama.get("api_key_env", "OLLAMA_API_KEY")
    selected = resolve_default_dsh_model(profile, model)
    model_lines = _model_patch_lines(profile)
    patch = (
        "# Generated by setup_deepseek_harness.py — Ollama-only web profile for local log lab.\n"
        "- id: llm-pi-ai\n"
        "  name: '@deepseek-ai/dsh-llm-pi-ai'\n"
        "  config:\n"
        "    providers:\n"
        "      local-ollama:\n"
        f"        displayName: Local Ollama\n"
        f"        apiKeyEnv: {api_key_env}\n"
        "        api: openai-completions\n"
        f"        baseURL: {base_url}\n"
        "        models:\n"
        f"{model_lines}\n"
        "- id: agent-default-model\n"
        "  name: '@deepseek-ai/dsh-agent-default-model'\n"
        "  config:\n"
        "    provider: local-ollama\n"
        f"    model: {selected}\n"
        "- id: agent-preset-registry\n"
        "  name: '@deepseek-ai/dsh-agent-preset-registry'\n"
        "  config:\n"
        "    default: log-troubleshoot\n"
        "- id: permission\n"
        "  name: '@deepseek-ai/dsh-permission-presets'\n"
        "  config:\n"
        "    presets:\n"
        "      read-only:\n"
        "        sandbox: read-only\n"
        "        approval: ask\n"
        "      workspace-write:\n"
        "        sandbox: workspace-write\n"
        "        approval: ask\n"
        "      danger-full-access:\n"
        "        sandbox: danger-full-access\n"
        "        approval: never\n"
        "    defaultPreset: workspace-write\n"
        "- id: ui-settings-general\n"
        "  name: '@deepseek-ai/dsh-client-ui-settings-general'\n"
        "  config:\n"
        "    welcomeNoticeVersion: 2026-09-28.1\n"
    )
    (web_dir / "cordis.patch.yml").write_text(patch + "\n")


def install_harness_plugin(dsh_home: Path, src_name: str, dst_name: str) -> Path:
    """Copy a repo plugin JS file into DSH_HOME/plugins (dsh loads plugins by absolute path)."""
    src = CONFIG_DIR / "plugins" / src_name
    if not src.is_file():
        raise SystemExit(f"Missing {src}")
    dst_dir = dsh_home / "plugins"
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst = dst_dir / dst_name
    shutil.copy2(src, dst)
    return dst


def link_plugin_node_modules(dsh_home: Path) -> None:
    """Plugins import @deepseek-ai/dsh-tools from the same node_modules as the dsh CLI."""
    cli_nm = dsh_home / "cli" / "node_modules"
    link = dsh_home / "plugins" / "node_modules"
    if link.is_symlink() or link.is_file():
        link.unlink()
    elif link.is_dir():
        shutil.rmtree(link)
    if cli_nm.is_dir():
        # Relative link survives host vs Compose (/workspace) DSH_HOME paths.
        link.symlink_to("../cli/node_modules", target_is_directory=True)


def install_log_troubleshoot_preset(dsh_home: Path) -> None:
    """Copy config/deepseek-harness/agent-presets/log-troubleshoot → .agent-presets/."""
    src = CONFIG_DIR / "agent-presets" / "log-troubleshoot"
    if not src.is_dir():
        raise SystemExit(f"Missing {src}")
    dst = dsh_home / ".agent-presets" / "log-troubleshoot"
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)


def build_settings(*, profile: dict, model: str | None = None) -> dict:
    """dsh settings.yaml payload: Local Ollama provider + default log-troubleshoot preset."""
    ollama = profile.get("ollama", {})
    # Compose sets OLLAMA_BASE_URL=http://ollama:11434/v1 inside the harness container.
    base_url = os.environ.get("OLLAMA_BASE_URL") or ollama.get(
        "base_url", "http://127.0.0.1:11434/v1"
    )
    api_key_env = ollama.get("api_key_env", "OLLAMA_API_KEY")
    models = profile.get("models") or []
    if model and model not in models:
        models = [*models, model]

    model_entries = [
        {"id": mid, "contextWindow": profile.get("context_window", 16384)} for mid in models
    ]
    selected = resolve_default_dsh_model(profile, model)
    settings: dict = {
        "llm-pi-ai": {
            "providers": {
                PROVIDER_ID: {
                    "displayName": "Local Ollama",
                    "apiKeyEnv": api_key_env,
                    "api": "openai-completions",
                    "baseURL": base_url,
                    "models": model_entries,
                }
            }
        },
        "agent-default-model": {
            "provider": PROVIDER_ID,
            "model": selected,
        },
        "permission": {
            "defaultPreset": "workspace-write",
        },
        "agent-presets": {
            "default": "log-troubleshoot",
        },
    }
    return settings


def write_dsh_home(dsh_home: Path, *, profile: dict, model: str | None = None) -> None:
    """Full (re)generation of project-local DSH_HOME."""
    dsh_home.mkdir(parents=True, exist_ok=True)
    os.chmod(dsh_home, 0o700)

    # --- dsh CLI + core settings ---
    dsh_cmd = str(ensure_local_dsh_cli(dsh_home))
    (dsh_home / "settings.yaml").write_text(yaml_dump(build_settings(profile=profile, model=model)) + "\n")

    cred_env = profile.get("ollama", {}).get("api_key_env", "OLLAMA_API_KEY")
    cred_value = profile.get("ollama", {}).get("api_key_value", "ollama-local")
    cred_path = dsh_home / ".credentials.yaml"
    cred_path.write_text(yaml_dump({cred_env: cred_value}) + "\n")
    os.chmod(cred_path, 0o600)

    # --- Workspace instructions (AGENTS.md + optional skill for harness UI) ---
    agents_src = CONFIG_DIR / "dsh-agents.md"
    if not agents_src.is_file():
        raise SystemExit(f"Missing {agents_src}")
    (dsh_home / "AGENTS.md").write_text(agents_src.read_text())

    skill_src = ROOT / "skills" / "esql-log-troubleshoot"
    skill_dst = dsh_home / "skills" / "esql-log-troubleshoot"
    if skill_src.is_dir():
        skill_dst.parent.mkdir(parents=True, exist_ok=True)
        if skill_dst.exists():
            shutil.rmtree(skill_dst)
        shutil.copytree(skill_src, skill_dst)

    # Mirror skill into repo .dsh/ for editors that read project-level dsh skills.
    project_dsh_skills = ROOT / ".dsh" / "skills" / "esql-log-troubleshoot"
    if skill_src.is_dir():
        project_dsh_skills.parent.mkdir(parents=True, exist_ok=True)
        if project_dsh_skills.exists():
            shutil.rmtree(project_dsh_skills)
        shutil.copytree(skill_src, project_dsh_skills)

    # --- ES|QL tool (Elastic CLI) + Cordis composition ---
    es_cli_path = install_harness_plugin(dsh_home, "es-cli.js", "es-cli.js")
    link_plugin_node_modules(dsh_home)

    from setup_elastic_cli_context import write_config as write_elastic_cli_config  # noqa: E402

    write_elastic_cli_config(ROOT / "config" / "elastic-cli" / "elasticrc.yml")

    write_home_cordis_patch(dsh_home, es_cli_plugin=es_cli_path)
    write_web_profile_cordis_patch(dsh_home, profile=profile, model=model)
    install_log_troubleshoot_preset(dsh_home)

    # --- Headless profile: auto-approve tool runs (benchmark scripts) ---
    patch_src = CONFIG_DIR / "headless-approval-never.yml"
    headless_profile = dsh_home / "profiles" / "headless"
    if patch_src.is_file() and headless_profile.is_dir():
        (headless_profile / "cordis.patch.yml").write_text(patch_src.read_text())

    meta = {
        "provider": PROVIDER_ID,
        "models": profile.get("models", []),
        "dsh_home": str(dsh_home),
        "dsh_cmd": dsh_cmd,
        "agent_preset": "log-troubleshoot",
    }
    (dsh_home / "benchmark-meta.json").write_text(json.dumps(meta, indent=2) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="Write project-local DeepSeek Harness config")
    parser.add_argument(
        "--dsh-home",
        type=Path,
        default=DEFAULT_DSH_HOME,
        help="Harness state directory (default: .dsh-benchmark)",
    )
    parser.add_argument("--model", help="Pin a single Ollama model as default")
    args = parser.parse_args()

    profile = load_profile()
    dsh_home = args.dsh_home if args.dsh_home.is_absolute() else ROOT / args.dsh_home
    default_model = resolve_default_dsh_model(profile, args.model)
    write_dsh_home(dsh_home, profile=profile, model=default_model)

    print(f"DSH_HOME={dsh_home}")
    print(f"Default model: {default_model}")
    print(f"Models: {', '.join(profile.get('models', []))}")
    print("Compose harness UI: ./scripts/compose-up.sh --pull-model  → http://127.0.0.1:3080")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
