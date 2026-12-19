---
name: openrouter-status
description: Report OpenRouter API-key spend, budgets, and free-model daily quota. Proves the key against https://openrouter.ai/api/v1/key and formats reset times in Davao City time (Asia/Manila, UTC+8) with the UTC instant alongside. Never prints secrets. Delegated to by opencode-status for OpenRouter spend and quota detail.
user-invocable: true
allowed-tools:
  - Bash
  - Read
---

# openrouter-status — OpenRouter key spend, budgets, and free-model quota

This skill reports OpenRouter-specific spend and quota detail. It is delegated to by `opencode-status` for the OpenRouter portions of a status report. It can also be invoked standalone when only OpenRouter spend/quota is needed.

## Safety (non-negotiable)

- Never run `opencode auth export` to "check" a key — it prints full secrets as JSON.
- Never put a literal API key in a shell command, chat message, or file. Expand it
  from the environment: `-H "Authorization: Bearer $OPENROUTER_API_KEY"`.
- The `label` field (`sk-or-v1-3a1...92b`) is masked and safe to share. Account/workspace
  IDs in key responses are not needed to answer status questions — omit them.
- Before sharing logs or responses, redact keys, auth headers, and account IDs.

## Prove the key against OpenRouter

Use the documented key-info endpoint — the cheapest proof call (GET, no inference cost):

```bash
curl -s https://openrouter.ai/api/v1/key -H "Authorization: Bearer $OPENROUTER_API_KEY"
```

Verify against current docs at `https://openrouter.ai/docs/api_reference/limits` before relying on fields.

### Response fields

| Field | Meaning |
| :--- | :--- |
| `label` | Masked key suffix — safe to quote |
| `is_management_key` / `is_provisioning_key` | `false` = inference-only key; it cannot manage keys/settings |
| `limit`, `limit_remaining` | Per-key spend cap for the current window. **`null` = no per-key cap** (unlimited by this key; the account wallet still applies) |
| `limit_reset` | Window for that cap (`daily`/`weekly`/`monthly`); windows are UTC |
| `budgets[]`, `effective_budget` | Enforced caps (guardrail/workspace/key). The first spent budget blocks; `effective_budget` is the one that bites first. `resets_at` is the exact UTC rollover instant |
| `usage`, `usage_daily/weekly/monthly` | Key spend: all-time, current UTC day, current UTC week (from Monday), current UTC month |
| `free_model_daily_requests` | `:free` models only: `used`/`limit`/`remaining` **for the current UTC day** |
| `is_free_tier` | Whether the account has bought credits before (informational) |

### Rules that surprise people

- `limit:null` does **not** mean infinite money — it means no *key-level* cap.
  Wallet balance is separate and this endpoint does not return it.
- Account balance (`GET /api/v1/credits`) requires a **management/admin key**;
  an inference key gets `403`. For wallet balance, use the provider dashboard.
- Key spend and account spend are different numbers. A second key starts its
  own per-key budget; all-time `usage` never equals `limit` across windows.
- Errors: `401` invalid key · `402` credits/in-flight budget (check
  `error.metadata.limit_source`) · `403` budget spent (`resets_at` in metadata) ·
  `429` rate limit (free models: 20/min, and per-day 50 or 1000 depending on
  all-time credits purchased — at least $10, granted from $9).

### Free-quota reset

The daily counter is the **current UTC day** — it resets at **00:00 UTC**, not local midnight and not a rolling 24 h window. Always present reset times in **Davao City time (Asia/Manila, UTC+8)** for Jason, with the UTC instant alongside:

```bash
date -u "+UTC %Y-%m-%d %H:%M:%S"
TZ=Asia/Manila date "+Davao %Y-%m-%d %H:%M:%S %Z"
TZ=Asia/Manila date -d "<reset instant UTC>" "+%Y-%m-%d %H:%M %Z"
```

Example: next reset `2026-12-17 00:00 UTC` = **2026-12-17 08:00 Davao City time**.

## Report format

State OpenRouter spend and free-model quota separately, with evidence:

```markdown
### OpenRouter Spend

| Window | Spend | Scope |
| :--- | :--- | :--- |
| **Today** | $<daily> | Current UTC day |
| **This week** | $<weekly> | Current UTC week (Mon–Sun) |
| **This month** | $<monthly> | Current UTC month |
| **All-time** | $<all_time> | Cumulative on this key |

### OpenRouter Free-Model Daily Quota

- **Remaining:** **<remaining_pct>%** (`<used>/<limit>` used)
- **Resets:** **<YYYY-MM-DD HH:MM> Davao** (`<YYYY-MM-DD HH:MM> UTC`, ~<time left>)
```

If no per-key cap exists (`limit: null`, `budgets: []`), state **None** — nothing to refresh. Do not invent a reset for an unlimited key.

Compute spend numbers from the response and current UTC time — do not estimate from memory.