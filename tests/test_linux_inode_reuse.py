"""Real Linux-only kernel inode-reuse tests (no monkeypatched SimpleNamespace stat objects).

In #1029, macOS APFS passed every local run because APFS rarely hands a freed inode
number back immediately; Ubuntu Linux CI immediately caught that ``unlink()`` followed
by creating a new file in the same directory reuses the exact freed inode number, letting
a foreign file impersonate Kinocut's planned object when ``st_ctime_ns`` was omitted.

This module runs ONLY on Linux (skipped on macOS and Windows) inside ``test-shard`` and
``compatibility-shard`` so every PR exercises genuine Linux inode reuse without touching
``mcpb.yml``'s locked per-OS lane budgets.

Note on Linux coarse timestamps: Linux filesystems stamp ``ctime``/``mtime`` on the
kernel timer tick (typically 1-10 ms). The test sleeps 20 ms between Kinocut's original
install and the rival's unlink+recreate so ``st_ctime_ns`` advances cleanly across a tick
with zero CI flakiness; same-tick reuse remains a documented boundary under "Not claimed".
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from kinocut import omarchy_native as on, omarchy_ownership as own
from kinocut.data_dirs import _resolve_override
from kinocut.errors import MCPVideoError

FOREIGN = "foreign-file-reusing-freed-inode\n"
# 20 ms reliably crosses Linux's 1-10 ms coarse timer tick (HZ=100..1000) without flaking.
_TICK_SLEEP_S = 0.02


def _recreate_until_inode_reused(path: Path, payload: str, *, max_attempts: int = 8) -> bool:
    """Unlink ``path`` and recreate it in place until Linux hands back the exact same ``st_ino``.

    Returns True iff real kernel inode reuse was observed. Keep ``max_attempts`` small so callers
    can retry with a fresh inode if a parallel ``pytest-xdist`` worker claims the freed one.
    """
    original_ino = path.lstat().st_ino
    for _ in range(max_attempts):
        path.unlink()
        path.write_text(payload, encoding="utf-8")
        if path.lstat().st_ino == original_ino:
            return True
    return False


@pytest.fixture()
def linux_omarchy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    home = tmp_path / "home"
    state = home / ".local" / "state" / "omarchy" / "current"
    (state / "theme").mkdir(parents=True)
    (state / "theme.name").write_text("tokyo-night\n", encoding="utf-8")
    (state / "theme" / "colors.toml").write_text(
        'mode = "dark"\naccent = "#7aa2f7"\nbackground = "#1a1b26"\n', encoding="utf-8"
    )
    data = home / "data"
    data.mkdir()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    kino = bin_dir / "kino"
    kino.write_text("#!/bin/sh\n", encoding="utf-8")
    kino.chmod(0o755)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("KINOCUT_DATA_DIR", str(data))
    monkeypatch.setenv("KINOCUT_OMARCHY_DIR", str(state))
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    _resolve_override.cache_clear()
    return SimpleNamespace(home=home, which={"kino": str(kino)}.get)


@pytest.mark.skipif(sys.platform != "linux", reason="Real kernel inode reuse is verified on Linux filesystems")
def test_linux_reused_inode_during_replacing_write_is_refused_and_spared(
    linux_omarchy: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When Linux hands a recreated foreign hook the exact freed inode, write_planned refuses."""
    hook = on.hook_path(linux_omarchy.home)
    original_mkstemp = tempfile.mkstemp
    original_stat: os.stat_result | None = None
    reused_observed = False

    def plant_reused_inode(**kw: object):
        nonlocal reused_observed
        if Path(str(kw.get("dir") or "/")) == hook.parent and not reused_observed:
            time.sleep(_TICK_SLEEP_S)
            reused_observed = _recreate_until_inode_reused(hook, FOREIGN)
        return original_mkstemp(**kw)  # type: ignore[arg-type]

    for _ in range(16):
        if hook.exists():
            hook.unlink()
        on.install_hook(linux_omarchy.home, linux_omarchy.which)
        original_stat = hook.lstat()
        reused_observed = False
        with monkeypatch.context() as mp:
            mp.setattr(tempfile, "mkstemp", plant_reused_inode)
            with pytest.raises(MCPVideoError) as refused:
                on.install_hook(linux_omarchy.home, linux_omarchy.which)
        assert refused.value.code == "hook_name_taken"
        assert hook.read_text(encoding="utf-8") == FOREIGN
        assert [p.name for p in hook.parent.glob(".*")] == [], "no temporary file left behind"
        if reused_observed:
            break

    assert original_stat is not None
    assert reused_observed, (
        f"Linux filesystem at {hook.parent} did not reuse inode {original_stat.st_ino} across 16 fresh files; "
        "verify runner tmpdir filesystem"
    )
    assert hook.lstat().st_ino == original_stat.st_ino
    assert hook.lstat().st_ctime_ns > original_stat.st_ctime_ns


def _create_reused_inode_target(tmp_path: Path) -> tuple[Path, own.FileIdentity, int]:
    for attempt in range(32):
        target = tmp_path / f"piece-{attempt}.txt"
        target.write_text("kinocut-original\n", encoding="utf-8")
        judged = own.identity(target)
        assert judged is not None
        original_ino = target.lstat().st_ino
        time.sleep(_TICK_SLEEP_S)
        if _recreate_until_inode_reused(target, FOREIGN):
            return target, judged, original_ino
    raise AssertionError(f"expected Linux inode reuse on {tmp_path}")


@pytest.mark.skipif(sys.platform != "linux", reason="Real kernel inode reuse is verified on Linux filesystems")
def test_linux_reused_inode_is_never_unlinked_by_omarchy_unlink_identity(tmp_path: Path) -> None:
    """``omarchy_ownership.unlink_identity`` spares a foreign file occupying a reused Linux inode."""
    target, judged, original_ino = _create_reused_inode_target(tmp_path)
    assert target.lstat().st_ino == original_ino

    assert own.unlink_identity(target, judged) is False
    assert target.is_file() and target.read_text(encoding="utf-8") == FOREIGN
    assert os.lstat(target).st_ino == original_ino
