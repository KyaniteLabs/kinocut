"""The generated indexes in the reference docs must match the code."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ALL_ROW = re.compile(r"^\| `all` \| (\d+) \|", re.MULTILINE)
ALL_SENTENCE = re.compile(r"lists all (\d+) tools")


def test_reference_doc_indexes_are_current() -> None:
    result = subprocess.run(
        [sys.executable, "scripts/generate_reference_index.py", "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_tools_doc_all_count_matches_the_registry() -> None:
    """The two hand-written ``all`` counts in docs/TOOLS.md equal the registry size.

    The test above guards the generated index at the end of the document. The
    ``all`` row of the listing table near the top and the sentence that points
    at the index are written by hand, and both still said 208 after #923 moved
    the surface to 210. ``KINOCUT_TOOLS=all`` serves exactly the registry
    (``test_cold_server_modes_are_isolated``), so the registry size is the
    number the document has to state.
    """
    from kinocut.tool_registry import TOOL_REGISTRY

    doc = (ROOT / "docs" / "TOOLS.md").read_text(encoding="utf-8")
    row = ALL_ROW.search(doc)
    sentence = ALL_SENTENCE.search(doc)
    assert row is not None, "docs/TOOLS.md no longer has an `all` row in its listing table"
    assert sentence is not None, "docs/TOOLS.md no longer says the complete index lists all N tools"
    served = len(TOOL_REGISTRY)
    assert int(row.group(1)) == served, (
        f"docs/TOOLS.md lists {row.group(1)} tools for `all`; the registry serves {served}"
    )
    assert int(sentence.group(1)) == served, (
        f"docs/TOOLS.md says the complete index lists {sentence.group(1)} tools; the registry serves {served}"
    )
