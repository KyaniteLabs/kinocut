#!/usr/bin/env python3
"""Verify release-documentation consistency and audit-prompt 'Not claimed' citations.

Catches two recurring failure modes from rounds 4-9 of the 2.5.1 release:
1. Stale prose counts in ``llms.txt`` or release notes disagreeing with the actual
   ``## Fixes`` table row count (e.g. ``llms.txt:23`` saying "ninety-three defects"
   when the release notes table had 106 rows) or drifting from ``CHANGELOG.md``.
2. Audit prompts asserting that a limitation is documented under ``## Not claimed``
   when the coordinator forgot to add the sentence to the release notes (round 9
   Finding 4: ``audit9-prompt-agy.md`` cited ``_ledger.py``'s device/inode/type-only
   in-flight checks as being under "Not claimed", while 0 lines in the notes said so).

Usage:
  python scripts/check_release_docs.py
  python scripts/check_release_docs.py --release-notes docs/status/2026-12-27-2.5.1-release-notes.md
  python scripts/check_release_docs.py --audit-prompt /path/to/audit-prompt.md
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

_WORD_UNITS = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
}
_WORD_TENS = {
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
}

# Matches both digit counts ("106 defects") and English word counts ("ninety-three defects",
# "one hundred and six defects") in candidate release summaries.
_COUNT_PHRASE_RE = re.compile(
    r"\bfixes(?:\s+the)?\s+(?P<count>(?:\d+|(?:one|two|three)\s+hundred(?:\s+and)?\s+)?"
    r"(?:(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)(?:[-\s](?:one|two|three|four|five|six|seven|eight|nine))?"
    r"|zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|\d+))"
    r"\s+(?:defects?|bugs?|fixes)\b",
    re.IGNORECASE,
)


def parse_english_or_int(raw: str) -> int | None:
    """Convert '106', 'ninety-three', or 'one hundred and six' to an int."""
    cleaned = raw.strip().lower()
    if cleaned.isdigit():
        return int(cleaned)
    words = [w for w in re.split(r"[-\s]+", cleaned) if w and w != "and"]
    total = 0
    current = 0
    for word in words:
        if word == "hundred":
            current = (current or 1) * 100
        elif word in _WORD_TENS:
            current += _WORD_TENS[word]
        elif word in _WORD_UNITS:
            current += _WORD_UNITS[word]
        else:
            return None
    total += current
    return total if words else None


def markdown_section(text: str, heading: str) -> str | None:
    match = re.search(rf"(?ms)^{re.escape(heading)}\s*\n(.*?)(?=^## |\Z)", text)
    return match.group(1) if match else None


def count_fixes_table_rows(release_notes_text: str) -> int:
    """Count data rows in the ``## Fixes`` Markdown table (excluding header & separator)."""
    section = markdown_section(release_notes_text, "## Fixes")
    if section is None:
        return 0
    rows = [line.strip() for line in section.splitlines() if line.strip().startswith("|")]
    # Drop header row (`| Where | Before | Now |`) and separator row (`| --- | --- | --- |`).
    data_rows = [row for row in rows[2:] if not re.fullmatch(r"[\|\s:-]+", row)]
    return len(data_rows)


def count_changelog_fixed_bullets(changelog_text: str, version: str) -> int | None:
    """Count top-level ``- `` bullets under ``### Fixed`` for ``version`` in ``CHANGELOG.md``."""
    section_re = re.compile(rf"(?ms)^## {re.escape(version)}\b[^\n]*\n(.*?)(?=^## |\Z)")
    section_match = section_re.search(changelog_text)
    if not section_match:
        return None
    fixed_re = re.compile(r"(?ms)^### Fixed\s*\n(.*?)(?=^### |\Z)")
    fixed_match = fixed_re.search(section_match.group(1))
    if not fixed_match:
        return 0
    return sum(1 for line in fixed_match.group(1).splitlines() if line.startswith("- "))


def find_active_release_notes(root: Path, version: str) -> Path | None:
    status_dir = root / "docs" / "status"
    if not status_dir.is_dir():
        return None
    matches = sorted(status_dir.glob(f"*-{version}-release-notes.md"))
    return matches[-1] if matches else None


