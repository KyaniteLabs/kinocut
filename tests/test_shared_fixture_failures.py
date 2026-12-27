"""A shared media fixture FFmpeg could not build fails the run instead of skipping it."""

import sys
from pathlib import Path

import pytest

from tests.conftest import _build_shared_media


def test_a_failed_encode_fails_and_quotes_the_encoder(tmp_path_factory):
    with pytest.raises(
        pytest.fail.Exception, match=r"could not generate the shared fixture unbuildable\.mp4"
    ) as failed:
        _build_shared_media(
            tmp_path_factory,
            "unbuildable.mp4",
            [sys.executable, "-c", "import sys; sys.stderr.write('encoder unavailable'); sys.exit(3)"],
        )
    assert "encoder unavailable" in str(failed.value)


def test_an_encode_that_reports_success_but_writes_nothing_fails(tmp_path_factory):
    with pytest.raises(pytest.fail.Exception, match=r"produced no shared fixture empty\.mp4"):
        _build_shared_media(tmp_path_factory, "empty.mp4", [sys.executable, "-c", "pass"])


def test_a_well_built_fixture_is_shared_and_no_partial_file_remains(tmp_path_factory):
    built = _build_shared_media(
        tmp_path_factory,
        "well-built.mp4",
        [sys.executable, "-c", "import sys; open(sys.argv[1], 'wb').write(b'fixture bytes')"],
    )
    assert Path(built).read_bytes() == b"fixture bytes"
    # The second caller gets the same file without building again.
    assert (
        _build_shared_media(tmp_path_factory, "well-built.mp4", [sys.executable, "-c", "raise SystemExit(9)"]) == built
    )
    leftovers = [p.name for p in Path(built).parent.glob("*well-built*") if not p.name.startswith(".")]
    assert leftovers == ["well-built.mp4"], "no partial encode is left behind"
