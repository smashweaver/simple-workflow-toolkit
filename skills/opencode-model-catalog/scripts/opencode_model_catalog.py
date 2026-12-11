#!/usr/bin/env python3
"""Write an OpenCode model-catalog snapshot (distinct, paid and free models) from
complete structured model-discovery pages or live OpenCode CLI discovery.

The export envelope is the pagination result from ``tools.opencode.models`` for
each provider, saved as JSON:

```json
{
  "checked_at": "2026-11-07T05:13:05+08:00",
  "queries": [
    {"provider": "openai", "pages": [{"offset": 0, "providers": [...], "total": 18, "next": null}]},
    {"provider": "openrouter", "pages": [...]}
  ]
}
```

The snapshot lists each active model with the reasoning levels exposed for its
exact route. Paid entries require explicit nonzero pricing in at least one tier;
free entries require explicitly zero pricing in every tier. The CTO-capable
view comes first: distinct winners that can be set to `high` or higher, minus
direct NVIDIA routes and scorecard-disqualified models, pinned to their highest
exposed variant. The distinct-models view follows it: one row per underlying
model, grouped by winning provider, where a route that can be set to `high`
takes precedence, then provider precedence openrouter > opencode > nvidia.
Paid models follow, then the raw free routes.

Optionally pass ``--check-config <path/to/hypergo.jsonc>`` (and
``--strict-config``) to validate configured OpenCode worker/reviewer routes and
variants against the live discovered catalog.
"""

import argparse
import datetime as dt
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

# Free-section provider order, which is also the winner precedence for the
# distinct-models view (after the can-set-to-`high` rule).
PROVIDERS = ("openrouter", "opencode", "nvidia")
DISTINCT_PROVIDER_PRECEDENCE = PROVIDERS
NONFREE_PROVIDERS = ("openai", "openrouter")
ALL_PROVIDERS = PROVIDERS + NONFREE_PROVIDERS
CLI_PROVIDERS = ("opencode", "nvidia", "openrouter", "openai")


