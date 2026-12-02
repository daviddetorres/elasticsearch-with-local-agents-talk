#!/usr/bin/env python3
"""Load benchmark case indices into local Elasticsearch (this repo's fixtures/cases).

Flow:
  1. Discover JSON specs under fixtures/cases/case-*.json (not *-loaded.json).
  2. For each case, call benchmark_case_lib.generate_documents (GENERATORS registry).
  3. bulk_index recreates the index mapping and POSTs /_bulk to ES.
  4. Optionally create Kibana data views; write case-{id}-loaded.json metadata.

Credentials and URLs come from stack.env via harness_setup_lib.load_stack_env
(override with ES_URL / ELASTIC_PASSWORD in the environment).

Example (Compose stack already up):

  python3 scripts/load_benchmark_cases.py
  python3 scripts/load_benchmark_cases.py --case a --strict
  python3 scripts/load_benchmark_cases.py --create-data-views
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from benchmark_case_lib import (  # noqa: E402
    FIXTURES,
    bulk_index,
    case_spec_paths,
    create_data_view,
    generate_documents,
    list_case_ids,
    load_case_spec,
    load_case_spec_file,
    register_stub_generators,
    write_loaded_metadata,
)
from harness_setup_lib import load_stack_env  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Load lab benchmark cases into Elasticsearch")
    parser.add_argument(
        "--case",
        help="Load a single case_id only (see fixtures/cases/case-*.json)",
    )
    parser.add_argument(
        "--create-data-views",
        action="store_true",
        help="Create Kibana data views (requires Kibana up; ES|QL-only runs can omit)",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Fail if any selected case has no generator or produces zero documents",
    )
    args = parser.parse_args()

    # --- Spec discovery ---
    specs_dir = FIXTURES
    if not specs_dir.is_dir() or not case_spec_paths():
        print(f"No case specs found under {specs_dir}/case-*.json", file=sys.stderr)
        return 1

    # Ensure every known case_id has a GENERATORS entry (stubs return [] until implemented).
    all_ids = list_case_ids()
    register_stub_generators(all_ids)

    if args.case:
        try:
            selected = [load_case_spec(args.case)]
        except FileNotFoundError as e:
            print(e, file=sys.stderr)
            return 1
    else:
        selected = [load_case_spec_file(p) for p in case_spec_paths()]

    env = load_stack_env()
    print(f"Elasticsearch: {env['ES_URL']} (elastic / *****)")

    # --- Load each case: generate → bulk → optional data view → metadata file ---
    had_empty = False
    for spec in selected:
        case_id = spec["case_id"]
        index = spec["index"]
        docs = generate_documents(spec)
        if not docs:
            had_empty = True
            msg = f"case {case_id}: no documents (generator not implemented or empty)"
            if args.strict:
                print(f"ERROR: {msg}", file=sys.stderr)
                return 1
            print(f"  skip {msg}")
            continue

        print(f"Loading case {case_id}: {len(docs)} docs -> {index}")
        bulk_index(index, docs, env)

        if args.create_data_views:
            view_name = spec.get("data_view_name") or f"Lab case {case_id.upper()}"
            try:
                create_data_view(index, str(view_name), env)
                print(f"  data view: {view_name}")
            except RuntimeError as e:
                print(f"  data view warning: {e}")

        out = write_loaded_metadata(spec, len(docs))
        print(f"  wrote {out.relative_to(out.parent.parent.parent)}")

    if had_empty and not args.strict:
        print(
            "\nSome cases were skipped. Implement generators in benchmark_case_lib.py "
            "(GENERATORS[case_id]) when case data is ready."
        )

    print("Done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
