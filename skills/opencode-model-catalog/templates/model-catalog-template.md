# Model catalog template

This template defines the structure of a caller-chosen `MODELS_CATALOG.md`. Generate the discovery snapshot
from an OpenCode model-discovery export or `--from-opencode-cli` using `scripts/opencode_model_catalog.py`.

---

# Model roster

Checked: <ISO timestamp with timezone>

Historical catalog snapshot from a live OpenCode model-discovery export, not a live list.
Both the free and nonfree sections record what the export reported at check time.

## Free models

Only active chat entries with explicitly zero input, output, cache-read and cache-write
pricing in every reported tier are included. OpenRouter entries also require an explicit
`:free` ID; routers and aliases are excluded.

Zero catalog prices do not establish account access, usage limits, actual billing, provider
identity, privacy, tool capability or task suitability. Verify before an approved call.

Keep worker trial history separately; an entry here is not a successful trial.

Each entry lists the reasoning levels exposed for that exact route, from the same pull. Pin
one with the variant suffix when dispatching (`providerID/modelID#variant`); `none exposed`
means the catalog reports no reasoning control for that route.

### opencode (<count>)

- `opencode/<model>` — <reasoning levels or "none exposed">

### nvidia (<count>)

- `nvidia/<model>` — <reasoning levels or "none exposed">

### openrouter (<count>)

- `openrouter/<model>` — <reasoning levels or "none exposed">

## Distinct free models

One row per underlying model, derived from the free routes above by canonical name (provider
and vendor segment, `:free`/`-free` suffix, and provider-specific Nemotron size annotations
`-120b-a12b`/`-30b-a3b` removed). Grouped by winning provider. Winner per model: a route that
can be set to `high` first, then provider precedence openrouter, opencode, nvidia. Losing
routes are listed as `also`. Distinct does not establish suitability; keep trial evidence
separately.

### openrouter (<distinct count>)

- `<distinct-model>` — `<winning-provider/model>` [<reasoning levels or "none exposed">] | also: `<losing-provider/model>` [<levels>]; ...

### opencode (<distinct count>)

- `<distinct-model>` — `<winning-provider/model>` [<reasoning levels or "none exposed">] | also: `<losing-provider/model>` [<levels>]; ...

### nvidia (<distinct count>)

- `<distinct-model>` — `<winning-provider/model>` [<reasoning levels or "none exposed">] | also: `<losing-provider/model>` [<levels>]; ...

## Nonfree models

Checked: <ISO timestamp with timezone>

Historical catalog snapshot, not a live list. Only active chat entries with explicit nonzero
input/output pricing in at least one reported tier are listed here. OpenRouter entries ending
in `:free` and alias/router entries (the `~` prefix) are excluded. Prices are per-million
tokens as reported by the catalog. A listed price does not establish account access, usage
limits, actual billing, provider identity, privacy, tool capability or task suitability.
Verify before an approved call.

OpenAI entries are listed with reasoning levels only because the OpenAI discovery export
reports no explicit per-token pricing; no price is asserted for them.

Each entry lists the reasoning levels exposed for that exact route, from the same pull. Pin
one with the variant suffix when dispatching (`providerID/modelID#variant`); `none exposed`
means the catalog reports no reasoning control for that route.

### openai (<count>)

- `openai/<model>` — <reasoning levels or "none exposed">

### openrouter (<count>)

- `openrouter/<model>` — <reasoning levels or "none exposed">

---

**Regeneration rule:** run the catalog script against a fresh export or `--from-opencode-cli`, then confirm that every
section above is present and that the model counts match the export totals. Do not hand-edit generated sections.
