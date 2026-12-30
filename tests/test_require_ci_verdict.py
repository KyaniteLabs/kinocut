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


def _ci_jobs(skip: set[str] | None = None):
    skip = skip or set()
    return [
        {
            "name": name,
            "status": "completed",
            "conclusion": "skipped" if name in skip else "success",
        }
        for name in MODULE.REQUIRED_CI_JOBS
    ]


def _fetch(runs, *, jobs=None, pulls=None, trees=None, pr_runs=None, pr_jobs=None):
    """One workflow's answer per workflow file name; every workflow not named has a passing run."""
    table = {"ci.yml": [_run(5, "success")], "mcpb.yml": [_run(9, "success")]} | runs
    jobs_by_run = {5: _ci_jobs()} | (jobs or {})
    if pr_jobs:
        jobs_by_run.update(pr_jobs)

    def fetch(path):
        if "/actions/runs/" in path and "/jobs?" in path:
            run_id = int(path.split("/actions/runs/")[1].split("/jobs")[0])
            return {"jobs": jobs_by_run.get(run_id, [])}
        if path.endswith("/pulls"):
            return pulls if pulls is not None else []
        if "/git/commits/" in path:
            sha_key = path.rsplit("/", 1)[1]
            return {"tree": {"sha": (trees or {}).get(sha_key, "t1")}}
        workflow = path.split("/actions/workflows/")[1].split("/runs")[0]
        if "event=pull_request" in path:
            return {"workflow_runs": pr_runs if pr_runs is not None else []}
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
        MODULE.fetch_with("http://api.github.com", "token")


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
        "publish-distribution-assets",
    )
    missing = [name for name in downstream if CHECKED_OUT_SHA not in jobs[name]]
    assert missing == []


