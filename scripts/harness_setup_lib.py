#!/usr/bin/env python3
"""Minimal helpers for DeepSeek Harness setup (stack.env + experiment profile)."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config"


def load_stack_env() -> dict[str, str]:
    """Host URLs from stack.env ports; Compose ES_URL/KIBANA_URL env win (Docker DNS)."""
    es_port = "9200"
    kibana_port = "5601"
    from_file: dict[str, str] = {}
    stack_env = ROOT / "stack.env"
    if stack_env.is_file():
        for line in stack_env.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key == "ES_PORT":
                es_port = val
            elif key == "KIBANA_PORT":
                kibana_port = val
            elif key in (
                "ELASTIC_PASSWORD",
                "ES_URL",
                "KIBANA_URL",
                "OLLAMA_MODEL",
                "DSH_DEFAULT_MODEL",
            ):
                from_file[key] = val
    env: dict[str, str] = {
        "ELASTIC_PASSWORD": os.environ.get("ELASTIC_PASSWORD")
        or from_file.get("ELASTIC_PASSWORD", "changeme"),
        "ES_URL": os.environ.get("ES_URL")
        or from_file.get("ES_URL")
        or f"http://127.0.0.1:{es_port}",
        "KIBANA_URL": os.environ.get("KIBANA_URL")
        or from_file.get("KIBANA_URL")
        or f"http://127.0.0.1:{kibana_port}",
    }
    if os.environ.get("OLLAMA_MODEL"):
        env["OLLAMA_MODEL"] = os.environ["OLLAMA_MODEL"]
    elif from_file.get("OLLAMA_MODEL"):
        env["OLLAMA_MODEL"] = from_file["OLLAMA_MODEL"]
    if os.environ.get("DSH_DEFAULT_MODEL"):
        env["DSH_DEFAULT_MODEL"] = os.environ["DSH_DEFAULT_MODEL"]
    elif from_file.get("DSH_DEFAULT_MODEL"):
        env["DSH_DEFAULT_MODEL"] = from_file["DSH_DEFAULT_MODEL"]
    return env


def load_experiment() -> dict[str, Any]:
    return json.loads((CONFIG / "experiment.json").read_text())
