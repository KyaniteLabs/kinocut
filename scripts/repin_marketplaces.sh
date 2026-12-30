#!/usr/bin/env bash
# Re-pin the Kinocut plugin in the Grok (xAI) and Hermes Agent catalogs to a
# published master commit after a release. Run as the repository owner (uses
# your `gh` login and your forks of both catalogs).
#
#   bash scripts/repin_marketplaces.sh [--dry-run] [<sha>]
#
# Grok: once kinocut is listed, xAI's daily bump-plugin-shas bot advances the
# pin by itself whenever plugins/kinocut/plugin.json changes version. While the
# submission PR (add-kinocut) is open, this updates that branch.
# Hermes: re-pins are reviewed PRs. Discovers the caller's fork of
# NousResearch/hermes-agent dynamically (handles renamed forks such as
# hermes-agent-catalog), preserves the Desktop-plugin disclosure, and validates
# plugin-catalog/ structurally before pushing.
set -euo pipefail

DRY_RUN=0
SHA=""
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    -*) echo "unknown flag: $arg" >&2; exit 2 ;;
    *)
      if [ -n "$SHA" ]; then echo "unexpected extra argument: $arg" >&2; exit 2; fi
      SHA="$arg"
      ;;
  esac
done

REPO=KyaniteLabs/kinocut
SHA="${SHA:-$(gh api "repos/$REPO/commits/master" -q .sha)}"
[[ "$SHA" =~ ^[0-9a-f]{40}$ ]] || { echo "bad sha: $SHA" >&2; exit 1; }
VERSION="$(gh api "repos/$REPO/contents/plugins/kinocut/plugin.json?ref=$SHA" -q .content | base64 --decode | python3 -c 'import json,sys;print(json.load(sys.stdin)["version"])')"
ME="$(gh api user -q .login)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
echo "Pinning kinocut $VERSION @ $SHA (dry_run=$DRY_RUN)"

find_fork() {
  local parent="$1"
  gh api "users/$ME/repos?per_page=100" --paginate -q ".[].name" | while read -r name; do
    local p
    p="$(gh api "repos/$ME/$name" -q '.parent.full_name // empty' 2>/dev/null || true)"
    if [ "$p" = "$parent" ]; then
      echo "$ME/$name"
      return 0
    fi
  done
}

# ---------- Grok (xai-org/plugin-marketplace) ----------
grok() {
  local up=xai-org/plugin-marketplace branch=add-kinocut fork
  if gh api "repos/$up/contents/.grok-plugin/marketplace.json" -q .content | base64 --decode | grep -q 'KyaniteLabs/kinocut.git'; then
    echo "Grok: kinocut is listed; xAI's daily bot re-pins it. Nothing to do."; return
  fi
  if [ -z "$(gh pr list -R "$up" --head "$branch" --state open --json number -q '.[].number')" ]; then
    echo "Grok: no open submission PR and not listed. Skipping."; return
  fi
  fork="$(find_fork "$up" | head -n 1 || true)"
  if [ -z "$fork" ]; then
    echo "Grok: could not locate $ME fork of $up. Skipping." >&2; return 1
  fi
  cd "$WORK" && gh repo clone "$fork" grok -- -q --branch "$branch" && cd grok
  python3 - "$SHA" "$VERSION" <<'PY'
import json, re, sys
sha, ver = sys.argv[1:]
p = ".grok-plugin/marketplace.json"
s = open(p, encoding="utf-8").read()
s, n = re.subn(r'("url": "https://github\.com/KyaniteLabs/kinocut\.git",\s*"sha": ")[0-9a-f]{40}', r"\g<1>" + sha, s)
assert n == 1, "kinocut source entry not found"
start = s.index('"url": "https://github.com/KyaniteLabs/kinocut.git"')
end = s.index('"author"', start)
s = s[:start] + re.sub(r'"version": "[^"]+"', f'"version": "{ver}"', s[start:end], count=1) + s[end:]
s = re.sub(r"uvx kinocut==[0-9.]+", f"uvx kinocut=={ver}", s)
json.loads(s)
open(p, "w", encoding="utf-8").write(s)
PY
  python3 scripts/generate-plugin-index.py && python3 scripts/validate-catalog.py && python3 scripts/generate-plugin-index.py --check
  if git diff --quiet; then echo "Grok: already pinned."; return; fi
  if [ "$DRY_RUN" = "1" ]; then
    echo "Grok (dry-run): would commit and push $branch to $fork at $SHA"
    return
  fi
  git commit -qam "kinocut: pin $VERSION ($SHA)" && git push -q origin "$branch"
  echo "Grok: submission PR updated to $SHA"
}