def zero(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value == 0


def free(model):
    """True when every reported tier charges zero for input/output/cache."""
    costs = model.get("cost")
    if not isinstance(costs, list) or not costs:
        return False
    for tier in costs:
        if not isinstance(tier, dict) or not zero(tier.get("input")) or not zero(tier.get("output")):
            return False
        cache = tier.get("cache")
        if not isinstance(cache, dict) or not zero(cache.get("read")) or not zero(cache.get("write")):
            return False
    return True


def nonzero(model):
    """True when at least one reported tier has explicit nonzero input/output pricing."""
    costs = model.get("cost")
    if not isinstance(costs, list) or not costs:
        return False
    for tier in costs:
        if not isinstance(tier, dict):
            continue
        for key in ("input", "output"):
            value = tier.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0:
                return True
    return False


def is_alias(model_id):
    parts = model_id.split("/")
    return len(parts) > 1 and parts[1].startswith("~")


def levels(model):
    variants = model.get("variants")
    if variants is None or variants == []:
        return "none exposed"
    if not isinstance(variants, list):
        raise ValueError("variants must be a list")

    identifiers = []
    for variant in variants:
        identifier = (
            variant
            if isinstance(variant, str)
            else variant.get("id")
            if isinstance(variant, dict)
            else None
        )
        if (
            not isinstance(identifier, str)
            or not identifier.strip()
            or identifier != identifier.strip()
        ):
            raise ValueError("each variant must be a string or an object with a nonempty id")
        identifiers.append(identifier)
    return ", ".join(identifiers)


def parse_iso_timestamp_with_tz(value, field_name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} with timezone is required")
    try:
        parsed = dt.datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{field_name} must be an ISO timestamp with timezone") from exc
    if parsed.utcoffset() is None:
        raise ValueError(f"{field_name} must include a timezone")
    return value


def strip_jsonc_comments(text):
    """Strip // line comments and /* ... */ block comments outside JSON strings."""
    out = []
    i = 0
    n = len(text)
    in_string = False
    escape = False
    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            i += 1
        elif ch == '"':
            in_string = True
            out.append(ch)
            i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] not in "\r\n":
                i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            if i + 1 >= n:
                raise ValueError("unterminated block comment in JSONC config")
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def load_opencode_config_routes(path):
    """Load (role_label, model, variant) tuples from hypergo.jsonc's opencode section."""
    if not path.exists():
        raise ValueError(f"hypergo config file not found: {path}")
    try:
        document = json.loads(strip_jsonc_comments(path.read_text(encoding="utf-8")))
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid hypergo config JSONC: {exc}") from exc
    if not isinstance(document, dict):
        raise ValueError("hypergo config must be a JSON object")

    version = document.get("version", 1)
    if not isinstance(version, int) or isinstance(version, bool) or version not in (1, 2):
        raise ValueError(f"unsupported hypergo config version: {version!r}")

    allowed_top = {"version", "opencode"} if version == 1 else {"version", "opencode", "antigravity"}
    unknown_top = set(document) - allowed_top
    if unknown_top:
        raise ValueError(f"unknown top-level hypergo config key(s): {', '.join(sorted(unknown_top))}")

    opencode = document.get("opencode")
    if opencode is None:
        return []
    if not isinstance(opencode, dict):
        raise ValueError("hypergo config 'opencode' must be an object")

    allowed_roles = {"worker", "reviewer", "narrow_worker"} if version == 1 else {"worker", "researcher", "reviewer"}
    unknown_roles = set(opencode) - allowed_roles
    if unknown_roles:
        raise ValueError(f"unknown hypergo config opencode key(s): {', '.join(sorted(unknown_roles))}")

    routes = []

    def _extract(role_label, entry, *, allow_default=False):
        if not isinstance(entry, dict):
            raise ValueError(f"hypergo config opencode.{role_label} must be an object")
        allowed_entry_keys = {"model", "variant", "default"} if allow_default else {"model", "variant"}
        unknown_entry_keys = set(entry) - allowed_entry_keys
        if unknown_entry_keys:
            raise ValueError(
                f"unknown key(s) in hypergo config opencode.{role_label}: {', '.join(sorted(unknown_entry_keys))}"
            )
        if allow_default and "default" in entry and not isinstance(entry["default"], bool):
            raise ValueError(f"hypergo config opencode.{role_label}.default must be a boolean")
        model_id = entry.get("model")
        if model_id is not None:
            if not isinstance(model_id, str) or not model_id.strip() or "#" in model_id:
                raise ValueError(f"hypergo config opencode.{role_label}.model must be a nonempty provider/model without #variant")
        variant = entry.get("variant")
        if variant is not None:
            if not isinstance(variant, str) or not variant.strip():
                raise ValueError(f"hypergo config opencode.{role_label}.variant must be a nonempty string")
        if model_id is not None:
            routes.append((role_label, model_id, variant))

    def _extract_pool(role_name):
        value = opencode.get(role_name)
        if isinstance(value, list):
            if not value:
                raise ValueError(f"hypergo config opencode.{role_name} array must not be empty")
            for idx, item in enumerate(value):
                _extract(f"{role_name}[{idx}]", item, allow_default=True)
            defaults = sum(1 for item in value if item.get("default") is True)
            if defaults > 1:
                raise ValueError(f"hypergo config opencode.{role_name} may set at most one default: true")
        elif value is not None:
            _extract(role_name, value)

    _extract_pool("worker")
    _extract_pool("researcher")
    _extract_pool("reviewer")

    narrow_worker = opencode.get("narrow_worker")
    if narrow_worker is not None:
        _extract("narrow_worker", narrow_worker)

    return routes


