#!/usr/bin/env python3
"""Write project-local Elastic CLI config from stack.env (for dsh es_cli tool).

The DeepSeek Harness ``es_cli`` plugin runs ``elastic --config-file … --use-context …``.
This script materializes that config under ``config/elastic-cli/elasticrc.yml`` (gitignored)
so host and Compose harness share one context name and credentials.

Sources (via ``harness_setup_lib.load_stack_env``):
  - ``stack.env`` (ES_PORT / KIBANA_PORT / ELASTIC_PASSWORD, or explicit ES_URL)
  - process env overrides when the harness container sets ES_URL to ``http://elasticsearch:9200``

Called from:
  - ``install-host-deps.sh`` (host bootstrap)
  - ``compose/dsh-entrypoint.sh`` (before ``setup_deepseek_harness.py``)
  - ``setup_deepseek_harness.write_dsh_home`` (refresh on every harness setup)
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from harness_setup_lib import load_stack_env  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config" / "elastic-cli"
DEFAULT_CONFIG = CONFIG_DIR / "elasticrc.yml"
# Must match ELASTIC_CLI_CONTEXT default in config/deepseek-harness/plugins/es-cli.js
CONTEXT_NAME = "local-kibana-lab"


def build_elasticrc(env: dict[str, str]) -> str:
    """Render elasticrc YAML for a single named context (ES + Kibana, basic auth)."""
    es_url = env["ES_URL"]
    kb_url = env["KIBANA_URL"]
    password = env["ELASTIC_PASSWORD"]
    return (
        f"current_context: {CONTEXT_NAME}\n"
        "contexts:\n"
        f"  {CONTEXT_NAME}:\n"
        "    elasticsearch:\n"
        f"      url: {es_url}\n"
        "      auth:\n"
        "        username: elastic\n"
        f"        password: {password}\n"
        "    kibana:\n"
        f"      url: {kb_url}\n"
        "      auth:\n"
        "        username: elastic\n"
        f"        password: {password}\n"
    )


def write_config(path: Path, env: dict[str, str] | None = None) -> Path:
    """Write elasticrc to ``path``; restrict permissions (contains ELASTIC_PASSWORD)."""
    env = env or load_stack_env()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(build_elasticrc(env))
    os.chmod(path, 0o600)
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate Elastic CLI config for this stack")
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG,
        help=f"Output path (default: {DEFAULT_CONFIG.relative_to(ROOT)})",
    )
    args = parser.parse_args()
    out = args.config if args.config.is_absolute() else ROOT / args.config
    write_config(out)
    print(f"Wrote {out} (context: {CONTEXT_NAME})")
    try:
        config_arg = out.relative_to(ROOT)
    except ValueError:
        config_arg = out
    print(
        f"Test: elastic --config-file {config_arg} --use-context {CONTEXT_NAME} status"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
