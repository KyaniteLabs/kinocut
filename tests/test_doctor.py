"""Tests for environment diagnostics."""

import json
import hashlib
import shutil
import subprocess
import sys
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.mark.parametrize(
    ("weights_valid", "runtime_available", "ready"),
    [(False, True, False), (True, False, False), (True, True, True)],
)
def test_offline_upscale_needs_verified_weights_and_superres(
    tmp_path, monkeypatch, weights_valid, runtime_available, ready
):
    from kinocut.ai_engine import upscale
    from kinocut.doctor_offline import check_offline_readiness
    from kinocut.host_probes import HostProbes

    weights = tmp_path / "cache/models/FSRCNN_x2.pb"
    weights.parent.mkdir(parents=True)
    weights.write_bytes(b"fixture weights" if weights_valid else b"invalid weights")
    monkeypatch.setitem(upscale._MODEL_HASHES, weights.name, hashlib.sha256(b"fixture weights").hexdigest())
    cv2 = SimpleNamespace()
    if runtime_available:
        cv2.dnn_superres = SimpleNamespace(DnnSuperResImpl_create=object)
    probes = HostProbes(
        environ={"KINOCUT_DATA_DIR": str(tmp_path)},
        home=lambda: tmp_path,
        import_module=lambda name: cv2,
        find_spec=lambda name: object(),
    )
    result = check_offline_readiness(probes)["details"]["features"]["upscale"]
    assert result["ready"] is ready
    assert result["status"] == ("ready" if ready else "configured_unverified")
    assert result["runtime_available"] is runtime_available
    assert result["weights"][0] == {"path": str(weights), "present": True, "verified": weights_valid}
    assert not result["weights"][1]["present"]
    assert weights.is_file()


def test_offline_vision_anthropic_supports_description_but_not_semantic_qc(tmp_path):
    from kinocut.doctor_offline import check_offline_readiness
    from kinocut.host_probes import HostProbes

    probes = HostProbes(
        environ={
            "KINOCUT_OFFLINE": "1",
            "KINOCUT_VISION_MODE": "local",
            "KINOCUT_VISION_BASE_URL": "http://127.0.0.1:50911",
            "KINOCUT_VISION_API_STYLE": "anthropic",
        },
        home=lambda: tmp_path,
        import_module=lambda name: SimpleNamespace(),
        find_spec=lambda name: object(),
    )
    features = check_offline_readiness(probes)["details"]["features"]
    assert features["vision_product_description"]["ready"]
    assert not features["vision_semantic_qc"]["ready"]


def _installed_hyperframes(tmp_path) -> str:
    """An installed package: a launcher beside its manifest."""
    package = tmp_path / "node_modules" / "hyperframes"
    package.mkdir(parents=True)
    launcher = package / "hyperframes"
    launcher.write_text("#!/usr/bin/env node\nconsole.log('0.6.31');\n", encoding="utf-8")
    launcher.chmod(0o755)
    (package / "package.json").write_text('{"name": "hyperframes", "version": "0.6.31"}', encoding="utf-8")
    return str(launcher)


def test_run_diagnostics_marks_required_tools_ok_when_present(tmp_path):
    from mcp_video.doctor import run_diagnostics

    hyperframes = _installed_hyperframes(tmp_path)

    def fake_which(name: str) -> str | None:
        if name == "hyperframes":
            return hyperframes
        return f"/usr/bin/{name}" if name in {"ffmpeg", "ffprobe", "node", "npm", "npx"} else None

    def fake_version(command: list[str]) -> str | None:
        if command[:1] == ["/usr/bin/hyperframes"]:
            return "0.6.31"
        if command[:2] == ["node", "-e"]:
            return "0.6.31"
        return f"{command[0]} version 7.1.1"

    present_packages = {"mcp", "pydantic", "rich", "kinocut"}

    def fake_find_spec(name: str) -> ModuleSpec | None:
        if name not in present_packages:
            return None
        spec = ModuleSpec(name, loader=None)
        if name == "kinocut":
            spec.origin = "/env/site-packages/kinocut/__init__.py"
        return spec

    report = run_diagnostics(
        which=fake_which,
        version_runner=fake_version,
        find_spec=fake_find_spec,
        package_version=lambda name: "1.8.0" if name == "kinocut" else ("1.0.0" if name in present_packages else None),
    )

    checks = {check["name"]: check for check in report["checks"]}
    assert report["success"] is True
    assert report["summary"]["required_ok"] is True
    assert checks["mcp-video"]["ok"] is True
    assert checks["mcp-video"]["version"] == "1.8.0"
    assert checks["mcp-video"]["path"] == "/env/site-packages/kinocut/__init__.py"
    assert checks["ffmpeg"]["ok"] is True
    assert checks["ffprobe"]["ok"] is True
    assert checks["node"]["required"] is False
    assert checks["node"]["ok"] is True
    assert checks["npm"]["ok"] is True
    assert checks["npx"]["ok"] is True
    # A package manager is read from PATH, never executed.
    assert checks["npm"]["probed"] is False
    assert checks["npx"]["probed"] is False
    assert checks["npm"]["version"] is None
    # The doctor never executes a resolved Hyperframes script: it resolves
    # the path on disk and reads the version from the package metadata.
    assert checks["hyperframes"]["ok"] is True
    assert checks["hyperframes"]["path"] == hyperframes
    assert checks["hyperframes"]["version"] == "0.6.31"
    assert checks["hyperframes"]["hyperframes_version_source"] == "package metadata, read from disk"
    assert checks["@hyperframes/core"]["ok"] is True