def validate_config_against_catalog(config_routes, active_models):
    """Return warning strings for configured OpenCode routes missing or using unexposed variants."""
    warnings = []
    for role_label, model_id, variant in config_routes:
        if model_id not in active_models:
            warnings.append(f"opencode.{role_label} model '{model_id}' is not in the active catalog")
            continue
        if variant is not None:
            available = active_models[model_id]
            if variant not in available:
                avail_str = ", ".join(sorted(available)) if available else "none exposed"
                warnings.append(
                    f"opencode.{role_label} variant '{variant}' is not exposed for '{model_id}' (available: {avail_str})"
                )
    return warnings


def collect(document):
    if not isinstance(document, dict) or not isinstance(document.get("queries"), list):
        raise ValueError("expected an object with a queries list")
    checked_at = parse_iso_timestamp_with_tz(document.get("checked_at"), "checked_at")
    queries = document["queries"]
    names = [q.get("provider") for q in queries if isinstance(q, dict)]
    if len(names) != len(queries) or len(names) != len(set(names)):
        raise ValueError("each query needs a unique provider")
    unknown = [n for n in names if n not in ALL_PROVIDERS]
    if unknown:
        raise ValueError(f"unknown provider(s): {', '.join(unknown)}")

    free_results = {p: [] for p in PROVIDERS}
    nonfree_results = {p: [] for p in NONFREE_PROVIDERS}

    for query in queries:
        provider = query["provider"]
        pages = query.get("pages")
        if not isinstance(pages, list) or not pages:
            raise ValueError(f"{provider}: pages missing")
        expected_offset, expected_total, models = 0, None, []
        for index, page in enumerate(pages):
            if not isinstance(page, dict) or page.get("offset") != expected_offset or "next" not in page:
                raise ValueError(f"{provider}: missing or out-of-order page")
            total = page.get("total")
            if not isinstance(total, int) or isinstance(total, bool) or total < 0:
                raise ValueError(f"{provider}: invalid total")
            if expected_total is None:
                expected_total = total
            if total != expected_total:
                raise ValueError(f"{provider}: total changed during pagination")
            groups = page.get("providers")
            if not isinstance(groups, list) or any(not isinstance(g, dict) or g.get("id") != provider or not isinstance(g.get("models"), list) for g in groups):
                raise ValueError(f"{provider}: invalid provider data")
            page_models = [m for g in groups for m in g["models"]]
            models.extend(page_models)
            next_offset = page.get("next")
            if next_offset is None:
                if index != len(pages) - 1:
                    raise ValueError(f"{provider}: pages follow final page")
            elif not isinstance(next_offset, int) or isinstance(next_offset, bool) or next_offset <= expected_offset or next_offset != expected_offset + len(page_models) or index == len(pages) - 1:
                raise ValueError(f"{provider}: incomplete or invalid pagination")
            else:
                expected_offset = next_offset
        if len(models) != expected_total:
            raise ValueError(f"{provider}: incomplete model count")
        ids = set()
        for model in models:
            if (not isinstance(model, dict) or not isinstance(model.get("id"), str)
                    or not model["id"].startswith(provider + "/")
                    or not re.fullmatch(r"[A-Za-z0-9._:~/-]+", model["id"])):
                raise ValueError(f"{provider}: invalid model ID")
            if model["id"] in ids:
                raise ValueError(f"{provider}: duplicate model ID")
            ids.add(model["id"])
            if model.get("status") != "active":
                continue
            entry = (model["id"], levels(model))
            if provider in PROVIDERS and free(model) and (provider != "openrouter" or model["id"].endswith(":free")):
                free_results[provider].append(entry)
            elif provider == "openai":
                nonfree_results["openai"].append(entry)
            elif provider == "openrouter" and nonzero(model) and not model["id"].endswith(":free") and not is_alias(model["id"]):
                nonfree_results["openrouter"].append(entry)

    for provider in PROVIDERS:
        free_results[provider] = sorted(free_results[provider], key=lambda entry: entry[0])
    for provider in NONFREE_PROVIDERS:
        nonfree_results[provider] = sorted(nonfree_results[provider], key=lambda entry: entry[0])

    return free_results, nonfree_results, checked_at


