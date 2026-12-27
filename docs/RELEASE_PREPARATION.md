# Release preparation — prepared vs production-accepted

**Status: PREPARED.** Nothing in this change was published, tagged, released or
submitted to a marketplace. The "2.1" wording on the originating card is
retired (Product, 2026-11-27): 2.1.0 and 2.2.0 already shipped, and a fixed
number on a page like this is the drift class the page exists to catch. Read
`<new>` as the release being cut and `<old>` as the one PyPI serves today.

**Authority:** [`public_claims.json`](public_claims.json) ·
[`RELEASE_RITUAL.md`](RELEASE_RITUAL.md) ·
[`.github/workflows/publish.yml`](../.github/workflows/publish.yml) ·
[`scripts/check_version_drift.py`](../scripts/check_version_drift.py)

## Why the gate exists (measured)

Every Kinocut release tag from v2.0.0 to v2.2.0 was cut from a tree whose
packaged-source remediation hints still named the *previous* release, because
the pin sweep ran after the tag. The published 2.2.0 wheel tells a user who is
missing an extra to install the previous release: its object-matte
remediation hint is pinned at 2.0.1.

| Tagged tree | `pyproject.toml` | `kinocut[...]==` pins inside `kinocut/` | Published wheel |
| --- | --- | --- | --- |
| v2.0.0 | 2.0.0 | 50 × `==1.16.5` | not re-measured |
| v2.0.1 | 2.0.1 | 50 × `==2.0.0` | not re-measured |
| v2.1.0 | 2.1.0 | 4 × `==2.0.1` | not re-measured |
| v2.2.0 | 2.2.0 | 4 × `==2.0.1` | 4 × `==2.0.1` (object-matte hint) |

Measured 2026-12-02: `git grep` over each tag's `kinocut/*.py`, and the `.py`
files inside the PyPI `kinocut-2.2.0-py3-none-any.whl` (uploaded
2026-11-25T05:57:45Z). `python scripts/check_version_drift.py --root
<v2.2.0 tree> --expect-version 2.2.0` exits 1 and names those four surfaces.

## What the check reads

Every surface that names a Kinocut release is in one of three classes. A
surface is compared against its own class's anchor, so a surface cannot be
made to agree by moving the thing it is compared with.

| Class | Anchor | Surfaces (34 declared + every packaged module that carries a pin) |
| --- | --- | --- |
| candidate — the release being cut | `pyproject.toml` `project.version` | `kinocut/__init__.py`, `server.json`, `npm/`, `mcpb/manifest.json`, `extensions/chrome/manifest.json`, `uv.lock`, `compat/mcp-video-shim`'s `kinocut==` pin, `README-PYPI.md`'s pin, `release_candidate_version`, and every literal `kinocut[<extra>]==` hint under `kinocut/` and `kinocut_sound/` |
| published — what a reader can install today | `docs/public_claims.json` `published_version` | plugin manifests under `plugins/kinocut/`, `gemini-extension.json`, `smithery.yaml`, the `kinocut-video-ci` action default, `packaging/claude-plugin/`, `examples/*` launch configs, `published_version` |

A surface the check cannot read is an error, never a pass: a missing file,
invalid JSON, a `pins` surface with no pin, a missing packaged root or an
unknown reader all exit 2 (`could not complete`). Drift exits 1.

With `--expect-version <v>`, candidate and packaged-source surfaces must equal
`<v>` and `pyproject.toml` itself is reported if it does not. That is what a
release gate passes, so the tagged tree is checked against the release the tag
claims rather than against whatever its own manifests happen to say.

## Ordered checklist

Each step carries one label.

- **Prepared** — the step exists in this repository and is verified by the
  named test or CI job on every change.
- **Production-accepted** — the step has been verified against the published
  artifact (PyPI wheel, GitHub Release, registry listing). Only a publish
  produces that evidence; it is Simon-gated and was not performed here. No
  step below is production-accepted for the gate.

