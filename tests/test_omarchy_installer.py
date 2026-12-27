"""The Omarchy installer reports the theme directory that kino itself reads."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from kinocut import omarchy_theme

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "packaging" / "omarchy" / "install-omarchy.sh"

OK = "[ok] Omarchy current theme directory detected: "
MISSING = "[info] Omarchy theme directory not found"

# (id, which theme directories exist, extra environment, the one kino resolves to or None)
CASES = [
    ("nothing", (), {}, None),
    ("modern", ("state",), {}, "state"),
    ("legacy", ("config",), {}, "config"),
    ("modern_wins_over_legacy", ("state", "config"), {}, "state"),
    ("override_wins", ("override",), {"KINOCUT_OMARCHY_DIR": "{override}"}, "override"),
    ("override_tilde", ("override",), {"KINOCUT_OMARCHY_DIR": "~/{override_rel}"}, "override"),
    ("override_wins_even_when_it_points_nowhere", ("config",), {"KINOCUT_OMARCHY_DIR": "{override}"}, None),
]


def _install_theme(directory: Path) -> None:
    (directory / "theme").mkdir(parents=True)
    (directory / "theme.name").write_text("kanagawa\n", encoding="utf-8")


def _run_installer(env: dict[str, str]) -> str:
    bash = shutil.which("bash")
    assert bash is not None
    proc = subprocess.run(
        [bash, str(INSTALLER), "--dry-run", "--skip-theme"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


@pytest.mark.skipif(os.name == "nt" or shutil.which("bash") is None, reason="the installer is a Bash script")
@pytest.mark.parametrize("roots", ["xdg", "home"])
@pytest.mark.parametrize(
    ("present", "extra_env", "expected"), [case[1:] for case in CASES], ids=[case[0] for case in CASES]
)
def test_installer_reports_the_theme_directory_kino_reads(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    roots: str,
    present: tuple[str, ...],
    extra_env: dict[str, str],
    expected: str | None,
) -> None:
    home = tmp_path / "home"
    state_root, config_root = home / ".local" / "state", home / ".config"
    env = {"HOME": str(home), "PATH": os.environ.get("PATH", os.defpath)}
    if roots == "xdg":
        # Relocated roots prove both lookups honour the XDG variables.
        state_root, config_root = tmp_path / "xdg-state", tmp_path / "xdg-config"
        env.update({"XDG_STATE_HOME": str(state_root), "XDG_CONFIG_HOME": str(config_root)})
        monkeypatch.setenv("XDG_STATE_HOME", str(state_root))
        monkeypatch.setenv("XDG_CONFIG_HOME", str(config_root))
    else:
        monkeypatch.delenv("XDG_STATE_HOME", raising=False)
        monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.delenv("KINOCUT_OMARCHY_DIR", raising=False)
    monkeypatch.setenv("HOME", str(home))

    directories = {
        "state": state_root / "omarchy" / "current",
        "config": config_root / "omarchy" / "current",
        "override": home / "themes" / "current",
    }
    for name in present:
        _install_theme(directories[name])
    for key, value in extra_env.items():
        env[key] = value.format(override=directories["override"], override_rel="themes/current")
        monkeypatch.setenv(key, env[key])

    # What kino itself resolves under the same environment.
    kino_dir = omarchy_theme._default_omarchy_dir()
    kino_found = omarchy_theme._has_omarchy_state(kino_dir)

    out = _run_installer(env)
    ok_lines = [line for line in out.splitlines() if line.startswith(OK)]
    if expected is None:
        assert not kino_found
        assert ok_lines == []
        assert MISSING in out
    else:
        assert kino_found and kino_dir == directories[expected]
        assert ok_lines == [OK + str(directories[expected])]
        assert MISSING not in out