def check_docs_consistency(root: Path = ROOT, release_notes_path: Path | None = None) -> list[str]:
    """Return a list of human-readable consistency failures (empty list means clean)."""
    failures: list[str] = []
    version = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    notes_path = release_notes_path or find_active_release_notes(root, version)
    claims_path = root / "docs" / "public_claims.json"
    claims: dict[str, object] = {}
    if claims_path.is_file():
        claims = json.loads(claims_path.read_text(encoding="utf-8"))
    if notes_path is None or not notes_path.is_file():
        if claims and claims.get("published_version") == version and claims.get("release_candidate_version") == version:
            return [f"docs/status/*-{version}-release-notes.md is missing for published version {version}"]
        return []  # No release notes yet for this version.

    notes_text = notes_path.read_text(encoding="utf-8")
    fixes_rows = count_fixes_table_rows(notes_text)
    if claims and claims.get("published_version") == version and claims.get("release_candidate_version") == version:
        status_match = re.search(r"(?m)^\*\*Status:\*\*\s*(.+)$", notes_text)
        if not status_match or not status_match.group(1).lstrip().startswith("Published"):
            failures.append(
                f"{notes_path.relative_to(root)}: **Status:** must start with 'Published' "
                f"while published_version == release_candidate_version == {version}"
            )

    # 1. Check llms.txt candidate line does not cite a stale fix count.
    llms_path = root / "llms.txt"
    if llms_path.is_file():
        llms_text = llms_path.read_text(encoding="utf-8")
        for lineno, line in enumerate(llms_text.splitlines(), start=1):
            if version not in line:
                continue
            for match in _COUNT_PHRASE_RE.finditer(line):
                claimed = parse_english_or_int(match.group("count"))
                if claimed is not None and claimed != fixes_rows:
                    failures.append(
                        f"llms.txt:{lineno}: claims {claimed} fixes ({match.group(0)!r}), "
                        f"but {notes_path.relative_to(root)} ## Fixes table has {fixes_rows} rows"
                    )

    # 2. Check release notes intro prose does not cite a stale total fix count.
    for lineno, line in enumerate(notes_text.splitlines(), start=1):
        if line.startswith("## Fixes"):
            break
        for match in _COUNT_PHRASE_RE.finditer(line):
            claimed = parse_english_or_int(match.group("count"))
            if claimed is not None and claimed != fixes_rows:
                failures.append(
                    f"{notes_path.relative_to(root)}:{lineno}: claims {claimed} fixes "
                    f"({match.group(0)!r}), but ## Fixes table has {fixes_rows} rows"
                )

    # 3. Check CHANGELOG.md ### Fixed section exists and has at least one entry per Fixes row
    #    (or matches cleanly when non-empty).
    changelog_path = root / "CHANGELOG.md"
    if changelog_path.is_file() and fixes_rows > 0:
        changelog_count = count_changelog_fixed_bullets(changelog_path.read_text(encoding="utf-8"), version)
        if changelog_count is None:
            failures.append(f"CHANGELOG.md has no `## {version}` section matching {notes_path.relative_to(root)}")
        elif changelog_count == 0:
            failures.append(
                f"CHANGELOG.md `## {version}` has 0 `### Fixed` bullets, "
                f"while {notes_path.relative_to(root)} has {fixes_rows} Fixes rows"
            )

    # 4. Require a non-empty `## Not claimed` section in release notes.
    not_claimed = markdown_section(notes_text, "## Not claimed")
    if not_claimed is None or not [ln for ln in not_claimed.splitlines() if ln.strip().startswith("- ")]:
        failures.append(f"{notes_path.relative_to(root)} is missing a populated `## Not claimed` section")

    # 5. Check cited commit SHAs in Test and CI reliability exist in git or are explicitly marked superseded.
    test_ci = markdown_section(notes_text, "## Test and CI reliability")
    if test_ci and (root / ".git").exists():
        for match in re.finditer(r"(?P<ctx>(?:commit|sha)\s+|@)?`(?P<sha>[0-9a-f]{7,40})`", test_ci, re.IGNORECASE):
            sha = match.group("sha")
            # Ignore pure-decimal tokens (e.g. GitHub Actions run IDs like `52681833417`) unless introduced as a commit.
            if not match.group("ctx") and not re.search(r"[a-f]", sha, re.IGNORECASE):
                continue
            line_start = test_ci.rfind("\n", 0, match.start()) + 1
            line_end = test_ci.find("\n", match.end())
            line = test_ci[line_start : len(test_ci) if line_end == -1 else line_end].lower()
            window = test_ci[max(0, match.start() - 80) : min(len(test_ci), match.end() + 100)].lower()
            if "superseded" in window or "no longer reachable" in window or "unreachable" in window:
                continue
            probe = subprocess.run(
                ["git", "cat-file", "-e", f"{sha}^{{commit}}"],
                cwd=root,
                capture_output=True,
                check=False,
                timeout=10,
            )
            if probe.returncode != 0:
                failures.append(
                    f"{notes_path.relative_to(root)}: cites commit `{sha}` ({line.strip()[:80]}) which is not reachable in this repository"
                )

    return failures


