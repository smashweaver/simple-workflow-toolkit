---
name: opencode-status
description: Check OpenCode service health and provider API-key status — configured vs actually valid — including OpenRouter key limits, budgets, free-model quota and UTC reset times, and MCP server auth. Use when asked "is OpenCode up", "is my API key working / limited", "how much free quota is left", "when does it reset", or "why does MCP show connected but calls fail". Never prints secrets.
user-invocable: true
allowed-tools:
  - Bash
  - Read
  - WebFetch
---

# opencode-status — Is it up, is the key real, what is left?

Three different questions get confused as one "status". Answer them separately,
and never report a configured credential as a proven-working one:

1. **Service** — is the local OpenCode background service alive?
2. **Key** — is a provider credential merely configured, or proven valid with quota left?
3. **MCP** — does a listed/“connected” MCP server actually authenticate on a real call?

Model *discovery and pricing* is a sibling skill (`opencode-model-catalog`);
this skill is about health, credentials, and limits. Never include credential
values in any output — see Safety.

## Safety (non-negotiable)

- Never run `opencode auth export` to "check" a key — it prints full secrets as JSON.
- Never put a literal API key in a shell command, chat message, or file. Expand it
  from the environment: `-H "Authorization: Bearer $OPENROUTER_API_KEY"`.
- The `label` field (`sk-or-v1-3a1...92b`) is masked and safe to share. Account/workspace
  IDs in key responses are not needed to answer status questions — omit them.
- Before sharing logs or responses, redact keys, auth headers, and account IDs.

## Step 1 — Service health (no key needed)

The CLI discovers and authenticates to the shared background service itself:

```bash
opencode service status        # prints the service URL
opencode api get /api/info     # version, pid, hostname, urls, paths
opencode --version
```

Verify: `/api/info` returns JSON with `version` and `pid`. If the shared
service fails, isolate with `opencode --standalone` (private server) before
restarting anything. Logs: `~/.local/share/opencode/log/opencode.log`
(`role=cli` startup, `role=server` sessions/providers/plugins). Restart only
if stuck/unhealthy — config changes reload live, no restart needed for those.

## Step 2 — Which credentials are configured?

```bash
opencode auth list
```

Read it as **configured ≠ valid**. Entries name the source (`environment` vs
`stored`); the same provider can appear twice (e.g. OpenRouter stored *and*
`OPENROUTER_API_KEY` from the environment) — that is two credential sources,
not proof either works. No secret values are shown here; keep it that way.

## Step 3 — Is the provider key valid, capped, and how much is left?

Prove it against the provider, cheapest call first (GET, no inference cost).

**OpenRouter — documented key-info endpoint** (verify against current docs
at `https://openrouter.ai/docs/api_reference/limits` before relying on fields):

```bash
curl -s https://openrouter.ai/api/v1/key -H "Authorization: Bearer $OPENROUTER_API_KEY"
```

Interpret the response:

| Field | Meaning |
|---|---|
| `label` | Masked key suffix — safe to quote |
| `is_management_key` / `is_provisioning_key` | `false` = inference-only key; it cannot manage keys/settings |
| `limit`, `limit_remaining` | Per-key spend cap for the current window. **`null` = no per-key cap** (unlimited by this key; the account wallet still applies) |
| `limit_reset` | Window for that cap (`daily`/`weekly`/`monthly`); windows are UTC |
| `budgets[]`, `effective_budget` | Enforced caps (guardrail/workspace/key). The first spent budget blocks; `effective_budget` is the one that bites first. `resets_at` is the exact UTC rollover instant |
| `usage`, `usage_daily/weekly/monthly` | Key spend: all-time, current UTC day, current UTC week (from Monday), current UTC month |
| `free_model_daily_requests` | `:free` models only: `used`/`limit`/`remaining` **for the current UTC day** |
| `is_free_tier` | Whether the account has bought credits before (informational) |

Rules that surprise people:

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

