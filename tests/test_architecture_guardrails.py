"""Architecture guardrails for the post-remediation module layout."""

from __future__ import annotations

import ast
from functools import cache
from importlib.util import resolve_name
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "kinocut"


@cache
def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


@cache
def _package_py_files(package: Path) -> tuple[Path, ...]:
    return tuple(sorted(p for p in package.rglob("*.py") if "__pycache__" not in p.parts))


@cache
def source_lines(path: Path) -> tuple[str, ...]:
    return tuple(_read_text(path).splitlines())


@cache
def parse_module(path: Path) -> ast.Module:
    return ast.parse(_read_text(path), filename=str(path))


@cache
def _module_function_spans(path: Path) -> tuple[tuple[int, str, int], ...]:
    return tuple(
        (node.lineno, node.name, node.end_lineno - node.lineno + 1)
        for node in ast.walk(parse_module(path))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.end_lineno is not None
    )


def test_all_runtime_modules_and_functions_obey_project_size_limits() -> None:
    """Apply maintainability policy to both packages, including new subsystems."""
    violations = []
    for package in (PACKAGE, ROOT / "kinocut_sound"):
        for path in _package_py_files(package):
            relative = path.relative_to(ROOT).as_posix()
            if module_line_count(path) > 800:
                violations.append(f"{relative}: module exceeds 800 lines")
            for lineno, name, span in _module_function_spans(path):
                if span > 80:
                    violations.append(f"{relative}:{lineno}: {name} exceeds 80 lines")
    assert not violations, "\n".join(violations)


FACADE_MODULES = {
    "engine.py": {
        "max_lines": 140,
        "allowed_assignments": {"apply_mask", "apply_filter", "overlay_video", "split_screen", "video_batch"},
    },
    "server.py": {
        "max_lines": 180,
        "allowed_assignments": set(),
    },
}


def _imports_below(path: Path, forbidden: str) -> list[str]:
    package = ".".join(path.parent.relative_to(ROOT).parts)
    imports = []
    for node in ast.walk(parse_module(path)):
        if isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = resolve_name("." * node.level + (node.module or ""), package)
            imports.extend(f"{base}.{alias.name}" for alias in node.names)
    return [name for name in imports if name == forbidden or name.startswith(forbidden + ".")]


def test_workflow_does_not_import_projectstore():
    for path in _package_py_files(PACKAGE / "workflow"):
        assert not _imports_below(path, "kinocut.projectstore"), path


def test_errors_do_not_import_cli_parser():
    assert not _imports_below(PACKAGE / "errors.py", "kinocut.cli.parser")
    assert not _imports_below(PACKAGE / "tool_routing.py", "kinocut.cli.parser")


def test_core_cli_handlers_do_not_dispatch_through_legacy_facade():
    assert "mcp_video.engine:" not in _read_text(PACKAGE / "cli/handlers_core.py")


def _docstring_lines(tree: ast.Module) -> set[int]:
    lines: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
                and first.end_lineno is not None
            ):
                lines.update(range(first.lineno, first.end_lineno + 1))
    return lines


def module_line_count(path: Path) -> int:
    """Count non-blank, non-comment, non-docstring code lines so prose never triggers LOC golf."""
    doc_lines = _docstring_lines(parse_module(path))
    return sum(
        1
        for lineno, line in enumerate(source_lines(path), 1)
        if lineno not in doc_lines and (stripped := line.strip()) and not stripped.startswith("#")
    )


def public_engine_modules() -> list[Path]:
    return sorted(PACKAGE.glob("engine*.py"))


def server_modules() -> list[Path]:
    return sorted(PACKAGE.glob("server*.py"))