def test_command_checks_resolve_the_executable_instead_of_the_display_name():
    from mcp_video.doctor import run_diagnostics

    looked_up: list[str] = []

    def fake_which(name: str) -> str | None:
        looked_up.append(name)
        return "/usr/bin/python3" if name == "python3" else None

    report = run_diagnostics(
        which=fake_which,
        version_runner=lambda command: "Python 3.14.5" if command == ["python3", "--version"] else None,
        find_spec=lambda name: None,
    )
    checks = {check["name"]: check for check in report["checks"]}

    assert checks["python"]["ok"] is True
    assert checks["python"]["path"] == "/usr/bin/python3"
    assert "python3" in looked_up


def test_python_command_check_rejects_unsupported_version():
    from mcp_video.doctor import run_diagnostics

    report = run_diagnostics(
        which=lambda name: "/usr/bin/python3" if name == "python3" else None,
        version_runner=lambda command: "Python 3.9.6" if command == ["python3", "--version"] else None,
        find_spec=lambda name: None,
    )
    checks = {check["name"]: check for check in report["checks"]}

    assert checks["python"]["ok"] is False
    assert checks["python"]["path"] == "/usr/bin/python3"
    assert checks["python"]["version"] == "Python 3.9.6"
    assert checks["python"]["install_hint"] == "Python 3.11+ is required."


def _node_only_which(name: str) -> str | None:
    return f"/usr/bin/{name}" if name in {"node", "npm", "npx"} else None


def _node_and_hyperframes_which(name: str) -> str | None:
    return f"/usr/bin/{name}" if name in {"node", "npm", "npx", "hyperframes"} else None


def _hyperframes_script(tmp_path) -> str:
    """An installed package: a launcher beside its manifest.
    The doctor reads the manifest; it does not run the launcher.
    """
    package = tmp_path / "node_modules" / "hyperframes"
    package.mkdir(parents=True)
    path = package / "hyperframes"
    path.write_text("#!/usr/bin/env node\nconsole.log('0.6.93');\n", encoding="utf-8")
    (package / "package.json").write_text('{"name": "hyperframes", "version": "0.6.93"}', encoding="utf-8")
    return str(path)


def test_node_check_reports_hyperframes_version_from_package_metadata(tmp_path):
    """The version comes from the manifest on disk, not from running the script."""
    from mcp_video.doctor import run_diagnostics

    def fake_version(command: list[str]) -> str | None:
        return "v22.0.0"

    hyperframes = _hyperframes_script(tmp_path)
    report = run_diagnostics(
        which=lambda name: hyperframes if name == "hyperframes" else _node_and_hyperframes_which(name),
        version_runner=fake_version,
        find_spec=lambda name: None,
    )
    checks = {check["name"]: check for check in report["checks"]}
    assert checks["node"]["hyperframes_version"] == "0.6.93"


def test_node_check_reports_no_hyperframes_version_without_a_manifest(tmp_path):
    from mcp_video.doctor import run_diagnostics

    def fake_version(command: list[str]) -> str | None:
        return "v22.0.0"

    launcher = tmp_path / "hyperframes"
    launcher.write_text("#!/usr/bin/env node\nconsole.log('0.6.93');\n", encoding="utf-8")
    report = run_diagnostics(
        which=lambda name: str(launcher) if name == "hyperframes" else _node_and_hyperframes_which(name),
        version_runner=fake_version,
        find_spec=lambda name: None,
    )
    checks = {check["name"]: check for check in report["checks"]}
    assert "hyperframes_version" not in checks["node"]
    assert "hyperframes_probe_skipped" in checks["node"]


