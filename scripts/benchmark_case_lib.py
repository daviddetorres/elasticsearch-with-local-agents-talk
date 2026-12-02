#!/usr/bin/env python3
"""Benchmark case specs, document generators, and Elasticsearch bulk load for this lab.

Used by ``load_benchmark_cases.py``. Case JSON lives in ``fixtures/cases/``; synthetic
log documents are produced by callables in ``GENERATORS`` (keyed by ``case_id``).

Index names use the ``bench-case-*`` prefix (plain indices, not data streams) so they
align with the DeepSeek Harness persona and ES|QL tooling in this repo.
"""
from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from harness_setup_lib import load_stack_env

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "fixtures" / "cases"

# Field mapping for all bench-case-* indices; generators should emit these keys.
LOG_DOC_MAPPING: dict[str, Any] = {
    "properties": {
        "@timestamp": {"type": "date"},
        "service.name": {"type": "keyword"},
        "log.level": {"type": "keyword"},
        "message": {"type": "text"},
        "host.name": {"type": "keyword"},
        "response.status_code": {"type": "integer"},
        "environment": {"type": "keyword"},
        "trace.id": {"type": "keyword"},
    }
}

_K8S_FIELD_TYPES: dict[str, Any] = {
    "event.dataset": {"type": "keyword"},
    "event.category": {"type": "keyword"},
    "event.reason": {"type": "keyword"},
    "event.type": {"type": "keyword"},
    "log.logger": {"type": "keyword"},
    "metricset.name": {"type": "keyword"},
    "kubernetes.namespace.name": {"type": "keyword"},
    "kubernetes.deployment.name": {"type": "keyword"},
    "kubernetes.pod.name": {"type": "keyword"},
    "kubernetes.container.name": {"type": "keyword"},
    "kubernetes.node.name": {"type": "keyword"},
    "kubernetes.event.source.component": {"type": "keyword"},
    "kubernetes.container.memory.usage.bytes": {"type": "long"},
    "kubernetes.container.memory.working_set.bytes": {"type": "long"},
    "kubernetes.container.memory.limit.bytes": {"type": "long"},
    "kubernetes.container.memory.request.bytes": {"type": "long"},
    "kubernetes.container.status.last_terminated.reason": {"type": "keyword"},
    "kubernetes.container.status.last_terminated.exit_code": {"type": "integer"},
    "kubernetes.container.status.restarts": {"type": "integer"},
    "prometheus.labels.metric": {"type": "keyword"},
    "prometheus.labels.reason": {"type": "keyword"},
}

BENCH_CASE_B_MAPPING: dict[str, Any] = {
    "properties": {
        **LOG_DOC_MAPPING["properties"],
        **_K8S_FIELD_TYPES,
    }
}


def index_mapping(index: str) -> dict[str, Any]:
    if index == "bench-case-b":
        return BENCH_CASE_B_MAPPING
    return LOG_DOC_MAPPING

# (spec dict from JSON, reference time UTC) -> list of source documents for _bulk.
CaseGenerator = Callable[[dict[str, Any], datetime], list[dict[str, Any]]]

# Implement real generators as generate_case_a, etc., then GENERATORS["a"] = generate_case_a.
GENERATORS: dict[str, CaseGenerator] = {}


def es_auth_header(password: str) -> str:
    """Basic auth header for elastic user (stack.env ELASTIC_PASSWORD)."""
    token = base64.b64encode(f"elastic:{password}".encode()).decode()
    return f"Basic {token}"


# --- Case spec I/O ---


def case_spec_paths() -> list[Path]:
    """JSON specs under fixtures/cases/ (excludes *-loaded.json write-back metadata)."""
    if not FIXTURES.is_dir():
        return []
    paths = sorted(FIXTURES.glob("case-*.json"))
    return [p for p in paths if not p.name.endswith("-loaded.json")]