def test_every_release_path_job_refuses_a_moved_tag_before_it_builds_or_uploads():
    jobs = _publish_jobs()
    work_markers = {
        "build": ("-m build", "upload-artifact"),
        "publish": ("download-artifact",),
        "publish-npm": ("download-artifact", "npm publish"),
        "publish-ghcr": ("build-push-action", "skopeo copy"),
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
    while artifacts download, clients install, registries are asked or the
    multi-arch image builds: both must be re-read seconds before anything
    leaves the runner, with nothing slower than the guards in between.

    Every upload gets its own pair: the fifth audit found both image tags sent
    behind one pair, so a tag that moved during the first upload still reached
    ``latest``. A step may upload once, so no later upload can hide in a loop.
    """
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "publish.yml").read_text())
    uploads = {
        "publish": lambda step: "gh-action-pypi-publish" in str(step.get("uses", "")),
        "publish-npm": lambda step: "npm publish" in str(step.get("run", "")),
        "publish-npm-recovery": lambda step: "npm publish" in str(step.get("run", "")),
        # The image is built to an archive first; only these steps send it out.
        "publish-ghcr": lambda step: "skopeo copy" in str(step.get("run", "")),
        "publish-ghcr-recovery": lambda step: "skopeo copy" in str(step.get("run", "")),
    }
    for name, is_upload in uploads.items():
        job = workflow["jobs"][name]
        steps = job["steps"]
        marks = [index for index, step in enumerate(steps) if is_upload(step)]
        assert marks, f"{name} has no publication step"
        for upload in marks:
            run = str(steps[upload].get("run", ""))
            if "uses" not in steps[upload]:
                lines = run.splitlines()
                assert sum(is_upload({"run": line}) for line in lines) == 1, (
                    f"{name} uploads once per step; a loop puts its later uploads behind one pair of checks"
                )
                assert not any(re.match(r"\s*(for|while|until)\s", line) for line in lines), (
                    f"{name} must not upload from a loop"
                )
            binding_run = str(steps[upload - 1].get("run", ""))
            assert "verify_release_binding.py --tag" in binding_run, (
                f"{name} must end on the tag binding check, not on {steps[upload - 1].get('name')}"
            )
            verdict_steps = [
                step
                for step in steps[upload - 2 : upload]
                if "require_ci_verdict.py" in str(step.get("run", ""))
                or str(step.get("uses", "")) == "./.github/actions/require-ci-verdict"
            ]
            assert verdict_steps, f"{name} must re-read the CI verdict right before each upload"
            verdict_step = verdict_steps[0]
            if str(verdict_step.get("uses", "")) == "./.github/actions/require-ci-verdict":
                step_with = verdict_step.get("with", {})
                assert step_with.get("sha") == "${{ needs.surface-audit.outputs.release_sha }}", (
                    f"{name} must re-check the verdict of the audited commit"
                )
                assert step_with.get("workflows", "ci.yml mcpb.yml") == "ci.yml mcpb.yml", (
                    f"{name} re-checks the wrong workflows"
                )
            else:
                verdict_run = str(verdict_step.get("run", ""))
                assert "--workflow ci.yml --workflow mcpb.yml" in verdict_run, f"{name} re-checks the wrong workflows"
                assert (
                    verdict_step.get("env", {}).get("RELEASE_SHA") == "${{ needs.surface-audit.outputs.release_sha }}"
                ), f"{name} must re-check the verdict of the audited commit"
        assert job.get("permissions", {}).get("actions") == "read", f"{name} needs actions: read to list CI runs"
        upload = marks[0]
        if name.startswith("publish-ghcr"):
            builds = [index for index, step in enumerate(steps) if "build-push-action" in str(step.get("uses", ""))]
            assert builds and max(builds) < upload - 2, f"{name} must build the image before the guards"
            assert all(
                "push" not in step.get("with", {}) for step in steps if "build-push-action" in str(step.get("uses", ""))
            )
        if "npm" in name:
            lookups = [index for index, step in enumerate(steps) if "npm view" in str(step.get("run", ""))]
            assert lookups and max(lookups) < upload - 2, f"{name} must ask the registry before the guards"
    # The release job sends the image under two tags; each is its own upload.
    release = workflow["jobs"]["publish-ghcr"]["steps"]
    pushed = [
        line.strip() for step in release for line in str(step.get("run", "")).splitlines() if "skopeo copy" in line
    ]
    assert [command.rsplit(":", 1)[1].rstrip('"') for command in pushed] == ["${VERSION}", "latest"], (
        "the release job pushes the version tag and then latest, once each"
    )

    # The registry publishes twice from one step, with a login between: each upload runs its own guards.
    job = workflow["jobs"]["publish-mcp-registry"]
    publishing = [step for step in job["steps"] if step.get("name") == "Publish server metadata"]
    assert len(publishing) == 1
    step = publishing[0]
    lines = [line.strip() for line in str(step.get("run", "")).splitlines()]
    uploads = [index for index, line in enumerate(lines) if "./mcp-publisher publish " in line]
    assert len(uploads) == 1, "both publications must go through one guarded function"
    upload = uploads[0]
    assert "verify_release_binding.py --tag" in lines[upload - 1], "the registry must end on the tag binding check"
    assert "require_ci_verdict.py" in lines[upload - 2], (
        "the registry must re-read the CI verdict right before the upload"
    )
    assert "--workflow ci.yml --workflow mcpb.yml" in lines[upload - 2], "the registry re-checks the wrong workflows"
    assert sum(line.startswith("publish_if_new ") for line in lines) == 2, (
        "two publications run through the guarded function"
    )
    env = step.get("env", {})
    assert env.get("RELEASE_SHA") == "${{ needs.surface-audit.outputs.release_sha }}"
    assert env.get("GITHUB_TOKEN") == "${{ github.token }}"
    assert env.get("RELEASE_TAG") == "${{ github.event.release.tag_name || inputs.release_tag }}"
    assert job.get("permissions", {}).get("actions") == "read", "the registry needs actions: read to list CI runs"


def _image_path(steps):
    """The build inputs and the push steps of an image publication job."""
    builds = [step["with"] for step in steps if "build-push-action" in str(step.get("uses", ""))]
    pushes = [step for step in steps if "skopeo copy" in str(step.get("run", ""))]
    return builds, pushes


def _skopeo_lines(step):
    return [line.strip() for line in step["run"].splitlines() if "skopeo copy" in line]


def _as_release_command(step):
    """A rehearsal push step as the release job would state it.

    The rehearsal reaches a plain-HTTP registry on its own runner, so that one flag and the
    registry's name are its own; everything else must be publish.yml's command.
    """
    return (
        step["run"]
        .replace("--dest-tls-verify=false ", "")
        .replace("localhost:5000/kinocut", "ghcr.io/kyanitelabs/kinocut")
    )


def test_the_image_publication_is_rehearsed_with_the_same_build_and_push():
    """publish-rehearsal.yml runs publish.yml's image path against a registry on
    the runner. A rehearsal that builds or pushes differently proves nothing."""
    publish = yaml.safe_load((ROOT / ".github" / "workflows" / "publish.yml").read_text())
    rehearsal_text = (ROOT / ".github" / "workflows" / "publish-rehearsal.yml").read_text()
    rehearsal = yaml.safe_load(rehearsal_text)["jobs"]["image"]
    build, push = _image_path(rehearsal["steps"])
    assert len(build) == 1 and len(push) == 2, (
        "the rehearsal builds once and pushes once per tag, as the release job does"
    )
    release_build, release_push = _image_path(publish["jobs"]["publish-ghcr"]["steps"])
    assert release_build == build, "the release job and the rehearsal build the image differently"
    assert len(release_push) == 2, "the release job pushes the version tag and latest, once each"
    assert [step["run"] for step in release_push] == [_as_release_command(step) for step in push], (
        "the release job and the rehearsal push with different scripts"
    )
    recovery_push = _image_path(publish["jobs"]["publish-ghcr-recovery"]["steps"])[1]
    assert len(recovery_push) == 1, "the recovery job pushes the version tag only"
    rehearsal_command = _skopeo_lines({"run": _as_release_command(push[0])})[0]
    recovery_command = _skopeo_lines(recovery_push[0])[0]
    assert recovery_command == rehearsal_command, "the recovery job pushes with a different command"
    for path in (
        ".github/workflows/publish.yml",
        "Dockerfile",
        ".dockerignore",
        ".github/workflows/publish-rehearsal.yml",
    ):
        assert path in rehearsal_text, f"a change to {path} must run the rehearsal"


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
        "publish-distribution-assets",
    )
    assert all(CHECKED_OUT_SHA in jobs[name] for name in downstream)
    for name in downstream:
        assert "ref: ${{ github.event.release.tag_name" not in jobs[name], f"{name} re-resolves the mutable tag"
        assert "ref: ${{ inputs.release_tag }}" not in jobs[name], f"{name} re-resolves the mutable tag"
    text = (ROOT / ".github" / "workflows" / "publish.yml").read_text()
    assert text.count(CHECKED_OUT_SHA) == 8, "every downstream job must name the audited commit"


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


def test_ci_run_that_skipped_required_jobs_without_pr_trace_refuses(capsys):
    rc = MODULE.main(
        ["--repository", REPO, "--sha", SHA, "--workflow", "ci.yml"],
        fetch=_fetch({}, jobs={5: _ci_jobs(skip={"Test shard 1/2 (Python 3.14)"})}),
    )
    assert rc == 1
    assert "skipped required jobs" in capsys.readouterr().err


def test_ci_push_run_skipped_shards_accepted_when_owning_pr_ran_all_jobs(capsys):
    pr_head = "c" * 40
    pulls = [
        {
            "number": 42,
            "merged_at": "2026-12-29T00:00:00Z",
            "merge_commit_sha": SHA,
            "base": {"ref": "master"},
            "head": {"sha": pr_head},
        }
    ]
    pr_runs = [{**_run(99, "success", sha=pr_head), "event": "pull_request"}]
    rc = MODULE.main(
        ["--repository", REPO, "--sha", SHA, "--workflow", "ci.yml"],
        fetch=_fetch(
            {},
            jobs={5: _ci_jobs(skip={"Test shard 1/2 (Python 3.14)", "Test shard 2/2 (Python 3.14)"})},
            pulls=pulls,
            trees={SHA: "same-tree", pr_head: "same-tree"},
            pr_runs=pr_runs,
            pr_jobs={99: _ci_jobs()},
        ),
    )
    assert rc == 0
    assert "traced to PR #42 run 99" in capsys.readouterr().err


def test_publish_workflow_passes_github_token_to_post_publish_claims_and_fails_closed_on_ghcr():
    jobs = _publish_jobs()
    registry_job = jobs["publish-mcp-registry"]
    assert "Verify prospective public claims after publication" in registry_job
    verify_block = registry_job.split("Verify prospective public claims after publication", 1)[1]
    assert "GITHUB_TOKEN: ${{ github.token }}" in verify_block
    assert "refusing to publish MCP Registry entry without verified OCI image" in registry_job
    assert "server-no-oci.json" not in registry_job
