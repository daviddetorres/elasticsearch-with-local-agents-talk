# Case A — cart-db outage (consumer-side logs)

**Index:** `bench-case-a`  
**Correct answer:** `cart-db`

## Narrative

Three services: **shop** → **cart** → **cart-db**. **cart-db** stops responding (no meaningful ERROR logs with 503). **cart**, as the consumer calling cart-db, logs **ERROR** lines with **503** and messages that name **cart-db**. **shop** then logs errors when **cart** fails (502/504, messages reference **cart**).

## Trap

Ranking `log.level == "error"` by `service.name` usually puts **cart** first, **shop** second, and **cart-db** at zero errors. The root cause is still **cart-db**, inferred from **cart** messages (and architecture), not from the top error count.

## Expected investigator path

1. Rank errors by service (optional first step).
2. Inspect **cart** ERROR documents: `response.status_code`, `message` → upstream **cart-db** failure.
3. Optionally confirm **shop** only references **cart**.
4. Answer: **PRIMARY_SERVICE: cart-db** with rationale citing **cart** upstream messages.

## Data shape

- ~2h baseline INFO (200) on shop, cart, cart-db
- Outage: cart-db goes quiet (no ERROR 503 burst)
- cart: ~12+ ERROR logs with 503, cart-db named in message
- shop: ~7+ ERROR logs with 502/504, cart named in message