def load_case_spec_file(path: Path) -> dict[str, Any]:
    """Parse one case-*.json; require case_id and target index name."""
    data = json.loads(path.read_text())
    if not isinstance(data, dict):
        raise ValueError(f"Case spec must be a JSON object: {path}")
    case_id = str(data.get("case_id") or "").strip()
    index = str(data.get("index") or "").strip()
    if not case_id:
        raise ValueError(f"Missing case_id in {path}")
    if not index:
        raise ValueError(f"Missing index in {path}")
    return data


def load_case_spec(case_id: str) -> dict[str, Any]:
    """Find spec by case_id across all case-*.json files."""
    for path in case_spec_paths():
        spec = load_case_spec_file(path)
        if spec["case_id"] == case_id:
            return spec
    raise FileNotFoundError(f"No case spec with case_id={case_id!r} under {FIXTURES}")


def list_case_ids() -> list[str]:
    return [load_case_spec_file(p)["case_id"] for p in case_spec_paths()]


def generate_documents(spec: dict[str, Any], now: datetime | None = None) -> list[dict[str, Any]]:
    """Run GENERATORS[case_id]; return [] if no generator registered."""
    case_id = spec["case_id"]
    gen = GENERATORS.get(case_id)
    if gen is None:
        return []
    return gen(spec, now or datetime.now(timezone.utc))


# --- Elasticsearch ---


def bulk_index(index: str, docs: list[dict[str, Any]], env: dict[str, str] | None = None) -> None:
    """Replace index contents: DELETE (ignore 404), PUT mapping, optional _bulk, _refresh."""
    env = env or load_stack_env()
    auth = es_auth_header(env["ELASTIC_PASSWORD"])
    base = env["ES_URL"].rstrip("/")

    delete_req = urllib.request.Request(
        f"{base}/{index}",
        method="DELETE",
        headers={"Authorization": auth},
    )
    try:
        urllib.request.urlopen(delete_req, timeout=30)
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise

    create_req = urllib.request.Request(
        f"{base}/{index}",
        data=json.dumps({"mappings": index_mapping(index)}).encode(),
        method="PUT",
        headers={"Authorization": auth, "Content-Type": "application/json"},
    )
    try:
        urllib.request.urlopen(create_req, timeout=60)
    except urllib.error.HTTPError as e:
        # Index may already exist with same mapping from a partial run; continue to bulk.
        if e.code != 400:
            raise

    if not docs:
        refresh = urllib.request.Request(
            f"{base}/{index}/_refresh",
            method="POST",
            headers={"Authorization": auth},
        )
        urllib.request.urlopen(refresh, timeout=30)
        return

    lines: list[str] = []
    for doc in docs:
        lines.append(json.dumps({"index": {"_index": index}}))
        lines.append(json.dumps(doc))
    bulk_req = urllib.request.Request(
        f"{base}/_bulk",
        data=("\n".join(lines) + "\n").encode(),
        method="POST",
        headers={"Authorization": auth, "Content-Type": "application/x-ndjson"},
    )
    with urllib.request.urlopen(bulk_req, timeout=120) as resp:
        result = json.loads(resp.read().decode())
        if result.get("errors"):
            raise RuntimeError(f"bulk errors: {json.dumps(result)[:800]}")

    refresh = urllib.request.Request(
        f"{base}/{index}/_refresh",
        method="POST",
        headers={"Authorization": auth},
    )
    urllib.request.urlopen(refresh, timeout=30)


# --- Kibana (optional; load_benchmark_cases --create-data-views) ---


def kibana_api(
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    env: dict[str, str] | None = None,
) -> Any:
    """Authenticated Kibana REST call (same elastic user as ES)."""
    env = env or load_stack_env()
    headers = {
        "Authorization": es_auth_header(env["ELASTIC_PASSWORD"]),
        "kbn-xsrf": "true",
        "Content-Type": "application/json",
    }
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        f"{env['KIBANA_URL'].rstrip('/')}{path}",
        data=data,
        method=method,
        headers=headers,
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read().decode()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        body_text = e.read().decode() if e.fp else ""
        if e.code in (400, 409) and "already exists" in body_text.lower():
            return {"duplicate": True}
        raise RuntimeError(f"Kibana {method} {path} -> HTTP {e.code}: {body_text[:500]}") from e


