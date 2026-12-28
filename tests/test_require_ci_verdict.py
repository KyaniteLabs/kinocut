"""A release is published only from a commit whose newest CI run concluded success."""

import importlib.util
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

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
        # A newer run still waiting or running supersedes an older pass: its
        # conclusion is not known yet, so there is no verdict to publish on.
        ([_run(4, "success"), _run(5, None, status="in_progress")], "is still in_progress"),
        ([_run(4, "success"), _run(5, None, status="queued")], "is still queued"),
    ],
    ids=[
        "absent",
        "in-progress",
        "cancelled",
        "failed",
        "no-conclusion",
        "newer-failure-wins",
        "newer-in-progress-wins",
        "newer-queued-wins",
    ],
)
def test_anything_but_a_newest_passing_run_refuses(capsys, runs, expected):
    assert _decide_ci(runs) == 1
    assert expected in capsys.readouterr().err


def test_an_older_success_is_accepted_only_when_it_is_the_newest(capsys):
    # The verdict comes from the newest run whatever its state: a newer queued
    # run makes the older pass "no verdict yet", while an older queued run is
    # stale evidence that a newer completed pass already outranks.
    assert _decide_ci([_run(4, "success"), _run(5, None, status="queued")]) == 1
    assert "is still queued" in capsys.readouterr().err
    assert _decide_ci([_run(4, None, status="queued"), _run(5, "success")]) == 0
    assert "Passed: ci.yml run 5 passed" in capsys.readouterr().err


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


BINDING_SCRIPT = ROOT / ".github" / "scripts" / "verify_release_binding.py"
CHECKED_OUT_SHA = "ref: ${{ needs.surface-audit.outputs.release_sha }}"


def _publish_jobs():
    """Map each publish.yml job name to its section text."""
    body = (ROOT / ".github" / "workflows" / "publish.yml").read_text().split("\njobs:\n", 1)[1]
    starts = list(re.finditer(r"(?m)^  ([a-z-]+):\n", body))
    return {
        match.group(1): body[match.start() : (starts[index + 1].start() if index + 1 < len(starts) else len(body))]
        for index, match in enumerate(starts)
    }


def test_every_publishing_job_checks_out_the_audited_commit():
    """The audit names the SHA once; every later job checks out that exact commit."""
    jobs = _publish_jobs()
    downstream = (
        "build",
        "publish",
        "publish-npm",
        "publish-npm-recovery",
        "publish-ghcr",
        "publish-ghcr-recovery",
        "publish-mcp-registry",
    )
    missing = [name for name in downstream if CHECKED_OUT_SHA not in jobs[name]]
    assert missing == []


def test_every_release_path_job_refuses_a_moved_tag_before_it_builds_or_uploads():
    jobs = _publish_jobs()
    work_markers = {
        "build": ("-m build", "upload-artifact"),
        "publish": ("download-artifact",),
        "publish-npm": ("download-artifact", "npm publish"),
        "publish-ghcr": ("build-push-action",),
        "publish-mcp-registry": ("mcp-publisher",),
    }
    for name, markers in work_markers.items():
        section = jobs[name]
        assert "verify_release_binding.py --tag" in section, (
            f"{name} never checks the tag still names the audited commit"
        )
        verify = section.index("verify_release_binding.py")
        for marker in markers:
            assert verify < section.index(marker), f"{name} must refuse a moved tag before it reaches {marker}"


def test_every_publish_job_rechecks_binding_and_verdict_immediately_before_upload():
    """The early checks save a build, but the tag and the CI verdict can move
    while artifacts download, the npm client installs or the multi-arch image
    builds: both must be re-read seconds before anything leaves the runner."""
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "publish.yml").read_text())
    uploads = {
        "publish": lambda step: "gh-action-pypi-publish" in str(step.get("uses", "")),
        "publish-npm": lambda step: "npm publish" in str(step.get("run", "")),
        "publish-npm-recovery": lambda step: "npm publish" in str(step.get("run", "")),
        "publish-ghcr": lambda step: "build-push-action" in str(step.get("uses", "")),
        "publish-ghcr-recovery": lambda step: "build-push-action" in str(step.get("uses", "")),
        "publish-mcp-registry": lambda step: step.get("name") == "Publish server metadata",
    }
    for name, is_upload in uploads.items():
        job = workflow["jobs"][name]
        steps = job["steps"]
        marks = [index for index, step in enumerate(steps) if is_upload(step)]
        assert marks, f"{name} has no publication step"
        upload = marks[0]
        binding_run = str(steps[upload - 1].get("run", ""))
        assert "verify_release_binding.py --tag" in binding_run, (
            f"{name} must end on the tag binding check, not on {steps[upload - 1].get('name')}"
        )
        verdict_steps = [
            step for step in steps[upload - 2 : upload] if "require_ci_verdict.py" in str(step.get("run", ""))
        ]
        assert verdict_steps, f"{name} must re-read the CI verdict right before the upload"
        verdict_run = str(verdict_steps[0].get("run", ""))
        assert "--workflow ci.yml --workflow mcpb.yml" in verdict_run, f"{name} re-checks the wrong workflows"
        assert verdict_steps[0].get("env", {}).get("RELEASE_SHA") == "${{ needs.surface-audit.outputs.release_sha }}", (
            f"{name} must re-check the verdict of the audited commit"
        )
        assert job.get("permissions", {}).get("actions") == "read", f"{name} needs actions: read to list CI runs"