def test_node_check_skips_npx_yes_without_hyperframes_cli():
    from mcp_video.doctor import run_diagnostics

    seen: list[list[str]] = []

    def fake_version(command: list[str]) -> str | None:
        seen.append(command)
        return "v22.0.0"

    report = run_diagnostics(which=_node_only_which, version_runner=fake_version, find_spec=lambda name: None)
    checks = {check["name"]: check for check in report["checks"]}
    assert "hyperframes_version" not in checks["node"]
    assert not any(command[:2] == ["npx", "--yes"] for command in seen)
    # The doctor does not run a package manager at all, not even for a version.
    assert not [command for command in seen if command[0] in {"npx", "npm"}]


@pytest.mark.skipif(shutil.which("node") is None, reason="requires Node.js")
def test_hyperframes_core_probe_handles_esm_only_exports(tmp_path):
    """Regression: @hyperframes/core is ESM-only with a restrictive exports map,
    so probing via require('@hyperframes/core/package.json') throws
    ERR_PACKAGE_PATH_NOT_EXPORTED. The probe must read the layout from disk."""
    from mcp_video.doctor import HYPERFRAMES_CORE_PROBE

    pkg_dir = tmp_path / "node_modules" / "@hyperframes" / "core"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "package.json").write_text(
        json.dumps(
            {
                "name": "@hyperframes/core",
                "version": "9.9.9",
                "type": "module",
                "exports": {".": {"import": "./dist/index.js"}},
            }
        )
    )

    result = subprocess.run(
        ["node", "-e", HYPERFRAMES_CORE_PROBE],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=tmp_path,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "9.9.9"


@pytest.mark.skipif(shutil.which("node") is None, reason="requires Node.js")
def test_hyperframes_core_probe_fails_when_package_absent(tmp_path):
    from mcp_video.doctor import HYPERFRAMES_CORE_PROBE

    result = subprocess.run(
        ["node", "-e", HYPERFRAMES_CORE_PROBE],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=tmp_path,
        timeout=30,
    )

    assert result.returncode == 1


def test_run_diagnostics_marks_required_tools_missing():
    from mcp_video.doctor import run_diagnostics

    report = run_diagnostics(which=lambda name: None, version_runner=lambda command: None, find_spec=lambda name: None)

    checks = {check["name"]: check for check in report["checks"]}
    assert report["success"] is True
    assert report["summary"]["required_ok"] is False
    assert checks["ffmpeg"]["ok"] is False
    assert checks["ffmpeg"]["required"] is True
    assert "Install FFmpeg" in checks["ffmpeg"]["install_hint"]


def test_doctor_reports_workspace_and_effective_guardrail_policy():
    from mcp_video.doctor import run_diagnostics

    report = run_diagnostics(which=lambda name: None, version_runner=lambda command: None, find_spec=lambda name: None)
    checks = {check["name"]: check for check in report["checks"]}

    assert {"workspace", "runtime_policy"} <= checks.keys()
    assert set(checks["workspace"]["permissions"]) == {"read", "write"}
    flags = checks["runtime_policy"]["flags"]
    assert flags["overwrite_default"] is False
    assert flags["network_egress_default"] is False


def test_public_doctor_report_carries_no_operator_configuration(monkeypatch):
    """The public report is a projection, not a copy of the operator's setup.

    Every environment family the doctor reads is set to a credential-shaped
    value; the returned payload — the shape video_doctor hands the caller —
    carries none of them, and says only that the setting is custom.
    """
    import json

    from kinocut.doctor import run_diagnostics

    monkeypatch.setenv("KINOCUT_VISION_MODE", "sk-credential-9f3a7c")
    monkeypatch.setenv("KINOCUT_HYPERFRAMES_TELEMETRY", "token-9f3a7c")
    monkeypatch.setenv("KINOCUT_REVIDEO_TELEMETRY", "token-9f3a7c")
    monkeypatch.setenv("KINOCUT_360_DIRECTOR", "director-9f3a7c")
    monkeypatch.setenv("KINOCUT_360_DIRECTOR_MODEL", "model-9f3a7c")
    monkeypatch.setenv("KINOCUT_360_DIRECTOR_BASE_URL", "https://user:token-9f3a7c@secret.invalid/endpoint")

    report = run_diagnostics(
        include_paths=False, which=lambda name: None, version_runner=lambda command: None, find_spec=lambda name: None
    )

    checks = {check["name"]: check for check in report["checks"]}
    policy = checks["runtime_policy"]["flags"]
    assert policy["vision_mode"]["state"] == "custom"
    assert "setting" in policy["vision_mode"]
    director = checks["sphere_director"]["details"]
    assert director["kind"] in {"local", "cloud", "none", "unresolved"}
    assert "9f3a7c" not in json.dumps(report)


def test_doctor_reports_rescue_readiness_from_existing_checks():
    from mcp_video.doctor import run_diagnostics

    from mcp_video.host_probes import HostProbes

    def ffmpeg_only(name: str) -> str | None:
        return f"/usr/bin/{name}" if name in {"ffmpeg", "ffprobe"} else None

    report = run_diagnostics(
        probes=HostProbes(filters=lambda _: frozenset({"eq", "loudnorm", "transpose"})),
        which=ffmpeg_only,
        version_runner=lambda command: f"{command[0]} version 8.0",
        find_spec=lambda name: None,
        package_version=lambda name: None,
    )

    assert report["rescue"] == {
        "core_ready": True,
        "local_only": True,
        "captions_available": False,
        "automatic_repair_types": [
            "audio_loudness",
            "container_timestamps",
            "exposure",
            "metadata",
            "rotation",
            "universal_mp4",
        ],
    }


def test_run_diagnostics_marks_command_probe_failures_missing():
    from mcp_video.doctor import run_diagnostics

    present_packages = {"mcp", "pydantic", "rich"}

    def fake_find_spec(name: str) -> ModuleSpec | None:
        return ModuleSpec(name, loader=None) if name in present_packages else None

    report = run_diagnostics(
        which=lambda name: f"/usr/bin/{name}",
        version_runner=lambda command: None,
        find_spec=fake_find_spec,
    )

    checks = {check["name"]: check for check in report["checks"]}
    assert report["summary"]["required_ok"] is False
    assert checks["ffmpeg"]["ok"] is False
    assert checks["ffmpeg"]["path"] == "/usr/bin/ffmpeg"


def test_run_diagnostics_checks_optional_packages_without_importing_them():
    from mcp_video.doctor import run_diagnostics

    present = {"PIL", "sklearn", "webcolors"}

    def fake_find_spec(name: str) -> ModuleSpec | None:
        return ModuleSpec(name, loader=None) if name in present else None

    report = run_diagnostics(
        which=lambda name: None,
        version_runner=lambda command: None,
        find_spec=fake_find_spec,
        package_version=lambda name: "1.0.0" if name in {"pillow", "scikit-learn", "webcolors"} else None,
    )

    checks = {check["name"]: check for check in report["checks"]}
    assert checks["pillow"]["ok"] is True
    assert checks["scikit-learn"]["ok"] is True
    assert checks["openai-whisper"]["ok"] is False
    assert checks["openai-whisper"]["required"] is False
    assert "kinocut[transcribe]" in checks["openai-whisper"]["install_hint"]
    assert "kinocut[stems]" in checks["demucs"]["install_hint"]
    assert "kinocut[stems]" in checks["torchcodec"]["install_hint"]
    assert "kinocut[upscale]" in checks["opencv-contrib-python"]["install_hint"]
    assert "kinocut[ai-scene]" in checks["imagehash"]["install_hint"]


def test_run_diagnostics_explains_manual_upscale_backend():
    import mcp_video.doctor as doctor

    report = doctor.run_diagnostics(
        which=lambda name: None,
        version_runner=lambda command: None,
        find_spec=lambda name: None,
        package_version=lambda name: None,
    )

    checks = {check["name"]: check for check in report["checks"]}
    assert "removed by modern TorchVision" in checks["basicsr"]["install_hint"]
    assert "OpenCV fallback" in checks["realesrgan"]["install_hint"]


def test_run_diagnostics_requires_matching_distribution_for_package_checks():
    from mcp_video.doctor import run_diagnostics

    present = {"mcp", "pydantic", "rich", "cv2", "kinocut"}

    def fake_find_spec(name: str) -> ModuleSpec | None:
        return ModuleSpec(name, loader=None) if name in present else None

    def fake_package_version(name: str) -> str | None:
        return "1.0.0" if name in {"mcp", "pydantic", "rich"} else None

    report = run_diagnostics(
        which=lambda name: f"/usr/bin/{name}" if name in {"ffmpeg", "ffprobe"} else None,
        version_runner=lambda command: f"{command[0]} version 7.1.1",
        find_spec=fake_find_spec,
        package_version=fake_package_version,
    )

    checks = {check["name"]: check for check in report["checks"]}
    assert report["summary"]["required_ok"] is True
    assert checks["opencv-contrib-python"]["ok"] is False
    assert checks["opencv-contrib-python"]["version"] is None


def test_run_diagnostics_reports_kinocut_import_path_when_distribution_metadata_missing():
    from mcp_video.doctor import run_diagnostics

    def fake_find_spec(name: str) -> ModuleSpec | None:
        if name != "kinocut":
            return ModuleSpec(name, loader=None) if name in {"mcp", "pydantic", "rich"} else None
        spec = ModuleSpec(name, loader=None)
        spec.origin = str(Path("/repo/kinocut/__init__.py"))
        return spec

    report = run_diagnostics(
        which=lambda name: f"/usr/bin/{name}" if name in {"ffmpeg", "ffprobe"} else None,
        version_runner=lambda command: f"{command[0]} version 7.1.1",
        find_spec=fake_find_spec,
        package_version=lambda name: None,
    )

    checks = {check["name"]: check for check in report["checks"]}
    assert checks["mcp-video"]["ok"] is True
    assert checks["mcp-video"]["path"] == "/repo/kinocut/__init__.py"
    assert checks["mcp-video"]["version"] is None


def test_cli_doctor_json_outputs_structured_report():
    result = subprocess.run(
        [sys.executable, "-m", "mcp_video", "doctor", "--offline", "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )

    assert result.returncode == 0
    data = json.loads(result.stdout)
    assert data["success"] is True
    assert "summary" in data
    assert isinstance(data["checks"], list)
    assert any(check["name"] == "mcp-video" for check in data["checks"])
    assert any(check["name"] == "ffmpeg" for check in data["checks"])


def test_cli_doctor_text_outputs_summary():
    result = subprocess.run(
        [sys.executable, "-m", "mcp_video", "doctor", "--offline"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )

    assert result.returncode == 0
    assert "Kinocut doctor" in result.stdout
    assert "ffmpeg" in result.stdout
    assert "hyperframes" in result.stdout
    assert "openai-whisper" in result.stdout


def test_run_diagnostics_includes_mcp_server_import_check():
    from mcp_video.doctor import run_diagnostics

    def fake_which(name: str) -> str | None:
        return f"/usr/bin/{name}" if name in {"ffmpeg", "ffprobe"} else None

    def fake_version(command: list[str]) -> str | None:
        return f"{command[0]} version 7.1.1"

    imported: list[str] = []

    def fake_import_module(name: str) -> object:
        imported.append(name)
        return object()

    report = run_diagnostics(
        which=fake_which,
        version_runner=fake_version,
        find_spec=lambda name: ModuleSpec(name, loader=None),
        package_version=lambda name: "1.0.0",
        import_module=fake_import_module,
    )

    checks = {check["name"]: check for check in report["checks"]}
    assert set(imported) == {
        "cv2",
        "kinocut.server",
        "onnxruntime",
        "kinocut.te.sphere_director",
        "kinocut",
        "mcp_video",
    }
    assert checks["mcp-server-import"]["ok"] is True
    assert checks["mcp-server-import"]["required"] is True
    assert report["summary"]["required_ok"] is True


def test_server_import_failure_breaks_required_summary():
    """The #445 scenario: doctor must not report OK while --mcp is dead."""

    from mcp_video.doctor import run_diagnostics

    def fake_which(name: str) -> str | None:
        return f"/usr/bin/{name}" if name in {"ffmpeg", "ffprobe"} else None

    def fake_version(command: list[str]) -> str | None:
        return f"{command[0]} version 7.1.1"

    def broken_import(name: str) -> object:
        raise ModuleNotFoundError("No module named 'fcntl'", name="fcntl")

    report = run_diagnostics(
        which=fake_which,
        version_runner=fake_version,
        find_spec=lambda name: ModuleSpec(name, loader=None),
        package_version=lambda name: "1.0.0",
        import_module=broken_import,
    )

    checks = {check["name"]: check for check in report["checks"]}
    assert checks["mcp-server-import"]["ok"] is False
    # The report names the kind of failure. The exception's own text can
    # carry a path, so it stays in the log and not in the report.
    assert checks["mcp-server-import"]["detail"] == "ModuleNotFoundError"
    assert "fcntl" not in checks["mcp-server-import"]["detail"]
    assert checks["mcp-server-import"]["install_hint"]
    assert report["summary"]["required_ok"] is False
    assert "mcp-server-import" in report["summary"]["missing_required"]


def test_server_import_check_survives_arbitrary_failure(caplog):
    from mcp_video.doctor import _check_mcp_server_import

    def exploding(name: str) -> object:
        raise RuntimeError("boom during import")

    with caplog.at_level("WARNING", logger="mcp_video.doctor"):
        check = _check_mcp_server_import(exploding)
    assert check["ok"] is False
    assert "RuntimeError" in check["detail"]
    assert "boom during import" in caplog.text


def test_server_import_check_ok_path():
    from mcp_video.doctor import _check_mcp_server_import

    check = _check_mcp_server_import(lambda name: object())
    assert check["ok"] is True
    assert check["required"] is True


def test_the_public_doctor_report_does_not_carry_machine_paths():
    """The MCP report says a path exists; it does not say where."""
    from kinocut.server_tools_doctor import video_doctor

    report = video_doctor()
    text = json.dumps(report, default=str)
    assert "/usr/" not in text
    assert "site-packages" not in text


@pytest.mark.parametrize(
    ("installed", "published", "yanked", "expected"),
    [
        ("1.16.0", "2.0.1", False, "2.0.1"),
        ("2.0.0", "2.0.1", True, None),
        ("2.0.1", "2.0.1", False, None),
        ("2.0.2", "2.1.0rc1", False, None),
        ("2.0.2", "2.0.1", False, None),
        ("2.0.2", None, False, None),
        ("2.4.0", "2.10.0", False, "2.10.0"),
    ],
)
def test_doctor_checks_for_newer_stable_releases(monkeypatch, installed, published, yanked, expected):
    from io import BytesIO

    from kinocut import doctor

    payload = {"info": {"version": published}, "urls": [{"yanked": yanked}]}
    monkeypatch.setattr(doctor, "urlopen", lambda *_args, **_kwargs: BytesIO(json.dumps(payload).encode()))
    assert doctor._newer_release(installed) == expected


def test_doctor_can_skip_unreachable_release_check(monkeypatch):
    from kinocut import doctor

    requests = []

    def unreachable(url, *, timeout):
        requests.append(url)
        raise TimeoutError

    monkeypatch.setattr(doctor, "urlopen", unreachable)

    def installed_version(name):
        return "1.16.0" if name == "kinocut" else doctor._DEFAULT_PROBES.package_version(name)

    # Programmatic diagnostics stay offline by default.
    assert "latest_version" not in doctor.run_diagnostics(package_version=installed_version)["checks"][0]
    assert requests == []
    report = doctor.run_diagnostics(check_release=True, package_version=installed_version)
    assert "latest_version" not in report["checks"][0]
    assert requests == ["https://pypi.org/pypi/kinocut/json"]


def test_doctor_release_check_runs_alongside_the_other_checks(monkeypatch):
    from kinocut import doctor

    def installed_version(name):
        return "1.16.0" if name == "kinocut" else doctor._DEFAULT_PROBES.package_version(name)

    monkeypatch.setattr(doctor, "_newer_release", lambda installed: "2.0.1" if installed else None)
    report = doctor.run_diagnostics(check_release=True, package_version=installed_version)
    assert report["checks"][0]["name"] == "mcp-video"
    assert report["checks"][0]["latest_version"] == "2.0.1"
    # The MCP tool's path, which leaves machine paths out, never asks PyPI.
    assert (
        "latest_version"
        not in doctor.run_diagnostics(package_version=installed_version, include_paths=False)["checks"][0]
    )


def test_doctor_text_reports_an_available_update(capsys):
    from kinocut.cli import formatting

    check = {
        "name": "mcp-video",
        "category": "core",
        "required": True,
        "ok": True,
        "version": "2.0.1",
        "latest_version": "2.1.0",
    }
    report = {"summary": {"required_ok": True}, "checks": [check]}
    formatting._format_doctor_text(report)
    text = capsys.readouterr().out
    assert "Update available" in text
    assert "2.0.1 (2.1.0 available)" in text
    assert "WARN" in text