def test_engine_and_server_facades_stay_thin() -> None:
    """The old giant engine/server files should remain compatibility facades."""
    for relative_path, limits in FACADE_MODULES.items():
        path = PACKAGE / relative_path
        assert module_line_count(path) <= limits["max_lines"], f"{relative_path} is no longer a thin facade"

        tree = parse_module(path)
        definitions = [
            node.name for node in tree.body if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
        ]
        assert definitions == [], f"{relative_path} should re-export/import behavior, not define {definitions}"

        assignments = {
            target.id
            for node in tree.body
            if isinstance(node, ast.Assign)
            for target in node.targets
            if isinstance(target, ast.Name)
        }
        assert assignments <= limits["allowed_assignments"], f"{relative_path} has unexpected facade assignments"


def test_engine_modules_stay_below_project_size_limit() -> None:
    """No engine module should grow back into the pre-remediation monolith."""
    oversized = {
        path.relative_to(ROOT).as_posix(): module_line_count(path)
        for path in public_engine_modules()
        if module_line_count(path) > 800
    }

    assert oversized == {}


def test_split_engine_modules_stay_below_size_limit() -> None:
    """Modules split out of the hyperframes/workflow monoliths (WP-C) stay ≤800 LOC.

    These were 1302/1000 lines before the split and were not previously guarded,
    which is why they grew. Lock the ceiling so a future addition cannot silently
    undo the split.
    """
    split_modules = [
        PACKAGE / "hyperframes_engine.py",
        PACKAGE / "hyperframes_ops.py",
        PACKAGE / "hyperframes_ops_helpers.py",
        PACKAGE / "workflow" / "executor.py",
        PACKAGE / "workflow" / "receipt.py",
    ]
    oversized = {
        path.relative_to(ROOT).as_posix(): module_line_count(path)
        for path in split_modules
        if module_line_count(path) > 800
    }
    assert oversized == {}, f"split modules exceeded 800 LOC: {oversized}"


def test_rescue_verifier_functions_stay_below_project_size_limit() -> None:
    """Independent verification checks must remain cohesive and reviewable."""

    path = PACKAGE / "rescue" / "verifier.py"
    oversized = {
        node.name: node.end_lineno - node.lineno + 1
        for node in ast.walk(parse_module(path))
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        and node.end_lineno is not None
        and node.end_lineno - node.lineno + 1 > 80
    }

    assert oversized == {}


def test_server_modules_stay_below_project_size_limit() -> None:
    """Server registration groups should remain reviewable and split by family."""
    oversized = {
        path.relative_to(ROOT).as_posix(): module_line_count(path)
        for path in server_modules()
        if module_line_count(path) > 800
    }

    assert oversized == {}


def test_engine_operation_modules_do_not_import_compatibility_facade() -> None:
    """Engine implementation modules must not depend on the compatibility facade."""
    offenders: dict[str, list[str]] = {}
    for path in public_engine_modules():
        if path.name == "engine.py":
            continue
        tree = parse_module(path)
        bad_imports: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                # Catch: "from engine import …", "from kinocut.engine import …",
                # "from . import engine", "from .engine import …"
                if node.module in {"engine", "kinocut.engine"}:
                    bad_imports.append(f"from {node.module} import ...")
                if node.level and node.level >= 1 and node.module == "engine":
                    bad_imports.append(f"from {'.' * node.level}engine import ...")
                if node.level == 1 and node.module is None:
                    for alias in node.names:
                        if alias.name == "engine":
                            bad_imports.append("from . import engine")
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "kinocut.engine":
                        bad_imports.append("import kinocut.engine")
        if bad_imports:
            offenders[path.relative_to(ROOT).as_posix()] = bad_imports

    assert offenders == {}