def distinct_model_key(model_id):
    """Canonical underlying-model name for grouping the same model across providers.

    Drops the provider prefix, one vendor segment, a trailing ``:free`` or
    ``-free``, and provider-specific Nemotron size annotations
    (``-120b-a12b`` / ``-30b-a3b``) that only some providers carry.
    Size distinctions that are part of both routes (e.g. ``-550b-a55b``,
    ``-26b-a4b-it`` vs ``-31b-it``) are kept.
    """
    _, _, rest = model_id.partition("/")
    key = rest.rsplit("/", 1)[-1]
    key = re.sub(r":free$", "", key)
    key = re.sub(r"-free$", "", key)
    key = re.sub(r"-(?:120b-a12b|30b-a3b)$", "", key)
    return key


def _can_set_high(level):
    return "high" in {part.strip() for part in level.split(",")}


def distinct_free_models(free_results):
    """Group free routes by underlying model and pick one winning route per model.

    Winner precedence: a route that can be set to ``high`` first, then provider
    precedence openrouter > opencode > nvidia. Returns a dict keyed by winning
    provider (in precedence order); each value is a list of
    ``(key, winner_id, winner_levels, also_routes)`` sorted by key, where
    ``also_routes`` are the losing ``(model_id, levels)`` entries in rank order.
    """
    groups = {}
    for entries in free_results.values():
        for model_id, level in entries:
            groups.setdefault(distinct_model_key(model_id), []).append((model_id, level))

    def rank(entry):
        model_id, level = entry
        provider = model_id.split("/", 1)[0]
        precedence = (
            DISTINCT_PROVIDER_PRECEDENCE.index(provider)
            if provider in DISTINCT_PROVIDER_PRECEDENCE
            else len(DISTINCT_PROVIDER_PRECEDENCE)
        )
        return (0 if _can_set_high(level) else 1, precedence, model_id)

    result = {provider: [] for provider in DISTINCT_PROVIDER_PRECEDENCE}
    for key in sorted(groups):
        ordered = sorted(groups[key], key=rank)
        winner_id, winner_levels = ordered[0]
        winner_provider = winner_id.split("/", 1)[0]
        result[winner_provider].append((key, winner_id, winner_levels, ordered[1:]))
    return result


# Distinct keys kept out of the CTO-capable view on scorecard evidence:
# hy4-flash (owner rule: mundane tasks only), tidepool-alpha (researcher
# timeout), nemotron-3.5-super-vl (visual specialist; failed researcher trial).
CTO_EXCLUDED_KEYS = frozenset({"hy4-flash", "tidepool-alpha", "nemotron-3.5-super-vl"})
# Highest-first variant preference for pinning CTO-capable routes.
CTO_VARIANT_PREFERENCE = ("max", "xhigh", "high")


def cto_capable_free_models(distinct_results):
    """Filter the distinct free models list down to CTO candidates.

    Input is the output of ``distinct_free_models`` — the CTO list is a subset
    of those winning rows, never a separate selection from the raw routes.
    Eligible means the winning route can be set to `high` or higher, the winning
    provider is not direct `nvidia` (owner orchestrator exclusion), and the
    distinct key is not scorecard-disqualified. Returns a flat list of
    ``(key, winner_id, pinned_variant, winner_levels)`` in distinct-view order
    (provider precedence, then key), each pinned to its highest exposed variant.
    """
    result = []
    for provider, entries in distinct_results.items():
        if provider == "nvidia":
            continue
        for key, winner_id, winner_levels, _also in entries:
            if key in CTO_EXCLUDED_KEYS:
                continue
            exposed = {part.strip() for part in winner_levels.split(",")}
            pinned = next((v for v in CTO_VARIANT_PREFERENCE if v in exposed), None)
            if pinned is None:
                continue
            result.append((key, winner_id, pinned, winner_levels))
    return result


