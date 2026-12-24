"""Regression pin for the dep-audit step's pip-audit allowlist arguments."""

from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_allowlist_rows_become_separate_pip_audit_arguments(tmp_path):
    """A joined "--ignore-vuln ID" word reaches pip-audit as a stray project path."""
    workflow = (ROOT / ".github" / "workflows" / "security.yml").read_text(encoding="utf-8")
    build = [line.strip() for line in workflow.splitlines() if "ignore_flags+=(" in line]
    assert build, "security.yml must append --ignore-vuln and the advisory id as two words"
    allowlist = tmp_path / "allow.txt"
    allowlist.write_text("# advisory  reason\n\nGHSA-rr9w-vmjp-9cg9 # pillow: no patched release\n", encoding="utf-8")
    script = "set -euo pipefail\nignore_flags=()\n"
    script += build[0].replace("scripts/pip_audit_allowlist.txt", str(allowlist))
    script += '\nprintf "%s\\n" "${ignore_flags[@]}"\n'
    built = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30, check=False)
    assert built.returncode == 0, built.stderr
    assert built.stdout.splitlines() == ["--ignore-vuln", "GHSA-rr9w-vmjp-9cg9"]