def test_no_publication_job_re_resolves_the_mutable_tag_as_its_checkout_ref():
    """Only the audit resolves the tag once; every other checkout is pinned."""
    jobs = _publish_jobs()
    downstream = (
        "build",
        "publish",
        "publish-npm",
        "publish-npm-recovery",
        "publish-ghcr",
        "publish-ghcr-recovery",
        "publish-mcp-registry",
    )
    assert all(CHECKED_OUT_SHA in jobs[name] for name in downstream)
    for name in downstream:
        assert "ref: ${{ github.event.release.tag_name" not in jobs[name], f"{name} re-resolves the mutable tag"
        assert "ref: ${{ inputs.release_tag }}" not in jobs[name], f"{name} re-resolves the mutable tag"
    text = (ROOT / ".github" / "workflows" / "publish.yml").read_text()
    assert text.count(CHECKED_OUT_SHA) == 7, "every downstream job must name the audited commit"


def test_manual_recovery_runs_the_same_verdict_audit():
    """Hand-run recovery goes through the same verdict check as a release."""
    jobs = _publish_jobs()
    audit = jobs["surface-audit"]
    assert re.search(r"(?m)^    if:", audit) is None, "the audit must run for releases and for hand-run recovery"
    assert "require_ci_verdict.py" in audit and "release_sha:" in audit
    for name in ("publish-npm-recovery", "publish-ghcr-recovery"):
        assert re.search(r"(?m)^    needs: surface-audit$", jobs[name]), f"{name} escapes the release audit"
    registry = jobs["publish-mcp-registry"]
    assert "needs.surface-audit.result == 'success'" in registry


def _git(*arguments, cwd):
    return subprocess.run(["git", *arguments], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def test_a_tag_moved_after_the_audit_refuses(tmp_path):
    """The binding check fails closed once the tag no longer names the audited commit."""
    _git("init", "-q", "--initial-branch", "main", cwd=tmp_path)
    _git("config", "user.email", "audit@example.invalid", cwd=tmp_path)
    _git("config", "user.name", "audit", cwd=tmp_path)
    (tmp_path / "release.txt").write_text("audited\n")
    _git("add", "release.txt", cwd=tmp_path)
    _git("commit", "-q", "-m", "audited", cwd=tmp_path)
    audited = _git("rev-parse", "HEAD", cwd=tmp_path)
    _git("tag", "v9.9.9", cwd=tmp_path)
    origin = tmp_path / "origin.git"
    _git("init", "-q", "--bare", "--initial-branch", "main", str(origin), cwd=tmp_path)
    _git("remote", "add", "origin", str(origin), cwd=tmp_path)
    _git("push", "-q", "origin", "HEAD", "v9.9.9", cwd=tmp_path)

    def binding(*arguments):
        return subprocess.run(
            [sys.executable, str(BINDING_SCRIPT), *arguments],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
        )

    assert binding("--tag", "v9.9.9", "--sha", audited).returncode == 0

    (tmp_path / "release.txt").write_text("moved\n")
    _git("commit", "-qam", "moved", cwd=tmp_path)
    moved = _git("rev-parse", "HEAD", cwd=tmp_path)
    _git("tag", "-f", "v9.9.9", cwd=tmp_path)
    _git("checkout", "-q", audited, cwd=tmp_path)  # later jobs still hold the audited checkout

    refused = binding("--tag", "v9.9.9", "--sha", audited)
    assert refused.returncode == 1
    assert "now points at" in refused.stderr and moved in refused.stderr
    assert binding("--tag", "v0.0.0", "--sha", audited).returncode == 1  # a vanished tag refuses too


def test_a_tag_moved_on_the_remote_after_the_checkout_refuses(tmp_path):
    """A pinned checkout holds a stale snapshot of the refs: the binding must
    resolve the tag against origin, which can move any time after the clone."""
    origin = tmp_path / "origin.git"
    _git("init", "-q", "--bare", "--initial-branch", "main", str(origin), cwd=tmp_path)
    work = tmp_path / "work"
    _git("clone", "-q", str(origin), str(work), cwd=tmp_path)
    _git("config", "user.email", "audit@example.invalid", cwd=work)
    _git("config", "user.name", "audit", cwd=work)
    _git("config", "commit.gpgSign", "false", cwd=work)
    _git("config", "tag.gpgSign", "false", cwd=work)
    (work / "release.txt").write_text("audited\n")
    _git("add", "release.txt", cwd=work)
    _git("commit", "-q", "-m", "audited", cwd=work)
    audited = _git("rev-parse", "HEAD", cwd=work)
    _git("tag", "-a", "v9.9.9", "-m", "release", cwd=work)
    _git("push", "-q", "origin", "main", "v9.9.9", cwd=work)

    checkout = tmp_path / "checkout"
    _git("clone", "-q", str(origin), str(checkout), cwd=tmp_path)
    _git("checkout", "-q", audited, cwd=checkout)  # the publish job pins the audited SHA

    def binding(*arguments):
        return subprocess.run(
            [sys.executable, str(BINDING_SCRIPT), *arguments],
            cwd=checkout,
            capture_output=True,
            text=True,
            check=False,
        )

    assert binding("--tag", "v9.9.9", "--sha", audited).returncode == 0

    # The annotated tag moves on the remote after the checkout exists.
    _git("commit", "--allow-empty", "-q", "-m", "moved", cwd=work)
    moved = _git("rev-parse", "HEAD", cwd=work)
    _git("tag", "-f", "-a", "v9.9.9", "-m", "moved", cwd=work)
    _git("push", "-qf", "origin", "v9.9.9", cwd=work)

    refused = binding("--tag", "v9.9.9", "--sha", audited)
    assert refused.returncode == 1
    assert "remote tag" in refused.stderr and moved in refused.stderr
    assert refused.stderr.strip().count("\n") == 0, "the failure must be one line"