def collect_active_models(document):
    """Return {model_id: set_of_variant_ids} for all active models in a validated export."""
    active = {}
    for query in document.get("queries", []):
        for page in query.get("pages", []):
            for group in page.get("providers", []):
                for model in group.get("models", []):
                    if model.get("status") != "active":
                        continue
                    level = levels(model)
                    variants = (
                        set()
                        if level == "none exposed"
                        else {v.strip() for v in level.split(",") if v.strip()}
                    )
                    active[model["id"]] = variants
    return active


def fetch_opencode_cli_envelope(runner=None, now=None):
    """Fetch /api/model and cross-check against `opencode models`."""
    run = runner or subprocess.run
    try:
        api_proc = run(["opencode", "api", "get", "/api/model"], capture_output=True, text=True)
        cli_proc = run(["opencode", "models"], capture_output=True, text=True)
    except OSError as exc:
        raise ValueError(f"failed to run opencode CLI: {exc}") from exc

    if api_proc.returncode != 0:
        err = (api_proc.stderr or "").strip()
        raise ValueError(f"opencode api get /api/model failed (exit {api_proc.returncode}): {err}")
    if cli_proc.returncode != 0:
        err = (cli_proc.stderr or "").strip()
        raise ValueError(f"opencode models failed (exit {cli_proc.returncode}): {err}")

    try:
        api_doc = json.loads(api_proc.stdout)
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid /api/model JSON (possible truncation): {exc}") from exc
    if not isinstance(api_doc, dict) or not isinstance(api_doc.get("data"), list):
        raise ValueError("/api/model JSON must be an object with a data list")

    raw_cli_lines = [line.strip() for line in (cli_proc.stdout or "").splitlines() if line.strip()]
    cli_ids = set()
    for line in raw_cli_lines:
        if line in cli_ids:
            raise ValueError(f"duplicate model in opencode models output: {line}")
        cli_ids.add(line)

    api_data = api_doc["data"]
    api_ids = set()
    by_provider = {p: [] for p in CLI_PROVIDERS}
    extra_providers = set()
    for index, item in enumerate(api_data, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"/api/model entry {index} must be an object")
        prov = item.get("providerID")
        mid = item.get("id")
        if not isinstance(prov, str) or not prov.strip() or not isinstance(mid, str) or not mid.strip():
            raise ValueError(f"/api/model entry {index} missing providerID or id")
        full_id = f"{prov}/{mid}"
        if full_id in api_ids:
            raise ValueError(f"duplicate model in /api/model output: {full_id}")
        api_ids.add(full_id)
        if prov in by_provider:
            entry = dict(item)
            entry["id"] = full_id
            by_provider[prov].append(entry)
        else:
            extra_providers.add(prov)

    if len(api_data) != len(cli_ids) or api_ids != cli_ids:
        only_api = sorted(api_ids - cli_ids)[:5]
        only_cli = sorted(cli_ids - api_ids)[:5]
        raise ValueError(
            f"/api/model ({len(api_data)}) does not match opencode models ({len(cli_ids)}); "
            f"only_api={only_api}, only_cli={only_cli}"
        )

    if extra_providers:
        print(
            f"model catalog: skipping unsupported provider(s) from CLI discovery: {', '.join(sorted(extra_providers))}",
            file=sys.stderr,
        )

    checked_at = (now or dt.datetime.now().astimezone()).isoformat()
    queries = [
        {
            "provider": prov,
            "pages": [
                {
                    "offset": 0,
                    "providers": [{"id": prov, "models": models}],
                    "total": len(models),
                    "next": None,
                }
            ],
        }
        for prov, models in by_provider.items()
    ]
    return {"checked_at": checked_at, "queries": queries}


