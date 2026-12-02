#!/usr/bin/env python3
"""Ensure default dsh workspace dir exists and repair empty/mismatched workspace registry."""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def resolve_documents_directory() -> Path:
    raw = os.environ.get("DSH_DOCUMENTS_DIRECTORY", str(ROOT / "dsh-documents"))
    return Path(raw)


def default_workspace_path(documents: Path) -> Path:
    return documents / "deepseek-harness" / "default-workspace"


def repair_workspace_storage(*, dsh_home: Path, documents: Path) -> None:
    storage = dsh_home / "storages" / "workspace.json"
    target_path = str(default_workspace_path(documents))

    default_workspace_path(documents).mkdir(parents=True, exist_ok=True)

    if not storage.is_file():
        print(f"No {storage}; dsh will create workspace storage on first web use.")
        return

    data = json.loads(storage.read_text())
    global_st = data.setdefault("global", {})
    tables = data.setdefault("tables", {}).setdefault("workspaces", {})

    for ws in tables.values():
        path = ws.get("path", "")
        if path.endswith("/deepseek-harness/default-workspace") and path != target_path:
            ws["path"] = target_path
            ws["updatedAt"] = _now_iso()
            print(f"Normalized workspace path → {target_path}")

    workspace_ids: list[str] = list(global_st.get("workspaceIds") or [])
    if not workspace_ids and tables:
        workspace_ids = list(tables.keys())
        global_st["workspaceIds"] = workspace_ids
        print(f"Restored workspaceIds from tables: {workspace_ids}")

    if not workspace_ids and not tables:
        wid = str(uuid.uuid4())
        now = _now_iso()
        tables[wid] = {
            "path": target_path,
            "title": "default-workspace",
            "sessionIds": [],
            "createdAt": now,
            "updatedAt": now,
        }
        global_st["workspaceIds"] = [wid]
        global_st["defaultWorkspaceId"] = wid
        global_st["initialized"] = True
        print(f"Seeded default workspace registry entry {wid} at {target_path}")
    elif workspace_ids and not global_st.get("defaultWorkspaceId"):
        global_st["defaultWorkspaceId"] = workspace_ids[0]

    if workspace_ids and not global_st.get("initialized"):
        global_st["initialized"] = True

    storage.write_text(json.dumps(data, indent=2) + "\n")


def main() -> int:
    dsh_home = Path(os.environ.get("DSH_HOME", str(ROOT / ".dsh-benchmark")))
    documents = resolve_documents_directory()
    repair_workspace_storage(dsh_home=dsh_home, documents=documents)
    print(f"Documents: {documents}")
    print(f"Default workspace: {default_workspace_path(documents)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
