"""A release is published only from a commit whose newest completed CI runs passed."""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / ".github" / "scripts" / "require_ci_verdict.py"
SPEC = importlib.util.spec_from_file_location("require_ci_verdict", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

REPO = "KyaniteLabs/kinocut"
SHA = "a" * 40
OTHER = "b" * 40


def _run(number, conclusion, sha=SHA, status="completed", attempt=1):
    return {
        "id": number,
        "run_number": number,
        "run_attempt": attempt,
        "head_sha": sha,
        "status": status,
        "conclusion": conclusion,
    }


def _fetch(runs):
    """One workflow's answer per workflow file name; every workflow not named has a passing run."""
    table = {"ci.yml": [_run(5, "success")], "mcpb.yml": [_run(9, "success")]} | runs

    def fetch(path):
        workflow = path.split("/actions/workflows/")[1].split("/runs")[0]
        assert f"head_sha={SHA}" in path, "the verdict must be about the exact commit"
        return {"workflow_runs": table[workflow]}

    return fetch


def _decide_ci(runs):
    return MODULE.main(["--repository", REPO, "--sha", SHA, "--workflow", "ci.yml"], fetch=_fetch({"ci.yml": runs}))


def test_a_commit_whose_newest_runs_passed_is_accepted():
    assert (
        MODULE.main(
            ["--repository", REPO, "--sha", SHA, "--workflow", "ci.yml", "--workflow", "mcpb.yml"], fetch=_fetch({})
        )
        == 0
    )


def test_a_run_for_another_commit_does_not_count(capsys):
    assert _decide_ci([_run(5, "success", sha=OTHER)]) == 1
    assert "no ci.yml run is recorded" in capsys.readouterr().err


@pytest.mark.parametrize(
    "runs,expected",
    [
        ([], "no ci.yml run is recorded"),
        ([_run(5, "success", status="in_progress")], "is still in_progress"),
        ([_run(5, "cancelled")], "concluded cancelled"),
        ([_run(5, "failure")], "concluded failure"),
        ([_run(5, None)], "concluded None"),
        # An older pass never outranks a newer failure of the same commit.
        ([_run(4, "success"), _run(5, "failure")], "concluded failure"),
    ],
    ids=["absent", "in-progress", "cancelled", "failed", "no-conclusion", "newer-failure-wins"],
)
def test_anything_but_a_newest_passing_run_refuses(capsys, runs, expected):
    assert _decide_ci(runs) == 1
    assert expected in capsys.readouterr().err


def test_the_newest_re_run_attempt_is_the_evidence(capsys):
    assert _decide_ci([_run(5, "failure"), _run(5, "success", attempt=2)]) == 0
    assert "Passed: ci.yml run 5 passed" in capsys.readouterr().err
    assert _decide_ci([_run(5, "success"), _run(5, "failure", attempt=2)]) == 1


def test_an_unreadable_answer_refuses(capsys):
    def fetch(path):
        raise OSError("api unreachable")

    assert MODULE.main(["--repository", REPO, "--sha", SHA, "--workflow", "ci.yml"], fetch=fetch) == 1
    assert "could not read the ci.yml runs" in capsys.readouterr().err


def test_the_publish_workflow_asks_for_the_verdict_on_the_tagged_commit():
    """The check is only worth having where the release is first accepted: before anything is built."""
    text = (ROOT / ".github" / "workflows" / "publish.yml").read_text()
    first_job = text.split("\n  build:")[0]
    assert "python .github/scripts/require_ci_verdict.py" in first_job
    assert '--sha "$commit"' in first_job and "--workflow ci.yml --workflow mcpb.yml" in first_job
    assert 'git rev-parse "${RELEASE_TAG}^{commit}"' in first_job
    assert "actions: read" in first_job, "listing workflow runs needs the actions read permission"


def test_non_https_api_urls_are_refused():
    with pytest.raises(ValueError, match="non-HTTPS"):
        MODULE._fetch_with("http://api.github.com", "token")