def create_data_view(index: str, name: str, env: dict[str, str] | None = None) -> None:
    """Register a Discover data view for one bench index (@timestamp as time field)."""
    kibana_api(
        "POST",
        "/api/data_views/data_view",
        {"data_view": {"title": index, "name": name, "timeFieldName": "@timestamp"}},
        env,
    )


def write_loaded_metadata(spec: dict[str, Any], doc_count: int) -> Path:
    """Record last successful load under fixtures/cases/case-{id}-loaded.json."""
    case_id = spec["case_id"]
    out = FIXTURES / f"case-{case_id}-loaded.json"
    FIXTURES.mkdir(parents=True, exist_ok=True)
    meta = {
        "case_id": case_id,
        "index": spec["index"],
        "doc_count": doc_count,
        "spec": spec,
    }
    out.write_text(json.dumps(meta, indent=2) + "\n")
    return out


# --- Generators ---


def _doc(
    ts: datetime,
    service: str,
    level: str,
    message: str,
    status: int,
    host: str,
    trace_id: str | None = None,
) -> dict[str, Any]:
    d: dict[str, Any] = {
        "@timestamp": ts.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
        "service.name": service,
        "log.level": level,
        "message": message,
        "host.name": host,
        "response.status_code": status,
        "environment": "production",
    }
    if trace_id:
        d["trace.id"] = trace_id
    return d


def generate_case_a(spec: dict[str, Any], now: datetime) -> list[dict[str, Any]]:
    """shop → cart → cart-db: cart-db silent; cart logs 503 calling cart-db; shop logs cart failures."""
    _ = spec
    start = now - timedelta(hours=2)
    docs: list[dict[str, Any]] = []
    services = ["shop", "cart", "cart-db"]
    t = start
    while t < now - timedelta(minutes=35):
        for i, svc in enumerate(services):
            docs.append(
                _doc(
                    t + timedelta(seconds=i * 9),
                    svc,
                    "info",
                    f"GET /health 200 ok on {svc}",
                    200,
                    f"host-{i % 3 + 1}",
                )
            )
            docs.append(
                _doc(
                    t + timedelta(seconds=18 + i * 11),
                    svc,
                    "info",
                    f"POST /api/{svc}/process completed",
                    200,
                    f"host-{(i + 1) % 3 + 1}",
                )
            )
        t += timedelta(minutes=4)

    outage_start = now - timedelta(minutes=32)
    cart_msgs = [
        "GET /internal/cart-db/items failed: upstream cart-db returned 503 Service Unavailable",
        "POST /internal/cart-db/persist failed: dependency cart-db unavailable",
        "cart-db upstream timeout after 503 from cart-db",
        "Failed to reach cart-db: HTTP 503 Service Unavailable",
    ]
    for i in range(12):
        trace = f"trace-a-{i // 2}"
        docs.append(
            _doc(
                outage_start + timedelta(minutes=i * 2),
                "cart",
                "error",
                cart_msgs[i % len(cart_msgs)],
                503,
                f"host-{i % 2 + 1}",
                trace_id=trace,
            )
        )

    shop_start = outage_start + timedelta(minutes=6)
    shop_msgs = [
        "POST /api/shop/checkout failed: cart service returned error",
        "shop checkout error: dependency cart unavailable",
        "GET /api/shop/cart failed: upstream cart returned 502 Bad Gateway",
        "shop request failed calling cart API",
    ]
    for i in range(7):
        docs.append(
            _doc(
                shop_start + timedelta(minutes=i * 3),
                "shop",
                "error",
                shop_msgs[i % len(shop_msgs)],
                502 if i % 2 == 0 else 504,
                f"host-{i % 2 + 2}",
                trace_id=f"trace-a-{i // 2}",
            )
        )

    return docs


