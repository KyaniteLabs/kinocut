from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
RUNNER_PATH = ROOT / "qa" / "runner.py"
CATALOG_PATH = ROOT / "qa" / "operator-paths.yaml"


def load_runner():
    spec = importlib.util.spec_from_file_location("kinocut_operator_qa_runner", RUNNER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_real_failures_and_blocked_paths_force_nonzero_and_stay_visible():
    runner = load_runner()
    results = [
        {"id": "ok", "status": "PASS", "detail": "observed"},
        {"id": "broken", "status": "FAIL", "detail": "exit 1"},
        {"id": "needs-fixture", "status": "BLOCKED", "detail": "missing fixture"},
    ]

    assert runner.exit_code(results) == 1
    rendered = "\n".join(runner.format_result(result) for result in results)
    assert "FAIL broken" in rendered
    assert "BLOCKED needs-fixture" in rendered


def test_pass_requires_every_required_path_and_success_is_zero():
    runner = load_runner()
    assert runner.exit_code([{"id": "a", "status": "PASS"}]) == 0
    assert runner.exit_code([{"id": "a", "status": "SKIP"}]) == 1


def test_catalog_command_expansion_is_argv_only_not_shell_evaluation(tmp_path):
    runner = load_runner()
    payload = "$(touch SHOULD_NOT_EXIST); *"

    expanded = runner.expand_argv(["kino", "--arg", "{{qa_work}}/input.mp4", payload], {"qa_work": tmp_path})

    assert expanded == ["kino", "--arg", f"{tmp_path}/input.mp4", payload]
    assert not (tmp_path / "SHOULD_NOT_EXIST").exists()


def test_catalog_command_executable_must_be_allowlisted():
    runner = load_runner()
    with pytest.raises(runner.CatalogError, match="not allowlisted"):
        runner.expand_argv(["/tmp/not-a-catalog-command", "--help"], {})


def test_catalog_loader_rejects_duplicate_mapping_keys(tmp_path):
    runner = load_runner()
    duplicate = tmp_path / "duplicate.yaml"
    duplicate.write_text("schema_version: 2" + chr(10) + "schema_version: 3" + chr(10), encoding="utf-8")

    with pytest.raises(runner.CatalogError, match="duplicate YAML key"):
        runner.load_catalog(duplicate)


def test_mcp_inventory_is_reported_separately_from_action_coverage():
    runner = load_runner()
    catalog = runner.load_catalog(CATALOG_PATH)
    summary = runner.coverage_counts(
        [
            {"id": "mcp-protocol", "status": "PASS"},
            {"id": "trim", "status": "PASS"},
            {"id": "workflow-render", "status": "BLOCKED"},
        ],
        catalog,
    )

    assert summary["required_path_count"] == 31
    assert summary["reported_path_count"] == 3
    assert summary["required_operator_action_path_count"] == 25
    assert summary["passed_operator_action_path_count"] == 1
    assert summary["discovery_passed_path_ids"] == ["mcp-protocol"]


def test_catalog_validation_rejects_duplicate_path_ids():
    runner = load_runner()
    catalog = runner.load_catalog(CATALOG_PATH)
    duplicate = dict(catalog["paths"][0])
    catalog["paths"].append(duplicate)

    with pytest.raises(runner.CatalogError, match="duplicate"):
        runner.validate_catalog(catalog)


def test_waveform_uses_peaks_and_rejects_silence_and_synthetic():
    runner = load_runner()
    valid = {"success": True, "synthetic": False, "peaks": [{"time": i, "level": -21.0} for i in range(8)]}
    assert runner.measured_waveform(valid)
    assert not runner.measured_waveform({**valid, "synthetic": True})
    assert not runner.measured_waveform({**valid, "peaks": [{"time": i, "level": -120} for i in range(8)]})


def test_incomplete_catalog_cannot_hide_coverage_gaps():
    runner = load_runner()
    catalog = runner.load_catalog(CATALOG_PATH)
    catalog["coverage_gaps"] = []
    with pytest.raises(runner.CatalogError, match="coverage"):
        runner.validate_catalog(catalog)


def test_empty_gap_list_requires_an_exhaustive_live_inventory_mapping():
    runner = load_runner()
    paths = [
        {"id": "trim", "category": "operator", "required": True, "argv": ["kino", "trim"]},
        {"id": "doctor", "category": "operator", "required": True, "request": {"tool": "video_doctor"}},
    ]
    catalog = {
        "setup": [],
        "paths": paths,
        "coverage_inventory": {"cli": {"trim": "trim"}, "mcp": {"video_doctor": "doctor"}},
    }
    assert runner.exhaustive_coverage(catalog, {"trim"}, {"video_doctor"})
    assert not runner.exhaustive_coverage(catalog, {"trim", "resize"}, {"video_doctor"})
    assert not runner.exhaustive_coverage(catalog, {"trim"}, {"video_doctor", "video_info"})


def test_browser_temporary_directory_is_short_owned_and_restores_environment(monkeypatch, tmp_path):
    runner = load_runner()
    monkeypatch.setenv("TMPDIR", str(tmp_path / ("long" * 40)))
    previous = runner.os.environ["TMPDIR"]
    with runner.browser_tempdir() as browser_tmp:
        assert len(browser_tmp) < 60
        assert Path(browser_tmp).is_dir()
        assert runner.os.environ["TMPDIR"] == browser_tmp
    assert runner.os.environ["TMPDIR"] == previous
    assert not Path(browser_tmp).exists()


class _FakeLocator:
    def __init__(self, page, selector):
        self.page, self.selector = page, selector

    def wait_for(self, **kwargs):
        self.page.waits.append((self.selector, kwargs))
        if self.page.error is not None:
            raise self.page.error


class _FakePage:
    def __init__(self, error=None):
        self.error, self.waits = error, []

    def locator(self, selector):
        return _FakeLocator(self, selector)


def _brand_runner(runner, tmp_path, monkeypatch, gate_root):
    product = tmp_path / "product"
    (product / "assets").mkdir(parents=True)
    (product / "assets" / "kinocut-wordmark.svg").write_text("<svg/>", encoding="utf-8")
    work = tmp_path / "work"
    (work / "artifacts").mkdir(parents=True)
    monkeypatch.setenv(runner.FLEET_ROOT_ENV, str(gate_root))
    instance = object.__new__(runner.OperatorRunner)
    instance.product_root = product
    instance.product_problem = None
    instance.product_sha = "0" * 40
    instance.work = work
    instance.venv = work / "venv"
    instance.python = instance.venv / "bin" / "python"
    instance.kino = instance.venv / "bin" / "kino"
    instance.hyperframes_executable = None
    instance.results = []
    instance.catalog = runner.load_catalog(CATALOG_PATH)
    instance.catalog_path = CATALOG_PATH
    return instance


def _write_fake_gate(gate_root, body):
    gate = gate_root / "ops" / "qa-brand-render" / "render_gate.py"
    gate.parent.mkdir(parents=True)
    gate.write_text(body, encoding="utf-8")
    return gate


_FAKE_GATE = """import json
import sys
from pathlib import Path

args = sys.argv[1:]
asset = args[0]
report = Path(args[args.index("--json") + 1])
report.parent.mkdir(parents=True, exist_ok=True)
result = {RESULT}
report.write_text(json.dumps({{"results": [result]}}), encoding="utf-8")
print(("PASS" if result["ok"] else "FAIL"), asset)
sys.exit(0 if result["ok"] else 1)
"""


def test_brand_render_drift_is_detected_when_the_entry_stops_being_required():
    runner = load_runner()
    catalog = runner.load_catalog(CATALOG_PATH)
    entry = next(path for path in catalog["paths"] if path["id"] == "brand-render")
    entry["required"] = False

    with pytest.raises(runner.CatalogError, match="required path set drift"):
        runner.validate_catalog(catalog)


def test_brand_render_handler_fails_a_blanked_asset(tmp_path, monkeypatch):
    runner = load_runner()
    instance = _brand_runner(runner, tmp_path, monkeypatch, tmp_path / "fleet")
    _write_fake_gate(
        tmp_path / "fleet",
        _FAKE_GATE.format(
            RESULT=(
                '{"path": asset, "ok": False, "ink_pixels": 0, '
                '"ink_bbox": [10.0, 60.0, 90.0, 90.0], "canvas": [0.0, 0.0, 100.0, 50.0], '
                '"outside_edges": ["bottom"], "reason": "0 ink pixels"}'
            )
        ),
    )

    instance._run_brand_render(instance._entry("brand-render"))

    assert instance.results[-1]["status"] == "FAIL"
    assert "ink_pixels=0" in instance.results[-1]["detail"]
    assert "outside_edges" in instance.results[-1]["detail"]


def test_brand_render_handler_blocks_when_the_gate_cannot_run(tmp_path, monkeypatch):
    runner = load_runner()
    instance = _brand_runner(runner, tmp_path, monkeypatch, tmp_path / "fleet")
    _write_fake_gate(tmp_path / "fleet", "import sys\nprint('ERROR no chrome', file=sys.stderr)\nsys.exit(2)\n")

    instance._run_brand_render(instance._entry("brand-render"))

    assert instance.results[-1]["status"] == "BLOCKED"
    assert "could not run" in instance.results[-1]["detail"]