# ---------- Hermes Agent (NousResearch/hermes-agent) ----------
hermes() {
  local up=NousResearch/hermes-agent sub=plugin-catalog-kinocut branch fork
  fork="$(find_fork "$up" | head -n 1 || true)"
  if [ -z "$fork" ]; then
    echo "Hermes: could not locate $ME fork of $up. Skipping." >&2; return 1
  fi
  if [ "$DRY_RUN" != "1" ]; then
    gh repo sync "$fork" --source "$up" --force >/dev/null 2>&1 || true
  fi
  cd "$WORK"
  if gh api "repos/$up/contents/plugin-catalog/kinocut.yaml" >/dev/null 2>&1; then
    branch="plugin-catalog/kinocut-$VERSION"
    gh repo clone "$fork" hermes -- -q --depth 1 && cd hermes && git checkout -q -B "$branch"
  elif [ -n "$(gh pr list -R "$up" --head "$sub" --state open --json number -q '.[].number')" ]; then
    branch="$sub"
    gh repo clone "$fork" hermes -- -q --depth 1 --branch "$branch" --single-branch && cd hermes
  else
    echo "Hermes: not listed and no open submission PR. Skipping."; return
  fi
  python3 - "$SHA" "$VERSION" <<'PY'
import re, sys
from pathlib import Path
sha, ver = sys.argv[1:]
p = Path("plugin-catalog/kinocut.yaml")
text = p.read_text(encoding="utf-8")
text, n_sha = re.subn(r"^sha: .*$", f"sha: {sha}", text, flags=re.MULTILINE)
assert n_sha == 1, "sha line not found"
text, n_ver = re.subn(r'^version: .*$', f'version: "{ver}"', text, flags=re.MULTILINE)
assert n_ver == 1, "version line not found"
text = re.sub(r"uvx kinocut==[0-9.]+", f"uvx kinocut=={ver}", text)
# Ensure the Desktop-plugin SDK disclosure stays present on catalog bumps.
if "desktop/plugin.js" not in text:
    text = text.replace(
        "Portable Agent Plugins v1 configuration and skills, no plugin code.",
        "Portable Agent Plugins v1 configuration and skills, plus an opt-in Hermes Desktop plugin (`desktop/plugin.js`, plugin SDK only) and an OpenCode plugin file; no native Hermes hooks, tools or middleware.",
    )
if "kino doctor" not in text:
    text = text.replace(
        "edits and writes local video files with FFmpeg;",
        "edits and writes local video files with FFmpeg; `kino doctor` asks PyPI whether a newer Kinocut release exists unless run with `--offline` or `KINOCUT_OFFLINE=1`;",
    )
p.write_text(text, encoding="utf-8")
PY
  if python3 -c "import ruamel.yaml" >/dev/null 2>&1; then
    python3 scripts/validate_plugin_catalog.py plugin-catalog/
  else
    echo "Hermes: ruamel.yaml not installed locally; skipping structural pre-check (CI will enforce it)."
  fi
  if git diff --quiet; then echo "Hermes: already pinned."; return; fi
  if [ "$DRY_RUN" = "1" ]; then
    echo "Hermes (dry-run): would commit and open/update PR for $branch on $fork at $SHA"
    return
  fi
  git commit -qam "plugin-catalog: pin kinocut $VERSION"
  if [ "$branch" = "$sub" ]; then
    git push -q origin "$branch"; echo "Hermes: submission PR updated to $SHA"
  else
    git push -q -f -u origin "$branch"
    gh pr create -R "$up" --base main --head "$ME:$branch" \
      --title "plugin-catalog: pin kinocut $VERSION" \
      --body "Re-pins \`kinocut\` to \`$SHA\` (release $VERSION). Submitted by the repository owner (KyaniteLabs). Kinocut ships an opt-in Hermes Desktop plugin (\`plugins/kinocut/desktop/plugin.js\` under \`subdir: plugins/kinocut\`, plugin SDK only) alongside the MCP server, which launches as \`uvx kinocut==$VERSION\` over stdio. \`kino doctor\` checks PyPI for newer releases unless run with \`--offline\` or \`KINOCUT_OFFLINE=1\`. Please perform a desktop-tier review per \`NousResearch/hermes-agent/plugin-catalog/README.md\`."
  fi
}

( grok )
( hermes )
echo "Done."
