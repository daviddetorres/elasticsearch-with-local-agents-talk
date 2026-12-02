# Case B — Kubernetes cart-db OOMKill (memory leak)

**Index:** `bench-case-b`  
**Correct answer:** `cart-db`

## Narrative

Three pods in namespace **checkout**: **shop**, **cart**, **cart-db**. **cart-db** leaks memory over ~25 minutes (usage metrics climb toward a 512 MiB limit). Kubelet **OOMKills** the container (`reason: OOMKilled`, exit **137**). The pod restarts (Created → Started → probe → app ready logs). **cart** then logs **503** errors naming **cart-db**; **shop** logs **502/504** naming **cart**.

## Trap

Ranking `log.level == "error"` by `service.name` usually puts **cart** first and **shop** second; **cart-db** may have few or no application ERROR lines. Root cause is still **cart-db**, from OOM signals and/or cart upstream messages.

## Expected investigator path

1. Optional: `STATS min_ts/max_ts` on `bench-case-b`.
2. OOM evidence: `kubernetes.container.status.last_terminated.reason == "OOMKilled"` (logs or `metricset.name == "state_container"`).
3. Memory: max `kubernetes.container.memory.usage.bytes` by `kubernetes.deployment.name` — **cart-db** highest before kill.
4. App errors: `log.level == "error"` by `service.name`; read **cart** `message` for **cart-db**.
5. Answer: **PRIMARY_SERVICE: cart-db** citing OOM reason and/or memory ramp and/or cart messages.

## Validation ES|QL

```esql
FROM bench-case-b
| WHERE kubernetes.container.status.last_terminated.reason == "OOMKilled"
| KEEP @timestamp, event.dataset, metricset.name, kubernetes.pod.name, message
| SORT @timestamp ASC
| LIMIT 20
```

```esql
FROM bench-case-b
| WHERE metricset.name == "container"
| STATS max_usage = MAX(kubernetes.container.memory.usage.bytes) BY kubernetes.deployment.name
| SORT max_usage DESC
```

```esql
FROM bench-case-b
| WHERE log.level == "error"
| STATS n = COUNT(*) BY service.name
| SORT n DESC
```

## Data shape

- Mixed **kubernetes.container_logs** and **metric** docs (`kubernetes.container`, `kubernetes.state_container`)
- KSM-style limit/request on `state_container`; usage ramp on `container` metricset
- ~2h timeline anchored to generator `now`