def test_server_tool_modules_register_against_server_app_not_facade() -> None:
    """Tool groups should import mcp from server_app to avoid circular facade coupling."""
    offenders: dict[str, list[str]] = {}
    for path in sorted(PACKAGE.glob("server_tools_*.py")):
        tree = parse_module(path)
        bad_imports: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                # Catch: "from server import …", "from kinocut.server import …",
                # "from . import server", "from .server import …"
                if node.module in {"server", "kinocut.server"}:
                    bad_imports.append(f"from {node.module} import ...")
                if node.level and node.level >= 1 and node.module == "server":
                    bad_imports.append(f"from {'.' * node.level}server import ...")
                if node.level == 1 and node.module is None:
                    for alias in node.names:
                        if alias.name == "server":
                            bad_imports.append("from . import server")
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "kinocut.server":
                        bad_imports.append("import kinocut.server")
        if bad_imports:
            offenders[path.relative_to(ROOT).as_posix()] = bad_imports

    assert offenders == {}


def test_shared_ffmpeg_helpers_remain_canonical_for_core_utilities() -> None:
    """Prevent new copies of the canonical FFmpeg helper utilities."""
    allowed_definitions = {
        "_run_ffmpeg": {"kinocut/ffmpeg_helpers.py"},
        "_get_video_duration": {"kinocut/ffmpeg_helpers.py"},
        "_seconds_to_srt_time": {"kinocut/ffmpeg_helpers.py"},
    }
    definitions = {name: set() for name in allowed_definitions}

    for path in sorted(PACKAGE.glob("*.py")):
        if path.name.startswith("._"):
            continue  # macOS AppleDouble artifacts in tar/Finder-copied trees
        tree = parse_module(path)
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name in definitions:
                definitions[node.name].add(path.relative_to(ROOT).as_posix())

    assert definitions == allowed_definitions


# ---------------------------------------------------------------------------
# WP-D: function-size guardrail
# ---------------------------------------------------------------------------

#: Maximum function length (body lines) per the project size policy.
FUNCTION_LINE_LIMIT = 80

#: Frozen baseline of functions that already exceed FUNCTION_LINE_LIMIT.
#: As each function is decomposed, remove its entry here so the net tightens.
_FUNCTION_SIZE_BASELINE: dict[str, set[str]] = {}


def _functions_exceeding_limit() -> dict[str, set[str]]:
    """Return ``{module_path: {function_name}}`` for every function > LIMIT lines."""
    result: dict[str, set[str]] = {}
    for path in _package_py_files(PACKAGE):
        relative = path.relative_to(ROOT).as_posix()
        for _lineno, name, span in _module_function_spans(path):
            if span > FUNCTION_LINE_LIMIT:
                result.setdefault(relative, set()).add(name)
    return result


def test_no_new_functions_exceed_size_limit() -> None:
    """No function may exceed 80 lines unless it is in the frozen baseline.

    As WP-D decomposes each offender, remove its entry from
    ``_FUNCTION_SIZE_BASELINE`` so the net tightens and regression is caught.
    """
    current = _functions_exceeding_limit()

    new_offenders: dict[str, set[str]] = {}
    for module, names in current.items():
        allowed = _FUNCTION_SIZE_BASELINE.get(module, set())
        fresh = names - allowed
        if fresh:
            new_offenders[module] = fresh

    assert not new_offenders, (
        f"New functions exceeding {FUNCTION_LINE_LIMIT} lines detected "
        f"(baseline has {_sum_baseline()} entries). "
        f"Either decompose them to <= {FUNCTION_LINE_LIMIT} lines or, "
        f"if intentional, add them to _FUNCTION_SIZE_BASELINE:\n"
        f"{new_offenders}"
    )


def _sum_baseline() -> int:
    return sum(len(names) for names in _FUNCTION_SIZE_BASELINE.values())


def test_all_runtime_python_modules_stay_below_project_size_limit() -> None:
    """Apply the same ceiling to every host and neutral runtime package module."""
    oversized = {
        path.relative_to(ROOT).as_posix(): module_line_count(path)
        for package in (PACKAGE, ROOT / "kinocut_sound")
        for path in _package_py_files(package)
        if module_line_count(path) > 800
    }
    assert oversized == {}, f"runtime modules exceeded 800 LOC: {oversized}"