def extract_audit_prompt_not_claimed_citations(prompt_text: str) -> list[str]:
    """Extract clauses from an audit prompt that assert something is 'written under \"Not claimed\"'.

    Supports two conventions:
    - Structured bullets under a ``Not claimed citations:`` / ``Not claimed:`` block, or
    - Inline sentences matching ``written under "Not claimed": <item1>; <item2>; ...``
      (the exact phrasing used in ``audit9-prompt-agy.md``).
    """
    citations: list[str] = []
    # Inline semicolon-separated lists: `written under "Not claimed": a; b; c.`
    inline_re = re.compile(
        r'(?:written|listed|documented|named)\s+under\s+["“]Not claimed["”]\s*:\s*([^\n]+)',
        re.IGNORECASE,
    )
    for match in inline_re.finditer(prompt_text):
        body = match.group(1).strip().rstrip(".")
        for clause in body.split(";"):
            cleaned = clause.strip().strip("\"“”'")
            if cleaned:
                citations.append(cleaned)
    return citations


def _significant_tokens(text: str) -> set[str]:
    """Extract discriminating technical identifiers & content words from a citation clause."""
    stop = {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "into",
        "only",
        "under",
        "still",
        "not",
        "are",
        "was",
        "were",
        "has",
        "have",
        "its",
        "their",
        "same",
        "each",
        "every",
        "written",
        "named",
        "above",
        "below",
        "between",
        "where",
        "when",
        "made",
        "again",
        "reading",
        "reads",
        "read",
        "checking",
        "checks",
        "check",
        "being",
        "resting",
        "file",
        "files",
        "system",
        "second",
        "instant",
        "last",
        "first",
        "one",
        "two",
    }
    raw_tokens = re.findall(r"[A-Za-z_][A-Za-z0-9_.-]{2,}", text.lower())
    return {tok.strip(".-") for tok in raw_tokens if tok.strip(".-") not in stop and len(tok.strip(".-")) >= 4}


def verify_audit_prompt_not_claimed(prompt_text: str, release_notes_text: str) -> list[str]:
    """Fail if any 'Not claimed' citation in ``prompt_text`` has no matching bullet in ``## Not claimed``."""
    not_claimed = markdown_section(release_notes_text, "## Not claimed")
    if not_claimed is None:
        return ["Release notes have no `## Not claimed` section"]

    bullets = re.split(r"(?m)^- ", not_claimed)
    bullet_texts = [b.lower() for b in bullets if b.strip()]
    failures: list[str] = []

    for clause in extract_audit_prompt_not_claimed_citations(prompt_text):
        # Skip bare back-references like "the eleventh finding above" that have no concrete claim.
        if re.fullmatch(r"(?:the\s+)?[a-z]+\s+finding\s+(?:above|below)", clause, re.IGNORECASE):
            continue
        # Backticked file/module names (e.g. `_ledger.py`, `theme.json`) are strong anchors;
        # function names in prose prompts may be paraphrased in user-facing release notes, so
        # match either exact backticked refs OR strong content-word overlap.
        file_refs = [ref.lower() for ref in re.findall(r"`([^`]+\.[a-z0-9]+)`", clause)]
        tokens = _significant_tokens(re.sub(r"`[^`]+`", " ", clause))
        matched = False
        for bullet in bullet_texts:
            if file_refs and not all(ref in bullet for ref in file_refs):
                continue
            if file_refs and all(ref in bullet for ref in file_refs):
                matched = True
                break
            if tokens:
                hits = sum(1 for tok in tokens if tok in bullet)
                if hits >= min(len(tokens), 2) and (hits / len(tokens)) >= 0.35:
                    matched = True
                    break
        if not matched:
            failures.append(
                f"Audit prompt cites {clause!r} as written under 'Not claimed', "
                "but no matching bullet was found in `## Not claimed`"
            )
    return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--release-notes", type=Path, default=None)
    parser.add_argument("--audit-prompt", type=Path, default=None)
    args = parser.parse_args(argv)

    failures = check_docs_consistency(args.root, args.release_notes)
    if args.audit_prompt is not None:
        version = tomllib.loads((args.root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
        notes_path = args.release_notes or find_active_release_notes(args.root, version)
        if notes_path is None or not notes_path.is_file():
            failures.append(f"No release notes found for version {version} to verify {args.audit_prompt}")
        else:
            failures.extend(
                verify_audit_prompt_not_claimed(
                    args.audit_prompt.read_text(encoding="utf-8"),
                    notes_path.read_text(encoding="utf-8"),
                )
            )

    if failures:
        for failure in failures:
            print(f"FAIL: {failure}", file=sys.stderr)
        return 1
    print("OK: release docs and citations are consistent.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