def write_catalog_output(target, content, *, update=False, now=None):
    """Write catalog exclusively, or D-60 backup and atomically replace when update=True."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if not update or not target.exists():
        with target.open("x", encoding="utf-8") as output:
            output.write(content)
        return None, None

    stamp = (now or dt.datetime.now().astimezone()).strftime("%Y%m%d%H%M%S")
    backup_path = target.with_name(f"{target.stem}.{stamp}.bak{target.suffix}")
    if backup_path.exists():
        raise ValueError(f"backup already exists: {backup_path}")

    orig_bytes = target.read_bytes()
    orig_hash = hashlib.sha256(orig_bytes).hexdigest()
    with backup_path.open("xb") as backup_file:
        backup_file.write(orig_bytes)
    shutil.copystat(target, backup_path)
    if hashlib.sha256(backup_path.read_bytes()).hexdigest() != orig_hash:
        raise ValueError(f"backup verification failed for {backup_path}")

    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            tmp_file.write(content)
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink()
        raise

    return backup_path, orig_hash


def render(free_results, nonfree_results, checked_at):
    lines = [
        "# Model roster",
        "",
        f"Checked: {checked_at}",
        "",
        "Historical catalog snapshot from a live OpenCode model-discovery export, not a live list. The CTO-capable, distinct, paid and free sections record what the export reported at check time.",
        "",
    ]

    distinct = distinct_free_models(free_results)
    cto_entries = cto_capable_free_models(distinct)
    if cto_entries:
        lines += [
            "## CTO-capable free models",
            "",
            "Distinct winners that can be set to `high` or higher, excluding direct NVIDIA routes (owner orchestrator exclusion) and scorecard-disqualified models (HY4 = mundane-only, Tidepool = researcher timeout, Super VL = visual specialist). Each route is pinned to its highest exposed variant. Listing here is a candidate filter, not verification; trial evidence is kept in MODEL_SCORECARD.md.",
            "",
        ]
        for key, winner_id, pinned_variant, winner_levels in cto_entries:
            lines.append(f"- `{key}` — `{winner_id}#{pinned_variant}` [{winner_levels}]")
        lines.append("")

    lines += [
        "## Distinct free models",
        "",
        "One row per underlying model, derived from the free routes below by canonical name (provider and vendor segment, `:free`/`-free` suffix, and provider-specific Nemotron size annotations `-120b-a12b`/`-30b-a3b` removed). Grouped by winning provider. Winner per model: a route that can be set to `high` first, then provider precedence openrouter, opencode, nvidia. Losing providers are named as `also`. Distinct does not establish suitability; keep trial evidence separately.",
        "",
    ]
    for provider in DISTINCT_PROVIDER_PRECEDENCE:
        entries = distinct[provider]
        if not entries:
            continue
        lines.append(f"### {provider} ({len(entries)})")
        lines.append("")
        for key, winner_id, winner_levels, also_routes in entries:
            line = f"- `{key}` — `{winner_id}` [{winner_levels}]"
            if also_routes:
                present = {model_id.split("/", 1)[0] for model_id, _level in also_routes}
                also_providers = [p for p in DISTINCT_PROVIDER_PRECEDENCE if p in present]
                also_providers += sorted(present - set(also_providers))
                line += f" | also: {'; '.join(also_providers)}"
            lines.append(line)
        lines.append("")

    lines += [
        "## Paid models",
        "",
        f"Checked: {checked_at}",
        "",
        "Historical catalog snapshot, not a live list. Only active chat entries with explicit nonzero input/output pricing in at least one reported tier are listed here. OpenRouter entries ending in `:free` and alias/router entries (the `~` prefix) are excluded. Prices are per-million tokens as reported by the catalog. A listed price does not establish account access, usage limits, actual billing, provider identity, privacy, tool capability or task suitability. Verify before an approved call.",
        "",
        "OpenAI entries are listed with reasoning levels only because the OpenAI discovery export reports no explicit per-token pricing; no price is asserted for them.",
        "",
        "Each entry lists the reasoning levels exposed for that exact route, from the same pull. Pin one with the variant suffix when dispatching (`providerID/modelID#variant`); `none exposed` means the catalog reports no reasoning control for that route.",
        "Provider subsections with no matching entries are omitted.",
        "",
    ]
    for provider in NONFREE_PROVIDERS:
        entries = nonfree_results[provider]
        if not entries:
            continue
        lines.append(f"### {provider} ({len(entries)})")
        lines.append("")
        lines += [f"- `{model_id}` — {level}" for model_id, level in entries]
        lines.append("")

    lines += [
        "## Free models",
        "",
        "Only active chat entries with explicitly zero input, output, cache-read and cache-write pricing in every reported tier are included.",
        "OpenRouter entries also require an explicit `:free` ID; routers and aliases are excluded.",
        "Zero catalog prices do not establish account access, usage limits, actual billing, provider identity, privacy, tool capability or task suitability. Verify before an approved call.",
        "Keep worker trial history separately; an entry here is not a successful trial.",
        "",
        "Each entry lists the reasoning levels exposed for that exact route, from the same pull. Pin one with the variant suffix when dispatching (`providerID/modelID#variant`); `none exposed` means the catalog reports no reasoning control for that route.",
        "Provider subsections with no matching entries are omitted.",
        "",
    ]
    for provider in PROVIDERS:
        entries = free_results[provider]
        if not entries:
            continue
        lines.append(f"### {provider} ({len(entries)})")
        lines.append("")
        lines += [f"- `{model_id}` — {level}" for model_id, level in entries]
        lines.append("")

    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", nargs="?", help="JSON export of complete provider pages; '-' reads standard input")
    parser.add_argument(
        "--from-opencode-cli",
        action="store_true",
        help="discover live models via `opencode api get /api/model` cross-checked against `opencode models`",
    )
    parser.add_argument("--project", type=Path, default=Path.cwd(), help="project root for the default output")
    parser.add_argument(
        "--output",
        type=Path,
        help="output file; default refuses existing files unless --update is passed",
    )
    parser.add_argument(
        "--update",
        action="store_true",
        help="when --output exists, create a D-60 timestamped backup and atomically replace it",
    )
    parser.add_argument(
        "--check-config",
        type=Path,
        help="validate opencode worker/reviewer routes and variants in hypergo.jsonc against the catalog",
    )
    parser.add_argument(
        "--strict-config",
        action="store_true",
        help="fail before writing output if --check-config finds any missing route or unexposed variant",
    )
    args = parser.parse_args()
    if args.from_opencode_cli and args.input is not None:
        parser.error("input cannot be combined with --from-opencode-cli")
    if not args.from_opencode_cli and args.input is None:
        parser.error("input or --from-opencode-cli is required")
    if args.update and args.output is None:
        parser.error("--output is required with --update")
    if args.strict_config and args.check_config is None:
        parser.error("--check-config is required with --strict-config")
    try:
        if args.from_opencode_cli:
            document = fetch_opencode_cli_envelope()
        else:
            text = sys.stdin.read() if args.input == "-" else Path(args.input).read_text(encoding="utf-8")
            document = json.loads(text)
        free_results, nonfree_results, checked_at = collect(document)
        now = dt.datetime.now().astimezone()

        if args.check_config is not None:
            config_routes = load_opencode_config_routes(args.check_config.expanduser())
            active_models = collect_active_models(document)
            warnings = validate_config_against_catalog(config_routes, active_models)
            for warning in warnings:
                print(f"model catalog warning: {warning}", file=sys.stderr)
            if args.strict_config and warnings:
                raise ValueError(f"{len(warnings)} config validation warning(s) under --strict-config")

        output_path = (
            args.output.expanduser()
            if args.output
            else args.project.expanduser() / ".hypergo" / "model-catalog" / f"{now:%Y%m%d%H%M%S}-model-catalog.md"
        )
        rendered = render(free_results, nonfree_results, checked_at)
        backup_path, orig_hash = write_catalog_output(output_path, rendered, update=args.update, now=now)
        if backup_path is not None:
            print(f"model catalog: preserved backup at {backup_path} (sha256={orig_hash})", file=sys.stderr)
        print(output_path)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"model catalog: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
