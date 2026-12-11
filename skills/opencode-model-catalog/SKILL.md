---
name: opencode-model-catalog
description: Discover and export an OpenCode model catalog from structured discovery or the OpenCode CLI, validate model configuration, and distinguish reported pricing from verified access and costs.
---

# OpenCode model catalog

Use this skill when asked to list or track available OpenCode models. Catalog listings are discovery
candidates, not proof of account entitlement, cost, tool capability, or task suitability. Never
include credentials or raw authorization material in an export.

The bundled `scripts/opencode_model_catalog.py` handles complete structured discovery pages for
`opencode`, `nvidia`, `openrouter`, and `openai`. Its free section includes only active chat models
with all reported input, output, cache-read, and cache-write price tiers explicitly zero; missing
pricing is excluded. OpenRouter free IDs must end in `:free`; routers and automatic selectors do not
count as exact free models. OpenAI is listed in the paid section without asserted per-token prices.
Metadata may be stale or inaccurate: verify terms, credits and permission before any call.

The snapshot opens with a `## CTO-capable free models` view: distinct winners that can be
set to `high` or higher, excluding direct NVIDIA routes and scorecard-disqualified models,
pinned to their highest variant. A `## Distinct free models` view follows it: one row per
underlying model (canonical name with provider, vendor segment, `:free`/`-free`, and
provider-specific Nemotron size annotations removed), grouped by winning provider. Winner
per model is a route that can be set to `high` first, then provider precedence
openrouter > opencode > nvidia; losing providers are named as `also`. The paid section
follows, then the raw free section, keeping every qualifying route per provider.

## Discover and export

When the host exposes structured model discovery, query each provider with all versions included and
paginate until `next` is null. Record the original `providers`, `total`, and `next` fields and the
requested `offset` on each page. Save the following envelope, populated with actual results and a
real timestamp including timezone, in a developer-authorized location:

```json
{
  "checked_at": "2026-10-30T05:17:00+08:00",
  "queries": [
    {"provider": "opencode", "pages": [{"offset": 0, "providers": [], "total": 0, "next": null}]},
    {"provider": "nvidia", "pages": [{"offset": 0, "providers": [], "total": 0, "next": null}]},
    {"provider": "openrouter", "pages": [{"offset": 0, "providers": [], "total": 0, "next": null}]}
  ]
}
```

These empty pages illustrate the schema; they are not a real catalog. When the exact Code Mode tool
`tools.opencode.models` is available, this discovers all pages:

```js
const result = { checked_at: new Date().toISOString(), queries: [] };
for (const provider of ["opencode", "nvidia", "openrouter"]) {
  const pages = [];
  let offset = 0;
  for (;;) {
    const page = await tools.opencode.models({ provider, all: true, limit: 100, offset });
    pages.push({ offset, providers: page.providers, total: page.total, next: page.next });
    if (page.next === null) break;
    if (!Number.isInteger(page.next) || page.next <= offset) throw new Error("invalid pagination");
    offset = page.next;
  }
  result.queries.push({ provider, pages });
}
return result;
```

Discovery is scoped to the current OpenCode location/server. Report that scope and unavailable
providers; never present old snapshots as current. Some OpenCode builds truncated CLI API output
despite exit 0. Parse JSON and cross-check `providerID/id` against `opencode models` rather than
trusting exit status. Outside Code Mode, `--from-opencode-cli` performs this live fetch and
one-to-one cross-check; it keys by `providerID/id`, never `modelID`, so `-fast` variants stay distinct.

## Write or update a snapshot

Run the standard-library helper using the project's Python setup; with `uv` from this skill's root:

```sh
uv run --no-project python scripts/opencode_model_catalog.py catalog-export.json --project /path/to/project
uv run --no-project python scripts/opencode_model_catalog.py catalog-export.json --output /path/to/selected/free-models.md
uv run --no-project python scripts/opencode_model_catalog.py --from-opencode-cli --output /path/to/selected/MODELS_CATALOG.md --update --check-config /path/to/config.jsonc --strict-config
```

The snapshot format is described in `templates/model-catalog-template.md`. Without `--output`, the
helper creates a timestamped snapshot under `<project>/.hypergo/model-catalog/`; the current directory
is the default project. The filename timestamp reflects writing time; `Checked` comes from the export.
`--output` names a file, not a directory. Parents are created if needed; files are opened exclusively
by default. With `--update` and `--output`, the helper first makes a non-clobbering timestamped backup,
verifies its SHA-256, then atomically replaces the output.

`--check-config` checks configured OpenCode worker, researcher, and reviewer models and reasoning
variants against discovered active models; `--strict-config` fails closed on unavailable routes or
variants before writing. The helper validates pagination continuity, stable totals, unique IDs,
provider queries, and JSON. These checks cannot establish upstream completeness, freshness, actual
costs, or a successful model call. Never silently choose a substitute.
