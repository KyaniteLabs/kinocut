"""Content-addressed cache for the pinned Revideo template node_modules tree."""

from __future__ import annotations

import hashlib
import os
import platform
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

from .data_dirs import cache_home
from .errors import RevideoRenderError
from .limits import DOCTOR_COMMAND_TIMEOUT
from .process_tree import sanitized_subprocess_env

TEMPLATE_DIR = Path(__file__).parent / "revideo_template"
_CACHE_KEY_PREFIX = 24
_COMPLETE_MARKER = ".complete"


@lru_cache(maxsize=8)
def _node_version_token(node_bin: str, real_path: str, mtime_ns: int) -> str:
    del real_path, mtime_ns
    try:
        proc = subprocess.run(  # noqa: S603
            [node_bin, "--version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=DOCTOR_COMMAND_TIMEOUT,
            check=False,
            env=sanitized_subprocess_env(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    return (proc.stdout or "").strip() if proc.returncode == 0 else "unknown"


def template_deps_cache_key(template_dir: Path = TEMPLATE_DIR) -> str:
    """Return a platform-, Node-, and lockfile-bound key for vendored deps."""
    digest = hashlib.sha256()
    for name in ("package.json", "package-lock.json"):
        digest.update(name.encode("ascii"))
        digest.update(b"\0")
        digest.update((template_dir / name).read_bytes())
        digest.update(b"\0")
    node_bin = shutil.which("node")
    node_ver = "unknown"
    if node_bin is not None:
        try:
            real_node = os.path.realpath(node_bin)
            mtime_ns = os.stat(real_node).st_mtime_ns
            node_ver = _node_version_token(node_bin, real_node, mtime_ns)
        except OSError:
            node_ver = "unknown"
    for part in (sys.platform, platform.machine(), node_ver):
        digest.update(part.encode("utf-8", errors="replace"))
        digest.update(b"\0")
    return digest.hexdigest()[:_CACHE_KEY_PREFIX]


def _is_real_dir(path: Path) -> bool:
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode)


def _is_valid_cache_entry(entry: Path) -> bool:
    return (
        _is_real_dir(entry)
        and _is_real_dir(entry / "node_modules")
        and (entry / _COMPLETE_MARKER).is_file()
        and not (entry / _COMPLETE_MARKER).is_symlink()
    )


def _populate_cache_entry(
    entry: Path,
    template_dir: Path,
    timeout: int | float,
    run_npm_fn: Callable[..., subprocess.CompletedProcess[str]],
) -> bool:
    cache_root = entry.parent
    cache_root.mkdir(parents=True, exist_ok=True)
    if entry.is_symlink() or (entry.exists() and not _is_valid_cache_entry(entry)):
        return False
    if _is_valid_cache_entry(entry):
        return True
    stage = Path(tempfile.mkdtemp(prefix=".stage-", dir=cache_root))
    try:
        for name in ("package.json", "package-lock.json"):
            shutil.copyfile(template_dir / name, stage / name)
        result = run_npm_fn(["ci", "--no-audit", "--no-fund"], stage, timeout)
        if result.returncode != 0:
            raise RevideoRenderError("npm ci", result.returncode, result.stderr)
        if not _is_real_dir(stage / "node_modules"):
            return False
        (stage / _COMPLETE_MARKER).write_text("ok\n", encoding="utf-8")
        try:
            os.replace(stage, entry)
        except OSError:
            if not _is_valid_cache_entry(entry):
                return False
        return _is_valid_cache_entry(entry)
    finally:
        if stage.exists():
            shutil.rmtree(stage, ignore_errors=True)


def ensure_cached_template_node_modules(
    project: Path,
    timeout: int | float,
    run_npm_fn: Callable[..., subprocess.CompletedProcess[str]],
    *,
    template_dir: Path = TEMPLATE_DIR,
) -> bool:
    """Link ``project/node_modules`` to a verified content-addressed template cache."""
    link_path = project / "node_modules"
    if os.path.lexists(link_path):
        return False
    try:
        entry = cache_home() / "revideo-deps" / template_deps_cache_key(template_dir)
        if not _is_valid_cache_entry(entry) and not _populate_cache_entry(entry, template_dir, timeout, run_npm_fn):
            return False
        link_path.symlink_to(entry / "node_modules", target_is_directory=True)
        return True
    except OSError:
        return False