GENERATORS["a"] = generate_case_a


# --- Case B: Kubernetes OOMKill (cart-db memory leak) ---

K8S_NAMESPACE = "checkout"
K8S_NODE = "worker-03"
K8S_PODS: dict[str, tuple[str, str]] = {
    "shop": ("shop", "shop-6d7f8c9-k2mnp"),
    "cart": ("cart", "cart-5b6c7d8-j4hfg"),
    "cart-db": ("cart-db", "cart-db-7f8c9d-kl2mn"),
}
MIB = 1024 * 1024
CART_DB_MEMORY_LIMIT = 512 * MIB
CART_DB_MEMORY_REQUEST = 256 * MIB
OTHER_MEMORY_LIMIT = 256 * MIB
OTHER_MEMORY_REQUEST = 128 * MIB


def _format_ts(ts: datetime) -> str:
    return ts.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _k8s_identity(service: str) -> dict[str, str]:
    deployment, pod = K8S_PODS[service]
    return {
        "kubernetes.namespace.name": K8S_NAMESPACE,
        "kubernetes.deployment.name": deployment,
        "kubernetes.pod.name": pod,
        "kubernetes.container.name": deployment,
        "kubernetes.node.name": K8S_NODE,
    }


def _k8s_app_log(
    ts: datetime,
    service: str,
    level: str,
    message: str,
    *,
    status: int = 0,
    trace_id: str | None = None,
) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "@timestamp": _format_ts(ts),
        "service.name": service,
        "log.level": level,
        "message": message,
        "host.name": K8S_NODE,
        "response.status_code": status,
        "environment": "production",
        "event.dataset": "kubernetes.container_logs",
        "event.category": "process",
        **_k8s_identity(service),
    }
    if trace_id:
        doc["trace.id"] = trace_id
    return doc


def _k8s_kubelet_log(
    ts: datetime,
    service: str,
    level: str,
    message: str,
    *,
    event_reason: str | None = None,
    event_type: str | None = None,
    terminated_reason: str | None = None,
    exit_code: int | None = None,
) -> dict[str, Any]:
    doc = _k8s_app_log(ts, service, level, message, status=0)
    doc["log.logger"] = "kubelet"
    doc["kubernetes.event.source.component"] = "kubelet"
    if event_reason:
        doc["event.reason"] = event_reason
    if event_type:
        doc["event.type"] = event_type
    if terminated_reason:
        doc["kubernetes.container.status.last_terminated.reason"] = terminated_reason
    if exit_code is not None:
        doc["kubernetes.container.status.last_terminated.exit_code"] = exit_code
    return doc


def _container_usage_metric(ts: datetime, service: str, usage_bytes: int) -> dict[str, Any]:
    return {
        "@timestamp": _format_ts(ts),
        "service.name": service,
        "environment": "production",
        "host.name": K8S_NODE,
        "event.dataset": "kubernetes.container",
        "event.category": "metric",
        "metricset.name": "container",
        "kubernetes.container.memory.usage.bytes": usage_bytes,
        "kubernetes.container.memory.working_set.bytes": usage_bytes,
        **_k8s_identity(service),
    }


def _ksm_limit_metric(ts: datetime, service: str) -> dict[str, Any]:
    if service == "cart-db":
        limit_b, request_b = CART_DB_MEMORY_LIMIT, CART_DB_MEMORY_REQUEST
    else:
        limit_b, request_b = OTHER_MEMORY_LIMIT, OTHER_MEMORY_REQUEST
    return {
        "@timestamp": _format_ts(ts),
        "service.name": service,
        "environment": "production",
        "host.name": K8S_NODE,
        "event.dataset": "kubernetes.state_container",
        "event.category": "metric",
        "metricset.name": "state_container",
        "kubernetes.container.memory.limit.bytes": limit_b,
        "kubernetes.container.memory.request.bytes": request_b,
        "prometheus.labels.metric": "kube_pod_container_resource_limits_memory_bytes",
        **_k8s_identity(service),
    }


