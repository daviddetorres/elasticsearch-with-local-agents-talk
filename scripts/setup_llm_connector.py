#!/usr/bin/env python3
"""Wire Kibana Agent Builder to the Compose Ollama service via a GenAI connector.

What this script does (idempotent where Kibana allows):
  1. Ensures a **Generative AI** connector (`.gen-ai`, provider **Other**) points at
     Ollama's OpenAI-compatible chat endpoint inside Docker (`http://ollama:11434/v1/chat/completions`).
  2. Creates or replaces the **bench-troubleshoot** agent with ES|QL tool + instructions.

When to run:
  - Automatically from `compose-up.sh` when `LLM_SETUP=true` or `--agent-builder`.
  - Manually after editing `prompts/agent-builder-instructions.md`:
      python3 scripts/setup_llm_connector.py

Configuration (stack.env, highest precedence: process env):
  OLLAMA_HOST              Docker DNS name for Ollama (default `ollama`, not 127.0.0.1)
  AGENT_BUILDER_OLLAMA_MODEL  Ollama tag for connector `defaultModel` (tool-friendly)
  DSH_DEFAULT_MODEL        Fallback if AGENT_BUILDER_OLLAMA_MODEL unset
  OLLAMA_MODEL             Used only if neither above is set (r1 → forced llama3.2:3b)
  OLLAMA_CONNECTOR_NAME, AGENT_BUILDER_ID, AGENT_BUILDER_NAME, AGENT_EXTRA_TOOLS, …

Host calls Kibana at KIBANA_URL (127.0.0.1:5601). Kibana calls Ollama at OLLAMA_API_URL.

Output: reports/agent-builder/setup.json
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from benchmark_case_lib import es_auth_header  # noqa: E402
from harness_setup_lib import load_stack_env  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent

# Required on Agent Builder REST calls (Kibana x-elastic-api-version).
AGENT_BUILDER_API_VERSION = "2023-10-31"

# Minimal tool set for log investigations; small local models behave best with execute_esql alone.
DEFAULT_TOOLS = [
    "platform.core.execute_esql",
]

# Older lab runs registered per-case tools; remove so agents don't pick stale definitions.
LEGACY_CUSTOM_TOOL_IDS = [
    "bench.case_a_errors",
    "bench.case_b_recent_errors",
    "bench.case_c_errors",
    "bench.errors_by_service",
    "bench.recent_errors_by_service",
]

STACK_LLM_KEYS = (
    "OLLAMA_MODEL",
    "OLLAMA_CONNECTOR_NAME",
    "OLLAMA_HOST",
    "OLLAMA_PORT",
    "OLLAMA_API_PATH",
    "OLLAMA_API_URL",
    "OLLAMA_API_KEY",
    "OLLAMA_ENABLE_NATIVE_FUNCTION_CALLING",
    "AGENT_BUILDER_OLLAMA_MODEL",
    "AGENT_BUILDER_ID",
    "AGENT_BUILDER_NAME",
    "AGENT_EXTRA_TOOLS",
    "DSH_DEFAULT_MODEL",
    "LLM_SETUP",
)


def _read_stack_env_file() -> dict[str, str]:
    """Parse stack.env keys not merged by harness_setup_lib (LLM / Agent Builder)."""
    out: dict[str, str] = {}
    stack_env = ROOT / "stack.env"
    if not stack_env.is_file():
        return out
    for line in stack_env.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        out[key.strip()] = val.strip().strip('"').strip("'")
    return out


def resolve_agent_builder_model(env: dict[str, str]) -> str:
    """Pick connector `defaultModel`; prefer explicit tool models over reasoning-only OLLAMA_MODEL."""
    for key in ("AGENT_BUILDER_OLLAMA_MODEL", "DSH_DEFAULT_MODEL"):
        if env.get(key):
            return env[key]
    pull = env.get("OLLAMA_MODEL") or ""
    if "r1" in pull.lower():
        return "llama3.2:3b"
    return pull or "llama3.2:3b"


def load_llm_env() -> dict[str, str]:
    """Merge stack.env + env vars and apply Compose-friendly defaults for Ollama URL."""
    env = load_stack_env()
    env.update(_read_stack_env_file())
    for key in STACK_LLM_KEYS:
        if os.environ.get(key):
            env[key] = os.environ[key]

    agent_model = resolve_agent_builder_model(env)
    env["AGENT_BUILDER_OLLAMA_MODEL"] = agent_model
    env.setdefault("OLLAMA_HOST", "ollama")
    env.setdefault("OLLAMA_PORT", env.get("OLLAMA_PORT") or "11434")
    env.setdefault("OLLAMA_API_PATH", "/v1/chat/completions")
    env.setdefault("OLLAMA_API_KEY", "ollama-local")
    env.setdefault("OLLAMA_ENABLE_NATIVE_FUNCTION_CALLING", "true")
    env.setdefault("OLLAMA_CONNECTOR_NAME", f"Ollama {agent_model}")
    env.setdefault("AGENT_BUILDER_ID", "bench-troubleshoot")
    env.setdefault("AGENT_BUILDER_NAME", "Benchmark Troubleshoot Agent")

    extra_tools = env.get("AGENT_EXTRA_TOOLS", "").strip()
    if extra_tools:
        env["_AGENT_EXTRA_TOOLS"] = [t.strip() for t in extra_tools.split(",") if t.strip()]
    else:
        env["_AGENT_EXTRA_TOOLS"] = []

    if not env.get("OLLAMA_API_URL"):
        env["OLLAMA_API_URL"] = (
            f"http://{env['OLLAMA_HOST']}:{env['OLLAMA_PORT']}{env['OLLAMA_API_PATH']}"
        )
    return env


# --- Kibana HTTP (Actions + Agent Builder APIs) ---


def kibana_request(
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    *,
    env: dict[str, str],
    extra_headers: dict[str, str] | None = None,
) -> Any:
    """Authenticated Kibana request as `elastic` (stack.env ELASTIC_PASSWORD)."""
    headers = {
        "Authorization": es_auth_header(env["ELASTIC_PASSWORD"]),
        "kbn-xsrf": "true",
        "Content-Type": "application/json",
        "x-elastic-internal-origin": "Kibana",
    }
    if extra_headers:
        headers.update(extra_headers)
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        f"{env['KIBANA_URL']}{path}", data=data, method=method, headers=headers
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read().decode()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        detail = e.read().decode() if e.fp else ""
        raise RuntimeError(f"Kibana {method} {path} -> HTTP {e.code}: {detail[:800]}") from e


def wait_for_kibana(env: dict[str, str], timeout_sec: int = 300) -> None:
    """Poll until /api/status succeeds (compose-up may have already waited)."""
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        try:
            kibana_request("GET", "/api/status", env=env)
            return
        except Exception:
            time.sleep(5)
    raise TimeoutError(f"Kibana not ready at {env['KIBANA_URL']} after {timeout_sec}s")


# --- GenAI connector (Stack Management → Connectors) ---


def find_connector_by_name(env: dict[str, str], name: str) -> dict[str, Any] | None:
    connectors = kibana_request("GET", "/api/actions/connectors", env=env)
    if not isinstance(connectors, list):
        return None
    for connector in connectors:
        if connector.get("name") == name:
            return connector
    return None


def create_connector(env: dict[str, str]) -> str:
    """Create `.gen-ai` connector or reuse existing one with the same display name."""
    existing = find_connector_by_name(env, env["OLLAMA_CONNECTOR_NAME"])
    if existing:
        print(f"  connector exists: {existing['id']} ({existing['name']})")
        return str(existing["id"])

    native_fc = str(env.get("OLLAMA_ENABLE_NATIVE_FUNCTION_CALLING", "true")).lower() in (
        "1",
        "true",
        "yes",
    )
    payload = {
        "name": env["OLLAMA_CONNECTOR_NAME"],
        "connector_type_id": ".gen-ai",
        "config": {
            "apiProvider": "Other",
            "apiUrl": env["OLLAMA_API_URL"],
            "defaultModel": env["AGENT_BUILDER_OLLAMA_MODEL"],
            # Required for Agent Builder to send OpenAI-style tool calls to Ollama.
            "enableNativeFunctionCalling": native_fc,
        },
        "secrets": {"apiKey": env["OLLAMA_API_KEY"]},
    }
    result = kibana_request("POST", "/api/actions/connector", payload, env=env)
    connector_id = str(result["id"])
    print(f"  created connector: {connector_id} ({env['OLLAMA_CONNECTOR_NAME']})")
    return connector_id


# --- Agent Builder agents + tools ---


def ab_headers() -> dict[str, str]:
    return {"elastic-api-version": AGENT_BUILDER_API_VERSION}


def delete_agent_if_exists(env: dict[str, str], agent_id: str) -> None:
    """Replace agent on re-run; instructions and tool list may have changed."""
    headers = ab_headers()
    try:
        kibana_request(
            "DELETE",
            f"/api/agent_builder/agents/{agent_id}",
            env=env,
            extra_headers=headers,
        )
        print(f"  removed existing agent: {agent_id}")
    except RuntimeError as e:
        if "HTTP 404" in str(e):
            return
        raise


def remove_legacy_custom_tools(env: dict[str, str]) -> None:
    headers = ab_headers()
    for tool_id in LEGACY_CUSTOM_TOOL_IDS:
        try:
            kibana_request(
                "DELETE",
                f"/api/agent_builder/tools/{tool_id}?force=true",
                env=env,
                extra_headers=headers,
            )
            print(f"  removed legacy tool: {tool_id}")
        except RuntimeError as e:
            if "HTTP 404" in str(e):
                continue
            print(f"  warn: could not remove {tool_id}: {e}")


def agent_tool_ids(env: dict[str, str]) -> list[str]:
    tools = list(DEFAULT_TOOLS)
    for tool_id in env.get("_AGENT_EXTRA_TOOLS", []):
        if tool_id not in tools:
            tools.append(tool_id)
    return tools


def load_agent_instructions() -> str:
    """Primary prompt file for Agent Builder; persona is a fallback only."""
    for rel in (
        "prompts/agent-builder-instructions.md",
        "config/deepseek-harness/investigation-persona.md",
    ):
        path = ROOT / rel
        if path.is_file():
            return path.read_text().strip()
    raise FileNotFoundError(
        "Missing prompts/agent-builder-instructions.md (copy from local-kibana-stack or add persona)."
    )


def create_agent(env: dict[str, str], connector_id: str) -> str:
    """Register bench-troubleshoot agent bound to the Ollama GenAI connector."""
    agent_id = env["AGENT_BUILDER_ID"]
    instructions = load_agent_instructions()
    delete_agent_if_exists(env, agent_id)

    payload = {
        "id": agent_id,
        "name": env["AGENT_BUILDER_NAME"],
        "description": "Investigates synthetic bench-case log indices using ES|QL.",
        "avatar_color": "#BFDBFF",
        "avatar_symbol": "BT",
        "configuration": {
            "instructions": instructions,
            "connector_ids": [connector_id],
            "tools": [{"tool_ids": agent_tool_ids(env)}],
            "skill_ids": [],
            "enable_elastic_capabilities": False,
        },
    }
    headers = ab_headers()
    kibana_request("POST", "/api/agent_builder/agents", payload, env=env, extra_headers=headers)
    print(f"  created agent: {agent_id} (connector {connector_id})")
    return agent_id


def write_setup_report(env: dict[str, str], connector_id: str, agent_id: str) -> Path:
    out_dir = ROOT / "reports" / "agent-builder"
    out_dir.mkdir(parents=True, exist_ok=True)
    report = {
        "connector_id": connector_id,
        "connector_name": env["OLLAMA_CONNECTOR_NAME"],
        "connector_url": env["OLLAMA_API_URL"],
        "model": env["AGENT_BUILDER_OLLAMA_MODEL"],
        "agent_id": agent_id,
        "agent_name": env["AGENT_BUILDER_NAME"],
        "kibana_url": env["KIBANA_URL"],
        "tools": agent_tool_ids(env),
        "instructions": "prompts/agent-builder-instructions.md",
    }
    path = out_dir / "setup.json"
    path.write_text(json.dumps(report, indent=2) + "\n")
    return path


def main() -> int:
    env = load_llm_env()
    print("=== Kibana Ollama connector + Agent Builder setup ===")
    print(f"  Kibana:    {env['KIBANA_URL']}")
    print(f"  Model:     {env['AGENT_BUILDER_OLLAMA_MODEL']}")
    print(f"  Connector: {env['OLLAMA_CONNECTOR_NAME']}")
    print(f"  API URL:   {env['OLLAMA_API_URL']}")

    wait_for_kibana(env)
    connector_id = create_connector(env)
    agent_id = create_agent(env, connector_id)
    remove_legacy_custom_tools(env)
    report_path = write_setup_report(env, connector_id, agent_id)

    print()
    print("Agent Builder setup complete.")
    print(f"  Report: {report_path.relative_to(ROOT)}")
    print(f"  Open:   {env['KIBANA_URL']}/app/agent_builder/agents")
    print(f"  Agent:  {agent_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
