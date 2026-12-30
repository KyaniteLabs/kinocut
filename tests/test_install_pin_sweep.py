"""Every current install or launch instruction must pin the released version.

Dated records — release notes, research, plans, decision records, the claims
history — keep their own history and are not re-written. Everything a reader
would run today, and every remediation string the package ships, must name the
exact release it belongs to.

Two surfaces ship inside the wheel they describe, so they name the release
being cut (``pyproject.toml``) rather than the release PyPI serves today: the
package description, and the packaged source, whose remediation strings
(``pip install "kinocut[extra]==X"``) are read by whoever runs that wheel.
``scripts/check_version_drift.py`` enforces the same rule on the packaged
source against every release; before it existed, each tagged tree from
v2.0.0 to v2.2.0 shipped hints naming the previous release.

The sweep covers the launch grammars too: pip, pipx, uv, uvx and npm all name
the distribution differently, and an unpinned `uvx` launch would sail past a
pip-only check. The former name ships as a shim, so ``mcp-video`` is a grammar
of its own. A current status file is a current surface: it is scanned, and
the history it records is pinned to the version that was true at the time.

Pinning is not enough on its own: the sweep compares the captured version
with the release it must name. ``pip install kinocut==1.15.2`` is pinned and
still wrong.

Statements are read too. An install verb is not the only way a current file
names the release a reader gets: a document's upgrade title, its "X is
published" sentence, a post-upgrade version assertion, a registry mention in
a comment. Each cutover from 2.2.0 to 2.3.0 moved the launch pins beside
them and left at least one of them on an outgoing release, and the launch
grammars could not see it. A verification command that asserts an outgoing
release exits 1 against the version its own document pins.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DATED_PARTS = ("research", "plans", "archive", "retired", "adr", "release-notes", "proofs")
DATED_FILES = (
    "CHANGELOG.md",
    "public_claims.json",
    "DIRECTORY_REBRAND_STATUS.md",
    "VERIFICATION.md",
    "RELEASE_1.8_CHECKLIST.md",
)
#: A ``VERIFICATION.md`` is a dated observation record (the T3 Code plugin's was observed on
#: 2026-12-02 against the 2.2.0 runtime). Its pins are what was observed, not an instruction, so a
#: release never rewrites them: measured on the 2.2.2 cutover, where the sweep would have turned
#: the host's own echo of its launch arguments into a 2.2.2 run that never happened.
# ``docs/RELEASE_1.8_CHECKLIST.md`` is a completed release's audit record ("all imperative
# language and pre-release values below are historical"), verification commands included. Its
# one current line, the published result, is ``test_public_claims``'s to read.
# The current status file is a current surface, not a dated record.
CURRENT_FILES = ("docs/status/NOW.md",)
SCANNED_SUFFIXES = (".md", ".txt", ".py", ".json", ".yaml", ".yml", ".toml")
#: Where a line that opens with ``#`` is a heading. In a config or source
#: file it is a comment, and a comment is an instruction line like any other.
PROSE_SUFFIXES = (".md", ".txt")
ROOT_MANIFESTS = ("server.json", "smithery.yaml", "gemini-extension.json", "mcpb/manifest.json", "package.json")


def _expected_pins() -> dict[str, str]:
    claims = json.loads((ROOT / "docs" / "public_claims.json").read_text(encoding="utf-8"))
    shim = tomllib.loads((ROOT / "compat" / "mcp-video-shim" / "pyproject.toml").read_text(encoding="utf-8"))
    return {
        "kinocut": claims["published_version"],
        "mcp-video": claims.get("published_mcp_video_version", shim["project"]["version"]),
    }


# The release every current surface must name (derived from single sources of truth).
EXPECTED_PINS = _expected_pins()

# README-PYPI.md is the long description baked into the package it ships in, so it
# names that package's own version, not the previous release. Otherwise the 2.0.0
# page on PyPI would tell readers to install 1.16.5.
PACKAGE_DESCRIPTION = "README-PYPI.md"


def _package_version() -> str:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def _shim_version() -> str:
    return tomllib.loads((ROOT / "compat" / "mcp-video-shim" / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]["version"]


# Every grammar that names the distribution, with the distribution it names.
# Each capture is the version token that follows the package name; it must be
# the release in EXPECTED_PINS for that distribution. The token is
# version-shaped on purpose: a capture that ran to the end of the word would
# swallow the punctuation around it — a backtick, a comma, a closing paren —
# and call a correct pin wrong.
VERSION_PATTERN = r"(?:==|@)?[0-9][0-9A-Za-z]*(?:\.[0-9A-Za-z]+)*"


def _grammar(prefix: str) -> re.Pattern[str]:
    """Compile a grammar that captures the version token after the package name."""
    return re.compile(prefix + rf"(?P<version>{VERSION_PATTERN})?")


def _package_grammars(distribution: str) -> tuple[re.Pattern[str], ...]:
    """Every launch grammar that can name this distribution.

    The shim ships as ``mcp-video`` on PyPI and is launched through the same
    forms as the package itself: pip, pipx, uvx, and the ``--from`` and
    ``--with`` launch flags in both their whitespace and JSON-array spellings.
    A grammar that only knows pip leaves the other forms unchecked.
    """
    name = re.escape(distribution)
    extras = r"(?:\[[a-z0-9,-]+\])?"
    return (
        _grammar(rf"pip\s+install(?:\s+--?[\w-]+)*\s+[\"']?{name}{extras}[\"']?"),
        _grammar(rf"pipx\s+run(?:\s+--?[\w-]+)*\s+[\"']?{name}{extras}[\"']?"),
        _grammar(rf"--from(?:[\"']\s*,\s*[\"']|\s+[\"']?){name}{extras}[\"']?"),
        _grammar(rf"--with(?:[\"']\s*,\s*[\"']|\s+[\"']?){name}{extras}[\"']?"),
        _grammar(rf"\"args\"\s*:\s*\[\s*[\"']{name}{extras}[\"']?"),
        # A bare `uvx <package>` is a launch wherever it appears: in a code
        # block, in a sentence that tells the reader to run it, or in prose
        # that names the registry entry's stdio package. Only a dated record
        # may keep the version that was true at the time.
        _grammar(rf"(?<![A-Za-z0-9_.-])(?:\$ )?uvx\s+[\"']?{name}{extras}[\"']?"),
    )


INSTALL_GRAMMARS = (
    *(
        (distribution, pattern)
        for distribution in ("kinocut", "mcp-video")
        for pattern in _package_grammars(distribution)
    ),
    # The npm distribution is the package itself; the shim is PyPI-only.
    ("kinocut", _grammar(r"npm\s+install\s+(?:-\S+\s+)*[\"']?kinocut")),
)

#: A bare extra reference names the package too. In prose — a README's
#: mention of the extra, a CLI's own help text — the reader copies it, so
#: it has to name a release. Which release it names is not this rule's
#: business: a current file may record a dated fact ("first shipped as
#: ``kinocut[object-matte]==1.15.1``"), and rewriting that to the current
#: release would make the record false.
BARE_EXTRA_GRAMMARS = (("kinocut", _grammar(r"(?<![A-Za-z0-9_.-])kinocut\[[a-z0-9,-]+\]")),)


def _statement_grammars(distribution: str) -> tuple[re.Pattern[str], ...]:
    """Statements that name a release with no install verb in front of it.

    A cutover moves the launch pins beside these and leaves them on the
    outgoing release, and the launch grammars cannot see them.

    A bare pin in prose is not among them. A current file may record a
    dated fact (``first shipped as kinocut[object-matte]==1.15.1``), and
    which release that names is not this rule's business. The one exception
    is the shim named beside a publication statement (``_PUBLISHED_SHIM``).
    """
    name = re.escape(distribution)
    extras = r"(?:\[[a-z0-9,-]+\])?"
    # `m.version("kinocut")`, `metadata.version("kinocut")`, `version("kinocut")`.
    installed = rf"(?:[\w.]+\.)?version\(\s*[\"']{name}[\"']\s*\)"
    if distribution == "kinocut":
        installed += rf"|{name}\.__version__"
    return (
        # `assert m.version("kinocut") == kinocut.__version__ == "2.2.0"`.
        re.compile(rf"(?:{installed})(?:\s*==\s*[\w.]+)*\s*==\s*[\"'](?P<version>{VERSION_PATTERN})"),
        # `# kinocut — guardrailed video editing MCP server (PyPI: kinocut 2.2.0)`.
        re.compile(rf"PyPI:\s*{name}{extras}\s+(?P<version>{VERSION_PATTERN})"),
    )


#: The release the text itself calls published: `2.2.2 is published`, and
#: `launch the published **2.2.0** local stdio MCP server`. The emphasised
#: form only: `the published 2.2.0 wheel` is a fact about that release.
_PUBLICATION_STATEMENTS = (
    re.compile(rf"(?<![A-Za-z0-9_.-])(?P<version>{VERSION_PATTERN})\s+is\s+published\b"),
    re.compile(rf"\bpublished\s+(?:\*\*|`)(?P<version>{VERSION_PATTERN})"),
)

#: `# Fleet upgrade to Kinocut 2.2.2`: a heading that names the release it
#: moves a reader to.
UPGRADE_TARGET = re.compile(
    rf"\b(?:upgrades?|upgrading)\s+to\s+(?:Kinocut\s+)?(?P<version>{VERSION_PATTERN})", re.IGNORECASE
)

#: ``2.2.2 is published; the matching published compatibility installer is
#: mcp-video==1.6.25``: one sentence, two halves. A cutover that moves one
#: and not the other pairs a release with the previous release's shim.
_PUBLISHED_SHIM = re.compile(
    rf"^(?=.*\bis\s+published\b).*?(?<![A-Za-z0-9_.-])mcp-video(?:\[[a-z0-9,-]+\])?==(?P<version>{VERSION_PATTERN})"
)

STATEMENT_GRAMMARS = (
    ("kinocut", UPGRADE_TARGET),
    *(("kinocut", pattern) for pattern in _PUBLICATION_STATEMENTS),
    *(("kinocut", pattern) for pattern in _statement_grammars("kinocut")),
    *(("mcp-video", pattern) for pattern in _statement_grammars("mcp-video")),
    ("mcp-video", _PUBLISHED_SHIM),
)


def _captured_version(token: str) -> str:
    """The version a capture names, with the installer prefix removed."""
    captured = (token or "").strip()
    for prefix in ("==", "@"):
        if captured.startswith(prefix):
            return captured[len(prefix) :]
    return captured


def _is_dated(relative: Path) -> bool:
    """Whether a path is a dated record rather than a current surface."""
    if any(_DATED_NAME.match(part) for part in relative.parts):
        # A file or directory named for a day is a record of that day.
        return True
    if relative.name in DATED_FILES:
        return True
    return any(part in DATED_PARTS for part in relative.parts)


#: A release section names the version it describes. What is under such a
#: heading is a record of that release, not a current instruction.
_RELEASE_HEADING = re.compile(r"^(?:#{1,6}\s.*?\b|\*\*)(\d+\.\d+\.\d+)")
#: A line that opens with a publication date is a record of what shipped.
_PUBLISHED_LINE = re.compile(r"^Published\s+\d{4}-\d{2}-\d{2}\b")
#: A file named for a day is a record of that day. The directory it sits in
#: says nothing: a runbook and a release note live in the same place.
_DATED_NAME = re.compile(r"^\d{4}-\d{2}-\d{2}")


def _is_dated_line(line: str, dated_section: bool) -> bool:
    """Whether a line records a dated fact rather than giving an instruction.

    A current file may hold history — a README names the release it
    published, and its changelog names every release before that. Those
    records keep the version that was true at the time; rewriting them
    would make the record false. Everything else is an instruction a reader
    may copy, so it has to name the release.

    The classification is structural: a section that names a version, or a
    line that opens with a publication date. A line that merely *contains* a
    date and a version somewhere is not history — otherwise an instruction
    could exempt itself by mentioning a day.
    """
    if dated_section:
        return True
    return bool(_PUBLISHED_LINE.match(line.strip()))


def _current_files() -> list[Path]:
    roots = ("docs", "kinocut", "examples", "plugins", "skills", "compat", "workflows", ".github")
    files = [
        ROOT / "README.md",
        ROOT / "README-PYPI.md",
        ROOT / "llms.txt",
        ROOT / "extensions" / "chrome" / "README.md",
    ]
    files.extend(path for path in (ROOT / name for name in ROOT_MANIFESTS) if path.exists())
    files.extend(path for path in (ROOT / name for name in CURRENT_FILES) if path.exists())
    for name in roots:
        base = ROOT / name
        if not base.exists():
            continue
        files.extend(sorted(path for path in base.rglob("*") if path.is_file() and path.suffix in SCANNED_SUFFIXES))
    keep: list[Path] = []
    for path in files:
        relative = path.relative_to(ROOT)
        if relative.as_posix() in CURRENT_FILES:
            keep.append(path)
            continue
        if _is_dated(relative):
            continue
        if _DATED_NAME.match(path.name):
            continue
        keep.append(path)
    return keep


#: Source roots that ship inside the wheel; their pins follow pyproject.toml.
PACKAGED_SOURCE_ROOTS = ("kinocut", "kinocut_sound")
CANDIDATE_DOC_FILES = (PACKAGE_DESCRIPTION, "skills/kinocut/SKILL.md", "compat/mcp-video-shim/README.md")


def _follows_the_release_being_cut(relative: Path) -> bool:
    return relative.as_posix() in CANDIDATE_DOC_FILES or relative.parts[:1] in tuple(
        (root,) for root in PACKAGED_SOURCE_ROOTS
    )


def _offenders(path: Path, relative: Path, *, expected_pins: dict[str, str] | None = None) -> list[str]:
    """The install instructions in one file that do not name the release."""
    offenders: list[str] = []
    text = path.read_text(encoding="utf-8", errors="replace")
    expected = dict(EXPECTED_PINS if expected_pins is None else expected_pins)
    if expected_pins is None and _follows_the_release_being_cut(relative):
        expected["kinocut"] = _package_version()
        expected["mcp-video"] = _shim_version()
    section_version: str | None = None
    prose = relative.suffix in PROSE_SUFFIXES
    for number, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        heading = _RELEASE_HEADING.match(stripped) if prose else None
        if prose and (stripped.startswith("#") or heading):
            # A heading opens a section. A section that names a release is
            # about that release, and its commands are that release's —
            # unless the heading is itself an instruction, an upgrade
            # target. That one names the release a reader is moved to, so
            # it is held to the release like any statement, and the lines
            # under it are instructions too: a stale title shelters nothing.
            upgrade_target = heading is not None and UPGRADE_TARGET.search(stripped) is not None
            section_version = heading.group(1) if heading and not upgrade_target else None
        published = bool(_PUBLISHED_LINE.match(stripped))
        for distribution, grammar in INSTALL_GRAMMARS:
            for match in grammar.finditer(line):
                captured = _captured_version(match.group(1) or "")
                if captured:
                    if captured == expected[distribution]:
                        # Correctly pinned to the shipped release, wherever
                        # the line sits.
                        continue
                    if section_version is not None and captured == section_version:
                        # A release section's commands are that release's
                        # commands: the record keeps its own version.
                        continue
                    if published:
                        # A record keeps the version that was true then.
                        continue
                    # A launch that names some other version is a stale
                    # instruction, not a record.
                # No version at all is an instruction, whatever it sits in:
                # a reader can copy it and get something unpinned.
                offender = f"{relative}:{number}: {line.strip()}"
                if offender not in offenders:
                    offenders.append(offender)
        if section_version is not None or published:
            # A record may name the extra as it was.
            continue
        for _distribution, grammar in BARE_EXTRA_GRAMMARS:
            for match in grammar.finditer(line):
                if match.group(1):
                    continue
                offender = f"{relative}:{number}: {line.strip()}"
                if offender not in offenders:
                    offenders.append(offender)
        # A statement is checked on an instruction line only. In a release
        # section or on a published line it is the record's own.
        for distribution, grammar in STATEMENT_GRAMMARS:
            for match in grammar.finditer(line):
                if _captured_version(match.group(1) or "") == expected[distribution]:
                    continue
                offender = f"{relative}:{number}: {line.strip()}"
                if offender not in offenders:
                    offenders.append(offender)
    return offenders


def test_a_bare_extra_reference_is_an_offender(tmp_path):
    # A reader copies a bare extra reference out of prose and installs
    # whatever PyPI serves that day, so it has to name a release.
    path = tmp_path / "README.md"
    path.write_text("Install the `kinocut[object-matte]` extra.\n", encoding="utf-8")
    assert _offenders(path, Path("README.md"))


def test_a_pinned_extra_reference_is_not_an_offender(tmp_path):
    path = tmp_path / "README.md"
    path.write_text("Install the `kinocut[object-matte]==1.16.5` extra.\n", encoding="utf-8")
    assert not _offenders(path, Path("README.md"))


def test_a_dated_fact_keeps_its_own_old_version_in_a_current_file(tmp_path):
    # A current status file may record when an extra first shipped, naming
    # the release that was true then. Rewriting the record to the current
    # release would falsify it; flagging it as stale would force that
    # rewrite. The version capture is what makes it a record.
    path = tmp_path / "README.md"
    path.write_text(
        "Object-matte streaming decode shipped as `kinocut[object-matte]==1.15.1`"
        " (2026-08-31) and is still installable.\n",
        encoding="utf-8",
    )
    assert not _offenders(path, Path("README.md"))


def test_an_installed_version_assertion_names_the_release(tmp_path):
    # The post-upgrade verification command of docs/FLEET_UPGRADE.md, as it
    # stood on master after the 2.3.0 cutover: it asserted an outgoing
    # release, and exit 1 is what a reader got from the version the same
    # document pins.
    page = tmp_path / "docs" / "FLEET_UPGRADE.md"
    page.parent.mkdir(parents=True, exist_ok=True)
    current = EXPECTED_PINS["kinocut"]
    stale = (
        "/path/to/environment/bin/python -c 'import importlib.metadata as m, kinocut, mcp_video; "
        'assert m.version("kinocut") == kinocut.__version__ == "2.2.0"; '
        "assert kinocut.Client is mcp_video.Client; print(kinocut.__version__, kinocut.__file__)'\n"
    )
    page.write_text(stale, encoding="utf-8")
    assert _offenders(page, Path("docs/FLEET_UPGRADE.md")) == ["docs/FLEET_UPGRADE.md:1: " + stale.strip()]
    page.write_text(stale.replace('"2.2.0"', f'"{current}"'), encoding="utf-8")
    assert not _offenders(page, Path("docs/FLEET_UPGRADE.md"))


def test_a_registry_mention_in_a_comment_names_the_release(tmp_path):
    # smithery.yaml's header comment, as it stood on master after the 2.3.0
    # cutover: the launch pin under it had moved and the comment had not.
    manifest = tmp_path / "smithery.yaml"
    current = EXPECTED_PINS["kinocut"]
    stale = "# kinocut — guardrailed video editing MCP server (PyPI: kinocut 2.2.0)\n"
    manifest.write_text(stale, encoding="utf-8")
    assert _offenders(manifest, Path("smithery.yaml")) == ["smithery.yaml:1: " + stale.strip()]
    manifest.write_text(stale.replace("kinocut 2.2.0", f"kinocut {current}"), encoding="utf-8")
    assert not _offenders(manifest, Path("smithery.yaml"))
    # A link to the project page names no release.
    manifest.write_text("- PyPI: https://pypi.org/project/kinocut/\n", encoding="utf-8")
    assert not _offenders(manifest, Path("smithery.yaml"))


def test_a_hash_line_is_a_heading_in_prose_and_a_comment_elsewhere(tmp_path):
    # Read as a heading, a config file's comment that names a release opened
    # a record of that release, and the launch pin under it was exempt as the
    # record's own. A `#` line is a heading in prose only.
    config = tmp_path / "smithery.yaml"
    config.write_text(
        "# kinocut — guardrailed video editing MCP server (PyPI: kinocut 1.15.2)\n"
        '{"command":"uvx","args":["--from","kinocut==1.15.2","kino","--mcp"]}\n',
        encoding="utf-8",
    )
    offenders = _offenders(config, Path("smithery.yaml"))
    assert [offender.split(":")[1] for offender in offenders] == ["1", "2"]
    page = tmp_path / "docs" / "PAGE.md"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text("## 1.15.2\n\npip install kinocut==1.15.2\n", encoding="utf-8")
    assert not _offenders(page, Path("docs/PAGE.md"))


@pytest.mark.parametrize(
    "line",
    [
        "2.2.2 is published (published 2026-12-10); read the CHANGELOG before restarting a consumer.",
        "All configurations below launch the published **2.2.0** local stdio MCP server.",
        "Install from PyPI: the published `2.2.0` package includes the optional object-matte extra.",
    ],
)
def test_a_publication_statement_names_the_release(tmp_path, line):
    # Each cutover from 2.2.0 on left one of these on an outgoing release:
    # the 2.2.2 cutover the install page's sentence, the 2.3.0 cutover the
    # fleet-upgrade document's.
    page = tmp_path / "docs" / "PAGE.md"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(line + "\n", encoding="utf-8")
    assert _offenders(page, Path("docs/PAGE.md")) == [f"docs/PAGE.md:1: {line}"]


def test_a_fact_about_a_published_release_keeps_its_version(tmp_path):
    # `In published 2.2.0` and `the published 2.2.0 wheel` say something
    # about that release. They do not say it is the release a reader gets.
    page = tmp_path / "README.md"
    page.write_text(
        "There is no `video_360_*` tool. In published 2.2.0, `kino intent` also proposes a plan.\n"
        "The published 2.2.0 wheel is immutable on PyPI; its hints stay until a hotfix.\n",
        encoding="utf-8",
    )
    assert not _offenders(page, Path("README.md"))


def test_an_upgrade_title_names_the_release_and_shelters_nothing(tmp_path):
    # The fleet-upgrade document's title and opening sentence, as they stood
    # on master after the 2.3.0 cutover: both still named the outgoing
    # release while every command under them pinned the new one. A title
    # that names an upgrade target is an instruction. It is held to the
    # release, and it does not make the lines under it a record of the
    # release it names.
    page = tmp_path / "docs" / "FLEET_UPGRADE.md"
    page.parent.mkdir(parents=True, exist_ok=True)
    kinocut, shim = EXPECTED_PINS["kinocut"], EXPECTED_PINS["mcp-video"]
    opening = (
        f"# Fleet upgrade to Kinocut {kinocut}\n\n"
        f"{kinocut} is published (published 2026-12-11); the matching published compatibility "
        f"installer is `mcp-video=={shim}`.\n\n## Inventory and rollout\n"
    )
    page.write_text(opening, encoding="utf-8")
    assert not _offenders(page, Path("docs/FLEET_UPGRADE.md"))
    page.write_text(opening.replace(kinocut, "2.2.2").replace(shim, "1.6.25"), encoding="utf-8")
    offenders = _offenders(page, Path("docs/FLEET_UPGRADE.md"))
    assert [offender.split(":")[1] for offender in offenders] == ["1", "3"]


def test_the_shim_named_beside_a_publication_statement_names_its_release(tmp_path):
    # One sentence, two halves: the release and the installer that matches
    # it. The 2.3.0 cutover moved neither, so the sentence still paired the
    # outgoing release with its shim.
    page = tmp_path / "docs" / "FLEET_UPGRADE.md"
    page.parent.mkdir(parents=True, exist_ok=True)
    kinocut, shim = EXPECTED_PINS["kinocut"], EXPECTED_PINS["mcp-video"]
    half_moved = (
        f"{kinocut} is published (published 2026-12-11); the matching published compatibility "
        "installer is `mcp-video==1.6.25`.\n"
    )
    page.write_text(half_moved, encoding="utf-8")
    assert _offenders(page, Path("docs/FLEET_UPGRADE.md")) == ["docs/FLEET_UPGRADE.md:1: " + half_moved.strip()]
    page.write_text(half_moved.replace("1.6.25", shim), encoding="utf-8")
    assert not _offenders(page, Path("docs/FLEET_UPGRADE.md"))
    # Away from that sentence a pinned mention in prose is a dated fact.
    page.write_text("The legacy installer `mcp-video==1.6.4` first shipped with 1.13.0.\n", encoding="utf-8")
    assert not _offenders(page, Path("docs/FLEET_UPGRADE.md"))


def test_the_sweep_reads_statements_for_both_distributions():
    assert {distribution for distribution, _grammar in STATEMENT_GRAMMARS} == {"kinocut", "mcp-video"}


def test_a_prose_command_without_a_pin_is_an_offender(tmp_path):
    # A sentence that tells the reader to run it is a launch, wherever the
    # sentence is and however it is punctuated.
    path = tmp_path / "README.md"
    path.write_text("Run `uvx kinocut doctor` to check the install.\n", encoding="utf-8")
    assert _offenders(path, Path("README.md"))


def test_a_dated_looking_instruction_with_an_unpinned_launch_is_an_offender(tmp_path):
    # A line that mentions a day and a version is not a record: the launch
    # on it is an instruction a reader can copy, so it has to name a
    # release.
    path = tmp_path / "README.md"
    path.write_text(
        "Run on 2026-10-28: uvx kinocut doctor; validated against 1.16.5\n",
        encoding="utf-8",
    )
    assert _offenders(path, Path("README.md"))


def test_a_dated_release_record_keeps_its_own_uvx_mention(tmp_path):
    # The changelog records what the release said at the time. Rewriting it
    # to the current release would make the record false, and a record that
    # names the registry entry does not give the reader a command to copy.
    path = tmp_path / "README.md"
    path.write_text(
        "**1.16.2** (2026-10-21):\n\n"
        "- Official MCP Registry entry republished as the local `uvx` stdio package `kinocut`.\n",
        encoding="utf-8",
    )
    assert not _offenders(path, Path("README.md"))


def test_a_dated_record_with_an_unpinned_launch_is_an_offender(tmp_path):
    # A record may keep a version, but a launch inside it still has to name
    # one: the record is not an exemption for the instruction beside it.
    path = tmp_path / "README.md"
    path.write_text(
        "**1.16.2** (2026-10-21):\n\n- Run `uvx kinocut doctor` to check the install.\n",
        encoding="utf-8",
    )
    assert _offenders(path, Path("README.md"))


def test_a_dated_line_keeps_its_own_version(tmp_path):
    # A current file may record what was true on a day it names.
    path = tmp_path / "README.md"
    path.write_text(
        "Published 2026-10-21: 203 MCP tools; `mcp-video==1.6.17` installs `kinocut==1.16.2`.\n",
        encoding="utf-8",
    )
    assert not _offenders(path, Path("README.md"))


@pytest.mark.parametrize("path", _current_files(), ids=lambda p: str(p.relative_to(ROOT)))
def test_current_install_instructions_pin_the_released_version(path):
    offenders = _offenders(path, path.relative_to(ROOT))
    assert not offenders, "current install instructions must pin the released version:\n" + "\n".join(offenders)


def test_the_sweep_covers_the_launch_grammars_it_claims_to_cover():
    # A guard that only knows about pip is not the guard this file promises.
    text = " ".join(grammar.pattern for _distribution, grammar in INSTALL_GRAMMARS)
    for grammar in ("pip", "pipx", "uvx", "--from", "--with", "npm"):
        assert grammar in text
    # The shim is launched through the same grammars, so it needs its own
    # set of patterns — not only an entry in the pin table.
    assert "mcp-video" in {distribution for distribution, _grammar in INSTALL_GRAMMARS}
    shim = " ".join(pattern.pattern for distribution, pattern in INSTALL_GRAMMARS if distribution == "mcp-video")
    for grammar in ("pip", "pipx", "uvx", "--from", "--with"):
        assert grammar in shim


def test_a_dated_record_keeps_its_own_history():
    # A file named for a day is a record of that day; a directory named
    # ``status`` says nothing — a runbook and a release note live in the
    # same place, so the classifier reads the name, not the folder.
    assert _is_dated(Path("docs/notes/2024-01-01-notes.md")) is True
    assert _is_dated(Path("docs/status/OLD.md")) is False
    # A verification record keeps the version it observed.
    assert _is_dated(Path("plugins/kinocut/t3-code/VERIFICATION.md")) is True
    # A directory named for a day holds that day's records, exactly as a
    # file named for a day does.
    assert _is_dated(Path("docs/handoffs/2026-08-07/kinocut-month-stop-session-closeout.md")) is True
    assert _is_dated(Path("docs/handoffs/RUNBOOK.md")) is False


def test_an_obsolete_release_record_keeps_its_own_version(tmp_path):
    # A release section's commands are that release's commands: the record
    # keeps the version that was true then.
    path = tmp_path / "README.md"
    path.write_text("**1.15.2** (2026-09-01):\n\npip install kinocut==1.15.2\n", encoding="utf-8")
    assert not _offenders(path, Path("README.md"))


def test_a_current_runbook_is_not_a_record(tmp_path):
    # A runbook under docs/status is a current surface: an unpinned launch
    # in it is an instruction a reader can copy. The directory name does
    # not make it a record.
    runbook = tmp_path / "RUNBOOK.md"
    runbook.write_text("pip install kinocut\n", encoding="utf-8")
    offenders = _offenders(runbook, Path("docs/status/RUNBOOK.md"))
    assert offenders and "RUNBOOK.md:1" in offenders[0]
    assert _is_dated(Path("docs/status/RUNBOOK.md")) is False


def test_a_current_command_under_an_old_heading_is_an_offender(tmp_path):
    # An old release heading does not shelter a current launch: a command
    # that names no version under it is still an instruction.
    page = tmp_path / "PAGE.md"
    page.write_text("## 1.15.2\n\npip install kinocut\n", encoding="utf-8")
    offenders = _offenders(page, Path("docs/PAGE.md"))
    assert offenders and "PAGE.md:3" in offenders[0]


@pytest.mark.parametrize(
    "line",
    [
        "pip install kinocut",
        "pip install kinocut==1.15.2",
        'pip install "kinocut[image]==1.15.2"',
        "uvx kinocut==1.15.2",
        "uvx --from kinocut==1.15.2 kino",
        '"args": ["--from", "kinocut==1.15.2", "kino"]',
        "npm install kinocut@1.15.2",
        "pip install -U mcp-video==1.6.17",
        # The shim is launched through the same grammars as the package, and
        # every one of them must catch a wrong or missing release.
        "pipx run mcp-video",
        "pipx run mcp-video==1.6.17",
        "uvx mcp-video",
        "uvx mcp-video==1.6.17",
        "uvx --from mcp-video mcp-video doctor --json",
        "uv run --no-project --with mcp-video python workflow.py",
        '"args": ["--from", "mcp-video==1.6.17", "mcp-video"]',
        '"args": ["--with", "mcp-video==1.6.17"]',
        # A statement names the release too, with no install verb in front
        # of it. A cutover left each of these on an outgoing release.
        '/path/to/environment/bin/python -c \'import importlib.metadata as m, kinocut, mcp_video; assert m.version("kinocut") == kinocut.__version__ == "1.15.2"\'',
        'import importlib.metadata as m; assert m.version("mcp-video") == "1.6.17"',
        "(PyPI: kinocut 1.15.2) is the registry entry this page describes.",
        "2.2.2 is published (published 2026-12-10); read the CHANGELOG before restarting a consumer.",
        "All configurations below launch the published **2.2.0** local stdio MCP server.",
        "Install from PyPI: the published `2.2.0` package includes the optional object-matte extra.",
        "# Fleet upgrade to Kinocut 2.2.2",
    ],
)
def test_a_wrong_or_missing_release_is_an_offender(tmp_path, line):
    # Pinned is not the same as correct: the sweep compares with the release.
    current = tmp_path / "docs" / "NEW.md"
    current.parent.mkdir(parents=True, exist_ok=True)
    current.write_text(line + "\n", encoding="utf-8")
    assert _offenders(current, Path("docs/NEW.md"))


@pytest.mark.parametrize(
    "line",
    [
        f"pip install kinocut=={EXPECTED_PINS['kinocut']}",
        f'pip install "kinocut[image]=={EXPECTED_PINS["kinocut"]}"',
        f"uvx kinocut=={EXPECTED_PINS['kinocut']}",
        f"uvx --from kinocut=={EXPECTED_PINS['kinocut']} kino",
        f'"args": ["--from", "kinocut=={EXPECTED_PINS["kinocut"]}", "kino"]',
        f"npm install kinocut@{EXPECTED_PINS['kinocut']}",
        f"pip install -U mcp-video=={EXPECTED_PINS['mcp-video']}",
        # The shim's launch forms, pinned to the release it ships.
        f"pipx run mcp-video=={EXPECTED_PINS['mcp-video']}",
        f"uvx mcp-video=={EXPECTED_PINS['mcp-video']}",
        f"uvx --from mcp-video=={EXPECTED_PINS['mcp-video']} mcp-video doctor --json",
        f"uv run --no-project --with mcp-video=={EXPECTED_PINS['mcp-video']} python workflow.py",
        f'"args": ["--from", "mcp-video=={EXPECTED_PINS["mcp-video"]}", "mcp-video"]',
        f'"args": ["--with", "mcp-video=={EXPECTED_PINS["mcp-video"]}"]',
        # The same statements, naming the release.
        f'/path/to/environment/bin/python -c \'import importlib.metadata as m, kinocut, mcp_video; assert m.version("kinocut") == kinocut.__version__ == "{EXPECTED_PINS["kinocut"]}"\'',
        f'import importlib.metadata as m; assert m.version("mcp-video") == "{EXPECTED_PINS["mcp-video"]}"',
        f"(PyPI: kinocut {EXPECTED_PINS['kinocut']}) is the registry entry this page describes.",
        f"{EXPECTED_PINS['kinocut']} is published (published 2026-12-29).",
        f"All configurations below launch the published **{EXPECTED_PINS['kinocut']}** local stdio MCP server.",
        f"Install from PyPI: the published `{EXPECTED_PINS['kinocut']}` package includes the optional object-matte extra.",
        f"# Fleet upgrade to Kinocut {EXPECTED_PINS['kinocut']}",
    ],
)
def test_the_current_release_is_not_an_offender(tmp_path, line):
    current = tmp_path / "docs" / "NEW.md"
    current.parent.mkdir(parents=True, exist_ok=True)
    current.write_text(line + "\n", encoding="utf-8")
    assert not _offenders(current, Path("docs/NEW.md"))


def test_a_proof_record_is_historical_not_a_current_surface():
    # A dated proof is history: it keeps the version that was true then.
    # Leaving it in the current scan with an invisible grammar is what the
    # reviewer found, so the classification is asserted rather than assumed.
    assert _is_dated(Path("docs/proofs/2026-06-03-fresh-install-confidence-baseline.md")) is True
    assert Path("docs/proofs/2026-06-03-fresh-install-confidence-baseline.md") not in _current_files()
    # A day's handoff records what that day published. Left in the scan, it
    # reads as a stale publication statement.
    handoff = Path("docs/handoffs/2026-08-07/kinocut-month-stop-session-closeout.md")
    assert _is_dated(handoff) is True and handoff not in _current_files()