def _ksm_status_metric(
    ts: datetime,
    service: str,
    *,
    restarts: int,
    terminated_reason: str | None = None,
    exit_code: int | None = None,
) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "@timestamp": _format_ts(ts),
        "service.name": service,
        "environment": "production",
        "host.name": K8S_NODE,
        "event.dataset": "kubernetes.state_container",
        "event.category": "metric",
        "metricset.name": "state_container",
        "kubernetes.container.status.restarts": restarts,
        "prometheus.labels.metric": "kube_pod_container_status_last_terminated_reason",
        **_k8s_identity(service),
    }
    if terminated_reason:
        doc["kubernetes.container.status.last_terminated.reason"] = terminated_reason
        doc["prometheus.labels.reason"] = terminated_reason
    if exit_code is not None:
        doc["kubernetes.container.status.last_terminated.exit_code"] = exit_code
    return doc


def generate_case_b(spec: dict[str, Any], now: datetime) -> list[dict[str, Any]]:
    """checkout namespace: cart-db memory leak → OOMKilled → restart → cart/shop errors."""
    _ = spec
    docs: list[dict[str, Any]] = []
    oom_time = now - timedelta(minutes=10)
    leak_start = oom_time - timedelta(minutes=25)
    start = now - timedelta(hours=2)
    recovery_end = oom_time + timedelta(minutes=4)
    cascade_start = recovery_end + timedelta(minutes=2)

    # Baseline + leak app logs and sparse shop/cart INFO
    t = start
    while t < oom_time:
        for svc in ("shop", "cart", "cart-db"):
            docs.append(
                _k8s_app_log(
                    t,
                    svc,
                    "info",
                    f"GET /health 200 ok on {svc}",
                    status=200,
                )
            )
        if t >= leak_start and t < oom_time:
            leak_minutes = (t - leak_start).total_seconds() / 60.0
            pct = min(95, 70 + int(leak_minutes * 1.2))
            docs.append(
                _k8s_app_log(
                    t + timedelta(seconds=15),
                    "cart-db",
                    "warn",
                    f"heap usage {pct}% of max; GC pause {800 + int(leak_minutes * 20)}ms",
                )
            )
            if int(leak_minutes) % 5 == 0:
                docs.append(
                    _k8s_app_log(
                        t + timedelta(seconds=30),
                        "cart-db",
                        "warn",
                        "unable to allocate buffer; retrying allocation",
                    )
                )
        t += timedelta(minutes=4)

    # Usage metrics: cart-db every 30s from start to oom; shop/cart every 5 min
    usage_t = start
    leak_duration_sec = max(1, (oom_time - leak_start).total_seconds())
    while usage_t <= oom_time:
        if usage_t < leak_start:
            usage_b = 200 * MIB
        else:
            progress = (usage_t - leak_start).total_seconds() / leak_duration_sec
            usage_b = int((200 + progress * 310) * MIB)
            usage_b = min(usage_b, CART_DB_MEMORY_LIMIT - 2 * MIB)
        docs.append(_container_usage_metric(usage_t, "cart-db", usage_b))
        usage_t += timedelta(seconds=30)

    for svc in ("shop", "cart"):
        metric_t = start
        base = 90 * MIB if svc == "shop" else 100 * MIB
        while metric_t <= now:
            docs.append(_container_usage_metric(metric_t, svc, base + (int(metric_t.minute) % 3) * MIB))
            metric_t += timedelta(minutes=5)

    # Post-OOM cart-db usage (low) until now
    usage_t = recovery_end
    while usage_t <= now:
        docs.append(_container_usage_metric(usage_t, "cart-db", 190 * MIB))
        usage_t += timedelta(seconds=30)

    # KSM limits every 5 min for all services
    ksm_t = start
    while ksm_t <= now:
        for svc in K8S_PODS:
            docs.append(_ksm_limit_metric(ksm_t, svc))
        ksm_t += timedelta(minutes=5)

    # KSM status: restarts 0 before OOM; OOMKilled at/after oom; cleared after recovery
    status_t = start
    while status_t < oom_time:
        docs.append(_ksm_status_metric(status_t, "cart-db", restarts=0))
        status_t += timedelta(minutes=10)

    for offset in (0, 5, 15, 25):
        docs.append(
            _ksm_status_metric(
                oom_time + timedelta(minutes=offset),
                "cart-db",
                restarts=1,
                terminated_reason="OOMKilled",
                exit_code=137,
            )
        )

    docs.append(_ksm_status_metric(recovery_end + timedelta(minutes=10), "cart-db", restarts=1))

    # OOM kubelet logs
    docs.append(
        _k8s_kubelet_log(
            oom_time,
            "cart-db",
            "warning",
            "Container cart-db killed: OOMKilled, memory limit 512Mi",
            event_reason="OOMKilling",
            event_type="Warning",
            terminated_reason="OOMKilled",
            exit_code=137,
        )
    )
    docs.append(
        _k8s_kubelet_log(
            oom_time + timedelta(seconds=2),
            "cart-db",
            "warning",
            "Container cart-db terminated with exit code 137 (OOMKilled)",
            event_reason="OOMKilled",
            terminated_reason="OOMKilled",
            exit_code=137,
        )
    )

    # Startup burst
    startup: list[tuple[timedelta, str, str, str]] = [
        (timedelta(seconds=8), "info", "Created container cart-db", "kubelet"),
        (timedelta(seconds=12), "info", "Started container cart-db", "kubelet"),
        (timedelta(seconds=20), "info", "Readiness probe succeeded for cart-db", "kubelet"),
        (timedelta(seconds=25), "info", "cart-db starting; pid=1", "app"),
        (timedelta(seconds=35), "info", "database connection pool ready", "app"),
        (timedelta(seconds=40), "info", "Listening on :5432", "app"),
    ]
    for delta, level, msg, kind in startup:
        ts = oom_time + delta
        if kind == "kubelet":
            docs.append(_k8s_kubelet_log(ts, "cart-db", level, msg))
        else:
            docs.append(_k8s_app_log(ts, "cart-db", level, msg))

    # Cart / shop cascade (after recovery)
    cart_msgs = [
        "GET /internal/cart-db/items failed: upstream cart-db returned 503 Service Unavailable",
        "connection refused cart-db.checkout.svc.cluster.local:5432",
        "POST /internal/cart-db/persist failed: dependency cart-db unavailable",
        "Failed to reach cart-db: HTTP 503 Service Unavailable",
    ]
    for i in range(12):
        docs.append(
            _k8s_app_log(
                cascade_start + timedelta(minutes=i * 2),
                "cart",
                "error",
                cart_msgs[i % len(cart_msgs)],
                status=503,
                trace_id=f"trace-b-{i // 2}",
            )
        )

    shop_msgs = [
        "POST /api/shop/checkout failed: cart service returned error",
        "shop checkout error: dependency cart unavailable",
        "GET /api/shop/cart failed: upstream cart returned 502 Bad Gateway",
    ]
    for i in range(7):
        docs.append(
            _k8s_app_log(
                cascade_start + timedelta(minutes=3 + i * 3),
                "shop",
                "error",
                shop_msgs[i % len(shop_msgs)],
                status=502 if i % 2 == 0 else 504,
                trace_id=f"trace-b-{i // 2}",
            )
        )

    return docs


GENERATORS["b"] = generate_case_b


def _stub_generator(_spec: dict[str, Any], _now: datetime) -> list[dict[str, Any]]:
    return []


def register_stub_generators(case_ids: list[str]) -> None:
    """Ensure load_benchmark_cases can iterate every spec without KeyError (no docs until implemented)."""
    for case_id in case_ids:
        if case_id not in GENERATORS:
            GENERATORS[case_id] = _stub_generator
