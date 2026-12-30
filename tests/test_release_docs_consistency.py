"""Documentation-consistency guards for release notes, llms.txt, CHANGELOG.md, and audit prompts.

Prevents:
1. Stale prose fix counts in ``llms.txt`` or release notes (round 6/9: ``llms.txt:23``
   said "ninety-three defects" when the Fixes table had 106 rows).
2. Audit prompts claiming a limitation is under ``## Not claimed`` when the release
   notes omit it (round 9 Finding 4).
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_checker():
    spec = importlib.util.spec_from_file_location("check_release_docs", ROOT / "scripts" / "check_release_docs.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_repository_release_docs_and_llms_txt_are_consistent() -> None:
    """Active release notes, llms.txt, and CHANGELOG.md agree on fix counts and sections."""
    checker = _load_checker()
    failures = checker.check_docs_consistency(ROOT)
    assert failures == [], "\n".join(failures)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("93", 93),
        ("106", 106),
        ("nine", 9),
        ("ninety-three", 93),
        ("one hundred and six", 106),
        ("one hundred twelve", 112),
    ],
)
def test_english_and_integer_count_parser(raw: str, expected: int) -> None:
    checker = _load_checker()
    assert checker.parse_english_or_int(raw) == expected


def test_stale_llms_txt_count_fails_while_count_free_prose_passes(tmp_path: Path) -> None:
    checker = _load_checker()
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "kinocut"\nversion = "2.5.1"\n', encoding="utf-8")
    (tmp_path / "CHANGELOG.md").write_text(
        "## 2.5.1 - 2026-12-27\n\n### Fixed\n\n- Fixed one.\n- Fixed two.\n", encoding="utf-8"
    )
    notes_dir = tmp_path / "docs" / "status"
    notes_dir.mkdir(parents=True)
    (notes_dir / "2026-12-27-2.5.1-release-notes.md").write_text(
        "# Kinocut 2.5.1\n\n"
        "## Fixes\n\n"
        "| Where | Before | Now |\n"
        "| --- | --- | --- |\n"
        "| A | broken | fixed |\n"
        "| B | broken | fixed |\n\n"
        "## Not claimed\n\n"
        "- **Not verified on Omarchy hardware.**\n",
        encoding="utf-8",
    )

    # Stale prose count (claims ninety-three vs 2 rows) must fail.
    (tmp_path / "llms.txt").write_text(
        "- **Prepared candidate:** 1.6.29 shim -> kinocut 2.5.1 (fixes the ninety-three defects listed).\n",
        encoding="utf-8",
    )
    failures = checker.check_docs_consistency(tmp_path)
    assert len(failures) == 1 and "claims 93 fixes" in failures[0]

    # Count-free phrasing passes without needing updates on every PR.
    (tmp_path / "llms.txt").write_text(
        "- **Prepared candidate:** 1.6.29 shim -> kinocut 2.5.1 (fixes the defects listed in its release notes).\n",
        encoding="utf-8",
    )
    assert checker.check_docs_consistency(tmp_path) == []


def test_status_candidate_and_decimal_run_id_rules(tmp_path: Path) -> None:
    checker = _load_checker()
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "kinocut"\nversion = "2.6.1"\n', encoding="utf-8")
    (tmp_path / "docs" / "public_claims.json").parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / "docs" / "public_claims.json").write_text(
        '{"published_version": "2.6.1", "release_candidate_version": "2.6.1"}\n', encoding="utf-8"
    )
    notes_dir = tmp_path / "docs" / "status"
    notes_dir.mkdir(parents=True, exist_ok=True)
    notes = notes_dir / "2026-12-29-2.6.1-release-notes.md"
    notes.write_text(
        "# Kinocut 2.6.1\n\n"
        "**Status:** Candidate (preparing for tag)\n\n"
        "## Fixes\n\n"
        "| Where | Before | Now |\n"
        "| --- | --- | --- |\n"
        "| A | old | new |\n\n"
        "## Test and CI reliability\n\n"
        "- Run `52681833417` passed.\n\n"
        "## Not claimed\n\n"
        "- Nothing extra.\n",
        encoding="utf-8",
    )
    (tmp_path / "CHANGELOG.md").write_text("## 2.6.1 - 2026-12-29\n\n### Fixed\n\n- Fixed A.\n", encoding="utf-8")
    (tmp_path / ".git").mkdir()
    failures = checker.check_docs_consistency(tmp_path)
    assert any("must start with 'Published'" in msg for msg in failures)
    assert not any("52681833417" in msg for msg in failures)


def test_audit_prompt_not_claimed_citation_fails_when_missing_from_release_notes() -> None:
    """Reproduces round 9 Finding 4: prompt cites `_ledger.py` under 'Not claimed', notes omit it."""
    checker = _load_checker()
    prompt = (
        'Not changed, on purpose, and written under "Not claimed": '
        "the instant between `require_planned_identity` and `os.replace`; "
        "the in-flight judgements of a staged link in `_ledger.py` reading device, inode and file type only.\n"
    )
    notes_missing = (
        "## Not claimed\n\n"
        "- **Replacing Kinocut's own Omarchy piece:** `require_planned_identity` immediately followed by `os.replace`.\n"
    )
    missing_failures = checker.verify_audit_prompt_not_claimed(prompt, notes_missing)
    assert len(missing_failures) == 1
    assert "_ledger.py" in missing_failures[0]

    notes_present = (
        notes_missing
        + "- **Staged-link judgements in `_ledger.py`:** in-flight checks compare device, inode and file type only.\n"
    )
    assert checker.verify_audit_prompt_not_claimed(prompt, notes_present) == []
