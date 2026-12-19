---
name: opencode-status
description: Check OpenCode service health and provider API-key status — configured vs actually valid — including MCP server auth. Use when asked "is OpenCode up", "is my API key working / limited", or "why does MCP show connected but calls fail". OpenRouter spend and free-model quota detail is delegated to the sibling skill `openrouter-status`. Never prints secrets.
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

Model *discovery and pricing* is a sibling skill (`opencode-model-catalog`).
OpenRouter *spend and free-model quota* is a sibling skill (`openrouter-status`);
this skill defers to it for that detail. This skill is about health, credentials,
and MCP auth. Never include credential values in any output — see Safety.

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

Use each provider's own documented key-info or models GET endpoint with the Bearer
header expanded from the environment. Do not invent endpoint URLs — check the
provider's docs first.

**OpenRouter** — proof and spend detail are handled by the sibling skill
`openrouter-status`. Delegate to it for `GET /api/v1/key` interpretation,
spend tables, budgets, and free-model daily quota.

**Nvidia** — example proof call:

```bash
curl -s -o /tmp/opencode/nvidia_models_check.json -w "HTTP %{http_code}" \
  https://integrate.api.nvidia.com/v1/models \
  -H "Authorization: Bearer $NVIDIA_API_KEY"
```

OpenCode-side proof that a key works end-to-end: `opencode models` (lists what
the provider returns), or a tiny `opencode run "Reply with OK"` (costs one real
request — warn first).

Distinguish “configured”, “endpoint-validated”, and “call-proven” every time.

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

```markdown
As of **<YYYY-MM-DD HH:MM> Davao** (`<YYYY-MM-DD HH:MM> UTC`):

### OpenCode Health & Credentials

| Layer | Status | Proven By | Details |
| :--- | :--- | :--- | :--- |
| **Service** | **Up / Reachable / Down** (`v<version>`) | `GET /api/info` | `http://127.0.0.1:<port>` (`pid <pid>`) |
| **Key** | **Valid** (`<masked label>`) / **Invalid** / **Unproven** | Provider key-info endpoint | Scope: `<Model calls only / Admin>`<br>Source: `<OpenCode store / shell env / OpenCode store + shell env>`<br>Cap: **None** (wallet separate) / delegate to `openrouter-status` for OpenRouter cap and reset detail |

### MCP Servers

| Server | Status | Auth |
| :--- | :--- | :--- |
| `<server>` | **Connected / Pending / Disconnected** | `<Local (no key) / Proven (read-only call) / Unproven (mcp list only)>` |

### OpenRouter Spend & Free-Model Quota

Delegate to the `openrouter-status` skill for this section.
```

Compute any number that would change advice (remaining budget, hours to reset)
from the provider response and current UTC time — do not estimate from memory.