**Free-quota reset:** the daily counter is the **current UTC day** — it resets
at **00:00 UTC**, not local midnight and not a rolling 24 h window. Always
present reset times in **Davao City time (Asia/Manila, UTC+8)** for Jason,
with the UTC instant alongside:

```bash
date -u "+UTC %Y-%m-%d %H:%M:%S"
TZ=Asia/Manila date "+Davao %Y-%m-%d %H:%M:%S %Z"
TZ=Asia/Manila date -d "<reset instant UTC>" "+%Y-%m-%d %H:%M %Z"
```

Example: next reset `2026-12-17 00:00 UTC` = **2026-12-17 08:00 Davao City time**.

**Other providers:** use that provider's own documented key-info or models GET
endpoint with the Bearer header expanded from the environment. Do not invent
endpoint URLs — check the provider's docs first. OpenCode-side proof that a
key works end-to-end: `opencode models` (lists what the provider returns),
or a tiny `opencode run "Reply with OK"` (costs one real request — warn first).

## Step 4 — MCP servers: listed ≠ authenticated

`opencode mcp list` is lazy: `pending`/`connected` can appear before any
credential is validated, and remote calls can still fail `Unauthorized` on
the first real RPC. This is the KB-PR-0007 trap (hypergo-lab knowledge base).

```bash
opencode mcp list
test -n "$STITCH_API_KEY" && echo SET || echo UNSET   # example variable
```

- The background service captures the environment of the process that started
  it — a key exported in `~/.bashrc` may be present interactively yet absent
  to the service. If SET in your shell but calls fail, restart the service
  from a shell that exports the key: `opencode service restart`.
- **Prove auth with one real read-only tool call** in a session. Until a call
  succeeds, report MCP status as “listed, auth unproven”, never “working”.
- Header-based MCP auth should reference `{env:VAR}` in config, never an
  inline secret. OAuth servers: sign in via `/mcps` in the TUI.

## Step 5 — Report

State the three verdicts separately, with evidence:

Format every reset/rollover instant first in **Davao City time
(Asia/Manila, UTC+8)**, with the UTC instant in parentheses — never leave a
cap refresh as bare UTC. State explicitly when no cap exists (nothing to
refresh) instead of inventing a reset for an unlimited key.

```markdown
As of **<YYYY-MM-DD HH:MM> Davao** (`<YYYY-MM-DD HH:MM> UTC`):

### OpenCode Health & Credentials

| Layer | Status | Proven By | Details |
| :--- | :--- | :--- | :--- |
| **Service** | **Up / Reachable / Down** (`v<version>`) | `GET /api/info` | `http://127.0.0.1:<port>` (`pid <pid>`) |
| **Key** | **Valid** (`<masked label>`) / **Invalid** / **Unproven** | `GET /api/v1/key` | Scope: `<Model calls only / Admin>`<br>Source: `<OpenCode store / shell env / OpenCode store + shell env>`<br>Cap: **None** (wallet separate) / `$X of $Y (<window>)`, resets **<YYYY-MM-DD HH:MM> Davao** |

### MCP Servers

| Server | Status | Auth |
| :--- | :--- | :--- |
| `<server>` | **Connected / Pending / Disconnected** | `<Local (no key) / Proven (read-only call) / Unproven (mcp list only)>` |

### <Provider> Spend

| Window | Spend | Scope |
| :--- | :--- | :--- |
| **Today** | $<daily> | Current UTC day |
| **This week** | $<weekly> | Current UTC week (Mon–Sun) |
| **This month** | $<monthly> | Current UTC month |
| **All-time** | $<all_time> | Cumulative on this key |

### <Provider> Free-Model Daily Quota

- **Remaining:** **<remaining_pct>%** (`<used>/<limit>` used)
- **Resets:** **<YYYY-MM-DD HH:MM> Davao** (~<time left>)
```

Distinguish “configured”, “endpoint-validated”, and “call-proven” every time.
If a number would change the advice (remaining budget, hours to reset),
compute it from the response and current UTC time — do not estimate from memory.