| # | Step | Command | Enforced / verified by | Label |
| --- | --- | --- | --- | --- |
| 0 | Steady state: every surface names its release on `master` | `python scripts/check_version_drift.py` → `no version drift` | CI job `version-drift` on every PR and `master` push; `tests/test_version_drift.py::test_master_tree_has_no_drift`. The inventory cannot fall behind the tree: `test_every_config_file_that_pins_kinocut_is_read_by_the_check` fails on any config file that pins kinocut and is not read (a new host manifest is red until it is classified), and `test_every_cutover_surface_is_read_by_the_check` does the same for every file the cutover writes | Prepared |
| 1 | Prepare, **before the tag**: move candidate surfaces *and* the packaged-source pins to `<new>` | `python scripts/apply_public_release_cutover.py --phase prepare --version <new> --previous-version <old> --date YYYY-MM-DD --mcp-tools N --cli-commands M --mcp-video-version S` (dry run first; `--apply` to write) | `tests/test_apply_public_release_cutover.py::test_prepare_phase_moves_only_candidate_surfaces` (moves the extras and bare pin forms; leaves a pin on another release) | Prepared |
| 2 | Pre-tag gate: the tree is `<new>` everywhere that ships | `python scripts/check_version_drift.py --expect-version <new>` → `no version drift` | `tests/test_version_drift.py` (`--expect-version` paths; CLI exit 1 on mismatch) | Prepared |
| 3 | Manual candidate work: README status, CHANGELOG `Unreleased → <new>`, claims tests | see [`RELEASE_RITUAL.md`](RELEASE_RITUAL.md) §1–2 | existing tests | Prepared |
| 4 | Tag `v<new>` and open the GitHub Release | — | Simon-gated; `publish.yml` refuses a tag that is not `v<pyproject version>` | Not performed |
| 5 | Publish gate, on the **tagged tree**: every shipped surface names the release being published | automatic: `publish.yml` runs `check_version_drift.py --expect-version "${RELEASE_TAG#v}"` before `Verify release versions` and before `Build Python distributions` | `tests/test_version_drift.py::test_publish_runs_the_drift_check_on_the_tagged_tree_before_building` (step order and env parsed from the workflow) | Production-verified — ran and passed on every tag from `v2.2.2` (2026-12-11) through `v2.5.0` (2026-12-26) |
| 6 | Build, `twine check`, upload to PyPI / npm | automatic, `publish.yml` | existing workflow | Not performed |
| 7 | Post-publish cutover: plugin manifests, gemini, smithery, action default, `published_*`, docs/skills pins | `python scripts/apply_public_release_cutover.py --phase post-publish …` per [`RELEASE_RITUAL.md`](RELEASE_RITUAL.md) | `test_apply_public_release_cutover.py` post-publish tests; `tests/test_install_pin_sweep.py` | Prepared — the packaged-source pins are already `<new>` from step 1, so this phase no longer touches them |
| 8 | Post-publish verify on `master` | `python scripts/check_version_drift.py` and `python scripts/verify_published_claims_live.py` | CI job `version-drift` on the post-publish PR | Prepared |
| 9 | Accept the artifact: download the published wheel and grep its `.py` for `kinocut[...]==` — every hit must be `<new>` | `python -m pip download kinocut==<new> --no-deps -d /tmp/w && unzip -p /tmp/w/*.whl '*.py' \| grep -o 'kinocut\[[a-z0-9,-]*\]==[0-9.]*'` | hand step; no CI job reads the published wheel | Not automated — production-accepted only when a human records the grep |

## What this change did not do

- No package publish, GitHub tag or Release, npm upload, or marketplace
  submission.
- No edit to `published_*`, public surface counts, or any public claim value.
- The published 2.2.0 wheel is immutable on PyPI; its four `==2.0.1` hints
  stay until a hotfix release. On `master` the hints already read 2.2.0 (the
  post-publish sweep moved them), so the next release's wheel is the first one
  this gate protects.

## Follow-ups (deliberately not in this change)

- Convert the four remaining literal hints
  (`kinocut/cli/parser/hyperframes.py`, `kinocut/client/hyperframes.py`,
  `kinocut/hyperframes/ops.py`, `kinocut/server_tools_hyperframes.py`) to
  runtime interpolation, as PR #854 did for the recovery hints. Then no source
  pin needs a sweep and `RESIDUAL_PIN_MODULES` in `tests/test_version_drift.py`
  shrinks to empty.
- Step 9 as a CI job would turn "production-accepted" from a hand step into a
  recorded fact.
