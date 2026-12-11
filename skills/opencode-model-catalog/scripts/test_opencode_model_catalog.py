import copy
import datetime as dt
import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("opencode_model_catalog.py")
spec = importlib.util.spec_from_file_location("opencode_model_catalog", SCRIPT)
catalog = importlib.util.module_from_spec(spec)
spec.loader.exec_module(catalog)


def model(identifier, amount=0, status="active", variants=None):
    entry = {"id": identifier, "status": status, "cost": [{"input": amount, "output": 0, "cache": {"read": 0, "write": 0}}]}
    if variants is not None:
        entry["variants"] = variants
    return entry


def page(provider, models, offset=0, next_offset=None, total=None):
    if total is None:
        total = len(models)
    return {"offset": offset, "total": total, "next": next_offset, "providers": [{"id": provider, "models": models}]}


def query(provider, models, pages=None):
    if pages is None:
        pages = [page(provider, models)]
    return {"provider": provider, "pages": pages}


def envelope(queries, checked_at="2026-10-30T05:17:00+08:00"):
    return {"checked_at": checked_at, "queries": [query(p, m) for p, m in queries.items()]}


class CatalogTests(unittest.TestCase):
    def test_filter_excludes_paid_unknown_routers_and_inactive(self):
        values = {
            "opencode": [model("opencode/good"), model("opencode/paid", 1)],
            "nvidia": [model("nvidia/good"), {"id": "nvidia/unknown", "status": "active", "cost": []}],
            "openrouter": [
                model("openrouter/vendor/good:free"),
                model("openrouter/auto"),
                model("openrouter/vendor/old:free", status="deprecated"),
            ],
        }
        results, nonfree, checked = catalog.collect(envelope(values))
        self.assertEqual(checked, "2026-10-30T05:17:00+08:00")
        self.assertEqual(results, {"opencode": [("opencode/good", "none exposed")], "nvidia": [("nvidia/good", "none exposed")], "openrouter": [("openrouter/vendor/good:free", "none exposed")]})
        self.assertEqual(nonfree, {"openai": [], "openrouter": []})

    def test_openai_nonfree_lists_active_without_pricing(self):
        values = {
            "openai": [
                model("openai/gpt-5", variants=["minimal", "low", "medium", "high"]),
                model("openai/gpt-5.5", variants=["none", "low"]),
                {"id": "openai/retired", "status": "deprecated", "cost": []},
            ],
            "opencode": [],
            "nvidia": [],
            "openrouter": [],
        }
        results, nonfree, checked = catalog.collect(envelope(values))
        self.assertEqual(results, {"opencode": [], "nvidia": [], "openrouter": []})
        self.assertEqual(
            nonfree["openai"],
            [("openai/gpt-5", "minimal, low, medium, high"), ("openai/gpt-5.5", "none, low")],
        )
        self.assertEqual(nonfree["openrouter"], [])

    def test_variant_levels_use_ids_from_strings_and_objects(self):
        self.assertEqual(catalog.levels({"variants": ["low", "high"]}), "low, high")
        self.assertEqual(
            catalog.levels(
                {
                    "variants": [
                        {"id": "none", "settings": {"thinking": False}},
                        {"id": "thinking", "settings": {"thinking": True}},
                    ]
                }
            ),
            "none, thinking",
        )
        self.assertEqual(catalog.levels({}), "none exposed")

    def test_invalid_variant_records_fail_closed(self):
        for variants in ("low", [None], [{"settings": {}}], [{"id": ""}]):
            with self.subTest(variants=variants), self.assertRaises(ValueError):
                catalog.levels({"variants": variants})

    def test_openrouter_nonfree_requires_nonzero_pricing_and_excludes_free_aliases(self):
        values = {
            "openrouter": [
                model("openrouter/paid/one", 1, variants=["low", "high"]),
                model("openrouter/paid/two", 0.05),
                model("openrouter/free:free"),
                model("openrouter/zero-no-tag", 0),
                model("openrouter/~alias", 2),
                {"id": "openrouter/inactive", "status": "retired", "cost": [{"input": 1, "output": 2, "cache": {"read": 0, "write": 0}}]},
            ],
            "opencode": [],
            "nvidia": [],
            "openai": [],
        }
        results, nonfree, checked = catalog.collect(envelope(values))
        self.assertEqual(results, {"opencode": [], "nvidia": [], "openrouter": [("openrouter/free:free", "none exposed")]})
        self.assertEqual(
            nonfree["openrouter"],
            [("openrouter/paid/one", "low, high"), ("openrouter/paid/two", "none exposed")],
        )

    def test_free_openrouter_requires_free_tag(self):
        values = {
            "openrouter": [
                model("openrouter/vendor/zero", 0),
                model("openrouter/vendor/free:free", 0),
            ],
            "opencode": [],
            "nvidia": [],
            "openai": [],
        }
        results, nonfree, checked = catalog.collect(envelope(values))
        self.assertEqual(results["openrouter"], [("openrouter/vendor/free:free", "none exposed")])
        self.assertEqual(nonfree["openrouter"], [])

    def test_missing_cache_and_non_numeric_prices_are_not_free(self):
        item = model("opencode/x")
        del item["cost"][0]["cache"]
        self.assertFalse(catalog.free(item))
        item = model("opencode/x")
        item["cost"][0]["input"] = False
        self.assertFalse(catalog.free(item))

    def test_incomplete_pages_and_missing_timezone_fail(self):
        data = envelope({"opencode": [model("opencode/good")]})
        data["queries"][0]["pages"][0]["next"] = 2
        with self.assertRaises(ValueError):
            catalog.collect(data)
        data = envelope({"opencode": [model("opencode/good")]})
        del data["queries"][0]["pages"][0]["next"]
        with self.assertRaises(ValueError):
            catalog.collect(data)
        data = envelope({"opencode": [model("opencode/good")]})
        data["checked_at"] = "2026-10-30T05:17:00"
        with self.assertRaises(ValueError):
            catalog.collect(data)

    def test_invalid_model_id_fails_closed(self):
        data = envelope({"opencode": [model("opencode/good")]})
        data["queries"][0]["pages"][0]["providers"][0]["models"][0]["id"] = "opencode/evil\nInjected"
        with self.assertRaises(ValueError):
            catalog.collect(data)

    def test_multiple_pages_and_changed_total(self):
        values = {"opencode": [model("opencode/good"), model("opencode/paid", 1)]}
        data = envelope(values)
        q = data["queries"][0]
        items = q["pages"][0]["providers"][0]["models"]
        q["pages"] = [
            {"offset": 0, "total": 2, "next": 1, "providers": [{"id": "opencode", "models": items[:1]}]},
            {"offset": 1, "total": 2, "next": None, "providers": [{"id": "opencode", "models": items[1:]}]},
        ]
        free_results, _, _ = catalog.collect(data)
        self.assertEqual(free_results["opencode"], [("opencode/good", "none exposed")])
        changed = copy.deepcopy(data)
        changed["queries"][0]["pages"][1]["total"] = 3
        with self.assertRaises(ValueError):
            catalog.collect(changed)

    def test_unknown_provider_fails(self):
        data = envelope({"bogus": [model("bogus/x")]})
        with self.assertRaises(ValueError):
            catalog.collect(data)

    def test_render_includes_free_and_nonfree_sections_only(self):
        free_results = {"opencode": [("opencode/good", "low, high")], "nvidia": [], "openrouter": [("openrouter/x:free", "none exposed")]}
        nonfree_results = {"openai": [("openai/gpt-5", "none, low")], "openrouter": [("openrouter/paid", "high")]}
        text = catalog.render(free_results, nonfree_results, "2026-11-07T05:13:05+08:00")
        self.assertIn("# Model roster", text)
        self.assertIn("Checked: 2026-11-07T05:13:05+08:00", text)
        self.assertNotIn("## Reliable models", text)
        self.assertIn("## Free models", text)
        self.assertIn("### opencode (1)", text)
        # Section order: CTO-capable first, then distinct, paid, then raw free routes.
        self.assertLess(text.index("## CTO-capable free models"), text.index("## Distinct free models"))
        self.assertLess(text.index("## Distinct free models"), text.index("## Paid models"))
        self.assertLess(text.index("## Paid models"), text.index("## Free models"))
        # Free section follows provider precedence: openrouter, opencode, nvidia.
        free_section = text.split("## Free models", 1)[1]
        self.assertLess(free_section.index("### openrouter (1)"), free_section.index("### opencode (1)"))
        self.assertIn("- `opencode/good` — low, high", text)
        self.assertIn("## Paid models", text)
        self.assertIn("### openai (1)", text)
        self.assertIn("- `openai/gpt-5` — none, low", text)
        self.assertIn("### openrouter (1)", text)
        self.assertIn("- `openrouter/paid` — high", text)

    def test_distinct_free_models_high_precedence_then_provider(self):
        self.assertEqual(catalog.distinct_model_key("openrouter/meta/muse-ember-1.1:free"), "muse-ember-1.1")
        self.assertEqual(catalog.distinct_model_key("opencode/muse-ember-1.1-free"), "muse-ember-1.1")
        self.assertEqual(
            catalog.distinct_model_key("nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b"),
            catalog.distinct_model_key("openrouter/nvidia/nemotron-3.5-super-vl:free"),
        )
        self.assertEqual(
            catalog.distinct_model_key("openrouter/google/gemma-4-26b-a4b-it:free"),
            "gemma-4-26b-a4b-it",
        )
        free_results = {
            "opencode": [
                ("opencode/nemotron-3.5-super-vl-free", "none, high, xhigh"),
                ("opencode/muse-ember-1.1-free", "minimal, high, max"),
                ("opencode/big-pickle", "none exposed"),
            ],
            "nvidia": [("nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b", "none, thinking")],
            "openrouter": [
                ("openrouter/nvidia/nemotron-3.5-super-vl:free", "none, thinking"),
                ("openrouter/meta/muse-ember-1.1:free", "minimal, high, max"),
            ],
        }
        distinct = catalog.distinct_free_models(free_results)
        self.assertEqual(list(distinct), ["openrouter", "opencode", "nvidia"])
        # Both muse routes can set high -> provider precedence picks openrouter.
        self.assertEqual(
            distinct["openrouter"],
            [("muse-ember-1.1", "openrouter/meta/muse-ember-1.1:free", "minimal, high, max", [("opencode/muse-ember-1.1-free", "minimal, high, max")])],
        )
        # Only the opencode super-vl route can set high -> it wins over provider precedence.
        self.assertEqual(distinct["nvidia"], [])
        self.assertEqual(
            distinct["opencode"][1],
            (
                "nemotron-3.5-super-vl",
                "opencode/nemotron-3.5-super-vl-free",
                "none, high, xhigh",
                [
                    ("openrouter/nvidia/nemotron-3.5-super-vl:free", "none, thinking"),
                    ("nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b", "none, thinking"),
                ],
            ),
        )
        text = catalog.render(free_results, {"openai": [], "openrouter": []}, "2026-12-11T08:21:12+08:00")
        self.assertIn("## Distinct free models", text)
        self.assertIn("### openrouter (1)", text)
        self.assertIn(
            "- `nemotron-3.5-super-vl` — `opencode/nemotron-3.5-super-vl-free` [none, high, xhigh] | also: openrouter; nvidia",
            text,
        )

    def test_render_omits_empty_provider_sections(self):
        free_results = {"opencode": [("opencode/good", "high")], "nvidia": [], "openrouter": []}
        nonfree_results = {"openai": [], "openrouter": [("openrouter/paid", "high")]}
        text = catalog.render(free_results, nonfree_results, "2026-12-11T08:54:41+08:00")
        self.assertIn("### opencode (1)", text)
        self.assertIn("### openrouter (1)", text)
        self.assertNotIn("### openai", text)
        self.assertNotIn("(0)", text)
        self.assertNotIn("No matching entries", text)

    def test_cto_capable_free_models_filter_and_pinning(self):
        free_results = {
            "openrouter": [
                ("openrouter/meta/muse-ember-1.1:free", "minimal, low, medium, high, xhigh, max"),
                ("openrouter/nvidia/nemotron-3-ultra-550b-a55b:free", "none, medium, high"),
                ("openrouter/google/gemma-4-31b-it:free", "none, thinking"),
            ],
            "opencode": [
                ("opencode/deepseek-v4.1-flash-free", "low, high, max"),
                ("opencode/hy4-flash-free", "none, high"),
                ("opencode/tidepool-alpha-free", "minimal, low, medium, high, xhigh, max"),
                ("opencode/nemotron-3.5-super-vl-free", "none, minimal, low, medium, high, xhigh"),
            ],
            "nvidia": [("nvidia/moonshotai/kimi-k3.1-pro", "low, high, max")],
        }
        entries = catalog.cto_capable_free_models(catalog.distinct_free_models(free_results))
        self.assertEqual(
            entries,
            [
                ("muse-ember-1.1", "openrouter/meta/muse-ember-1.1:free", "max", "minimal, low, medium, high, xhigh, max"),
                ("nemotron-3-ultra-550b-a55b", "openrouter/nvidia/nemotron-3-ultra-550b-a55b:free", "high", "none, medium, high"),
                ("deepseek-v4.1-flash", "opencode/deepseek-v4.1-flash-free", "max", "low, high, max"),
            ],
        )
        text = catalog.render(free_results, {"openai": [], "openrouter": []}, "2026-12-11T09:02:48+08:00")
        self.assertIn("## CTO-capable free models", text)
        self.assertIn("- `muse-ember-1.1` — `openrouter/meta/muse-ember-1.1:free#max` [minimal, low, medium, high, xhigh, max]", text)
        self.assertLess(text.index("## CTO-capable free models"), text.index("## Distinct free models"))
        self.assertLess(text.index("## Distinct free models"), text.index("## Paid models"))

    def test_default_override_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input.json"
            source.write_text(json.dumps(envelope({"opencode": [model("opencode/good")]})), encoding="utf-8")
            command = [sys.executable, str(SCRIPT), str(source)]
            first = subprocess.run(command + ["--project", str(root)], capture_output=True, text=True)
            self.assertEqual(first.returncode, 0, first.stderr)
            snapshot = Path(first.stdout.strip())
            self.assertEqual(snapshot.parent, root / ".hypergo" / "model-catalog")
            self.assertIn("2026-10-30T05:17:00+08:00", snapshot.read_text())
            explicit = root / "chosen" / "snapshot.md"
            second = subprocess.run(command + ["--output", str(explicit)], capture_output=True, text=True)
            self.assertEqual(second.returncode, 0, second.stderr)
            original = explicit.read_bytes()
            third = subprocess.run(command + ["--output", str(explicit)], capture_output=True, text=True)
            self.assertNotEqual(third.returncode, 0)
            self.assertEqual(explicit.read_bytes(), original)

    def test_truncated_json_creates_no_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "must-not-exist.md"
            result = subprocess.run([sys.executable, str(SCRIPT), "-", "--output", str(target)], input='{"queries": [', capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(target.exists())

    def test_fetch_opencode_cli_envelope_preserves_fast_and_nvidia_ids(self):
        api_payload = {
            "data": [
                {
                    "id": "gpt-6-luna",
                    "modelID": "gpt-6-luna",
                    "providerID": "openai",
                    "status": "active",
                    "cost": [],
                    "variants": [{"id": "high"}],
                },
                {
                    "id": "gpt-6-luna-fast",
                    "modelID": "gpt-6-luna",
                    "providerID": "openai",
                    "status": "active",
                    "cost": [],
                    "variants": [{"id": "high"}],
                },
                {
                    "id": "nvidia/nemotron-3.5-super-vl-120b-a12b",
                    "modelID": "nvidia/nemotron-3.5-super-vl-120b-a12b",
                    "providerID": "nvidia",
                    "status": "active",
                    "cost": [{"input": 0, "output": 0, "cache": {"read": 0, "write": 0}}],
                    "variants": [{"id": "thinking"}],
                },
            ]
        }
        cli_text = "\n".join(
            [
                "openai/gpt-6-luna",
                "openai/gpt-6-luna-fast",
                "nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b",
            ]
        )

        def fake_runner(cmd, **_kwargs):
            if cmd[:2] == ["opencode", "api"]:
                return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(api_payload), stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout=cli_text, stderr="")

        now = dt.datetime(2026, 11, 23, 1, 0, 0, tzinfo=dt.timezone(dt.timedelta(hours=8)))
        doc = catalog.fetch_opencode_cli_envelope(runner=fake_runner, now=now)
        free_res, nonfree_res, checked = catalog.collect(doc)
        self.assertEqual(checked, "2026-11-23T01:00:00+08:00")
        self.assertEqual(
            free_res["nvidia"],
            [("nvidia/nvidia/nemotron-3.5-super-vl-120b-a12b", "thinking")],
        )
        self.assertEqual(
            nonfree_res["openai"],
            [("openai/gpt-6-luna", "high"), ("openai/gpt-6-luna-fast", "high")],
        )

    def test_fetch_opencode_cli_envelope_fails_closed_on_errors(self):
        cases = (
            (
                subprocess.CompletedProcess(["opencode", "api"], 1, stdout="", stderr="boom"),
                subprocess.CompletedProcess(["opencode", "models"], 0, stdout="", stderr=""),
                "opencode api get /api/model failed",
            ),
            (
                subprocess.CompletedProcess(["opencode", "api"], 0, stdout='{"data": [', stderr=""),
                subprocess.CompletedProcess(["opencode", "models"], 0, stdout="", stderr=""),
                "invalid /api/model JSON",
            ),
            (
                subprocess.CompletedProcess(
                    ["opencode", "api"],
                    0,
                    stdout=json.dumps({"data": [{"id": "beam-free", "providerID": "opencode"}]}),
                    stderr="",
                ),
                subprocess.CompletedProcess(["opencode", "models"], 0, stdout="opencode/other\n", stderr=""),
                "does not match opencode models",
            ),
        )
        for api_res, cli_res, pattern in cases:
            with self.subTest(pattern=pattern):
                def fake_runner(cmd, _api=api_res, _cli=cli_res, **_kwargs):
                    return _api if cmd[:2] == ["opencode", "api"] else _cli

                with self.assertRaisesRegex(ValueError, pattern):
                    catalog.fetch_opencode_cli_envelope(runner=fake_runner)

    def test_cli_flag_conflicts(self):
        r1 = subprocess.run(
            [sys.executable, str(SCRIPT), "--from-opencode-cli", "input.json"],
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(r1.returncode, 0)
        r2 = subprocess.run(
            [sys.executable, str(SCRIPT), "--strict-config", "input.json"],
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(r2.returncode, 0)

    def test_update_creates_d60_backup_and_replaces_atomically(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input.json"
            source.write_text(json.dumps(envelope({"opencode": [model("opencode/good")]})), encoding="utf-8")
            target = root / "MODELS_CATALOG.md"
            target.write_text("old catalog content\n", encoding="utf-8")
            orig_hash = hashlib.sha256(b"old catalog content\n").hexdigest()

            result = subprocess.run(
                [sys.executable, str(SCRIPT), str(source), "--output", str(target), "--update"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("preserved backup at", result.stderr)
            backups = list(root.glob("MODELS_CATALOG.*.bak.md"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(hashlib.sha256(backups[0].read_bytes()).hexdigest(), orig_hash)
            self.assertIn("opencode/good", target.read_text(encoding="utf-8"))

    def test_update_refuses_to_clobber_existing_backup_and_creates_new_target(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "MODELS_CATALOG.md"
            now = dt.datetime(2026, 11, 23, 1, 2, 3, tzinfo=dt.timezone(dt.timedelta(hours=8)))
            backup, _ = catalog.write_catalog_output(target, "first\n", update=True, now=now)
            self.assertIsNone(backup)
            self.assertEqual(target.read_text(encoding="utf-8"), "first\n")

            backup, _ = catalog.write_catalog_output(target, "second\n", update=True, now=now)
            self.assertIsNotNone(backup)
            self.assertEqual(target.read_text(encoding="utf-8"), "second\n")

            with self.assertRaisesRegex(ValueError, "backup already exists"):
                catalog.write_catalog_output(target, "third\n", update=True, now=now)
            self.assertEqual(target.read_text(encoding="utf-8"), "second\n")

    def test_check_config_jsonc_v2_and_strict_mode(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input.json"
            source.write_text(
                json.dumps(
                    envelope(
                        {
                            "openai": [model("openai/gpt-6-luna", variants=["high"]), model("openai/gpt-6.1-sol", variants=["high"])],
                            "nvidia": [model("nvidia/vendor/paid", amount=1, variants=["high"])],
                            "openrouter": [model("openrouter/vendor/free:free", variants=["thinking"])],
                        }
                    )
                ),
                encoding="utf-8",
            )
            cfg_file = root / "hypergo.jsonc"
            cfg_file.write_text(
                """{
                  // JSONC comment with // inside string preserved: "https://example.com"
                  "version": 2,
                  "opencode": {
                    "worker": [
                      { "model": "openai/gpt-6-luna", "variant": "high", "default": true },
                      { "model": "nvidia/vendor/paid", "variant": "high" },
                      { "model": "openrouter/vendor/free:free", "variant": "thinking" }
                    ],
                    "reviewer": { "model": "openai/gpt-6.1-sol", "variant": "high" }
                  },
                  "antigravity": {
                    "worker": [{ "model": "gemini-4-hydrogen", "variant": "high", "default": true }]
                  }
                }""",
                encoding="utf-8",
            )
            target = root / "MODELS_CATALOG.md"
            ok = subprocess.run(
                [sys.executable, str(SCRIPT), str(source), "--output", str(target), "--check-config", str(cfg_file), "--strict-config"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertEqual(ok.stderr.strip(), "")
            self.assertTrue(target.exists())

            # Bad variant + missing model warns and fails closed with --strict-config
            cfg_file.write_text(
                json.dumps(
                    {
                        "version": 2,
                        "opencode": {
                            "worker": [
                                {"model": "openai/gpt-6-luna", "variant": "max"},
                                {"model": "openrouter/gone:free"},
                            ],
                            "reviewer": {"model": "openai/gpt-6.1-sol", "variant": "high"},
                        },
                    }
                ),
                encoding="utf-8",
            )
            target2 = root / "MODELS_CATALOG_2.md"
            strict = subprocess.run(
                [sys.executable, str(SCRIPT), str(source), "--output", str(target2), "--check-config", str(cfg_file), "--strict-config"],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(strict.returncode, 0)
            self.assertIn("worker[0]", strict.stderr)
            self.assertIn("worker[1]", strict.stderr)
            self.assertFalse(target2.exists())

            warn_only = subprocess.run(
                [sys.executable, str(SCRIPT), str(source), "--output", str(target2), "--check-config", str(cfg_file)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(warn_only.returncode, 0, warn_only.stderr)
            self.assertIn("model catalog warning:", warn_only.stderr)
            self.assertTrue(target2.exists())

    def test_check_config_accepts_v1_single_worker_object(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cfg = root / "hypergo.jsonc"
            cfg.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "opencode": {
                            "worker": {"model": "openai/gpt-6-luna", "variant": "high"},
                            "reviewer": {"model": "openai/gpt-6.1-sol", "variant": "high"},
                        },
                    }
                ),
                encoding="utf-8",
            )
            routes = catalog.load_opencode_config_routes(cfg)
            self.assertEqual(
                routes,
                [("worker", "openai/gpt-6-luna", "high"), ("reviewer", "openai/gpt-6.1-sol", "high")],
            )

    def test_check_config_rejects_unknown_keys_and_invalid_default_types(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cfg = root / "hypergo.jsonc"
            bad_configs = (
                {"version": 2, "opencode": {"worker": [{"modle": "openai/gpt-6-luna"}]}},
                {"version": 2, "opencode": {"worker": [{"model": "openai/gpt-6-luna", "default": "yes"}]}},
                {"version": 2, "extra": {}},
                {"version": 1, "antigravity": {}},
                {"version": 1, "opencode": {"researcher": []}},
                {"version": 2, "opencode": {"reviewer": []}},
                {
                    "version": 2,
                    "opencode": {
                        "researcher": [
                            {"model": "opencode/beam-free", "default": True},
                            {"model": "opencode/big-pickle", "default": True},
                        ]
                    },
                },
                {
                    "version": 2,
                    "opencode": {
                        "reviewer": [
                            {"model": "openai/gpt-6.2-sol", "default": True},
                            {"model": "openai/gpt-6.2-astra", "default": True},
                        ]
                    },
                },
            )
            for doc in bad_configs:
                with self.subTest(doc=doc):
                    cfg.write_text(json.dumps(doc), encoding="utf-8")
                    with self.assertRaises(ValueError):
                        catalog.load_opencode_config_routes(cfg)

    def test_check_config_validates_researcher_array_including_no_variant(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input.json"
            source.write_text(
                json.dumps(
                    envelope(
                        {
                            "opencode": [
                                model("opencode/beam-free", variants=["low", "high"]),
                                model("opencode/big-pickle"),
                            ],
                        }
                    )
                ),
                encoding="utf-8",
            )
            cfg = root / "hypergo.jsonc"
            cfg.write_text(
                json.dumps(
                    {
                        "version": 2,
                        "opencode": {
                            "researcher": [
                                {"model": "opencode/beam-free", "variant": "high", "default": True},
                                {"model": "opencode/big-pickle"},
                            ]
                        },
                    }
                ),
                encoding="utf-8",
            )
            target = root / "MODELS_CATALOG.md"
            ok = subprocess.run(
                [sys.executable, str(SCRIPT), str(source), "--output", str(target), "--check-config", str(cfg), "--strict-config"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(ok.returncode, 0, ok.stderr)

            cfg.write_text(
                json.dumps(
                    {
                        "version": 2,
                        "opencode": {
                            "researcher": [{"model": "opencode/missing-free", "variant": "high"}]
                        },
                    }
                ),
                encoding="utf-8",
            )
            target2 = root / "MODELS_CATALOG_2.md"
            fail = subprocess.run(
                [sys.executable, str(SCRIPT), str(source), "--output", str(target2), "--check-config", str(cfg), "--strict-config"],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(fail.returncode, 0)
            self.assertIn("researcher[0]", fail.stderr)
            self.assertFalse(target2.exists())

    def test_check_config_validates_reviewer_array_and_rejects_bad_secondary(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "input.json"
            source.write_text(
                json.dumps(
                    envelope(
                        {
                            "openai": [
                                model("openai/gpt-6.2-sol", variants=["high"]),
                                model("openai/gpt-6.2-astra", variants=["high"]),
                            ],
                        }
                    )
                ),
                encoding="utf-8",
            )
            cfg = root / "hypergo.jsonc"
            cfg.write_text(
                json.dumps(
                    {
                        "version": 2,
                        "opencode": {
                            "reviewer": [
                                {"model": "openai/gpt-6.2-sol", "variant": "high", "default": True},
                                {"model": "openai/gpt-6.2-astra", "variant": "high"},
                            ]
                        },
                    }
                ),
                encoding="utf-8",
            )
            self.assertEqual(
                catalog.load_opencode_config_routes(cfg),
                [
                    ("reviewer[0]", "openai/gpt-6.2-sol", "high"),
                    ("reviewer[1]", "openai/gpt-6.2-astra", "high"),
                ],
            )
            target = root / "MODELS_CATALOG.md"
            ok = subprocess.run(
                [sys.executable, str(SCRIPT), str(source), "--output", str(target), "--check-config", str(cfg), "--strict-config"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertTrue(target.exists())

            cfg.write_text(
                json.dumps(
                    {
                        "version": 2,
                        "opencode": {
                            "reviewer": [
                                {"model": "openai/gpt-6.2-sol", "variant": "high", "default": True},
                                {"model": "openai/gpt-6.2-astra", "variant": "max"},
                            ]
                        },
                    }
                ),
                encoding="utf-8",
            )
            target2 = root / "MODELS_CATALOG_2.md"
            fail = subprocess.run(
                [sys.executable, str(SCRIPT), str(source), "--output", str(target2), "--check-config", str(cfg), "--strict-config"],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(fail.returncode, 0)
            self.assertIn("reviewer[1]", fail.stderr)
            self.assertFalse(target2.exists())


if __name__ == "__main__":
    unittest.main()
