"""A page opened from disk follows Kinocut's live theme file, the way an open bay follows an Omarchy theme switch.

The shared page script is exercised twice: once in Node with just enough of a page to drive its handler and
its poller by hand, and once in a real headless browser on Linux (CI) that loads the real file. A Mac is
left alone: launching its installed Chrome makes macOS ask about a keychain.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from kinocut import film_chemistry_themes as fct, omarchy_native as on, review_open
from kinocut.multipliers import write_review_surface

# Runs the generated script in Node with a page that records every script tag the poller appends and
# hands back its interval, so the test fires polls and delivers payloads by hand.
_HARNESS = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const [barePath, wiredPath, liveSrc] = [process.argv[2], process.argv[3], process.argv[4]];
const scripts = { bare: fs.readFileSync(barePath, 'utf8'), wired: fs.readFileSync(wiredPath, 'utf8') };

function boot(protocol, script) {
  const root = { dataset: { kcTheme: 'ecn2-bath', kcMode: 'dark' }, style: { setPropertyValue() {} } };
  const element = props => Object.assign({
    hidden: false, attrs: {}, events: {}, innerHTML: '', textContent: '', value: '',
    setAttribute(name, value) { this.attrs[name] = value; },
    addEventListener(type, listener) { this.events[type] = listener; },
    focus() {}
  }, props);
  const popover = element({ hidden: true }), trigger = element();
  const named = { kcInspectorPopover: popover, kcInspectorBtn: trigger };
  const body = {
    children: [],
    appendChild(child) { child.parentNode = this; this.children.push(child); },
    removeChild(child) { this.children = this.children.filter(one => one !== child); child.parentNode = null; }
  };
  const document = {
    documentElement: root, body, hidden: false, readyState: 'complete', handlers: {},
    getElementById: id => named[id] || null,
    querySelector: () => null,
    querySelectorAll: () => [],
    createElement: () => ({ parentNode: null }),
    addEventListener(type, listener) { this.handlers[type] = listener; }
  };
  const stored = new Map();
  const timers = [];
  const window = { matchMedia: () => ({ matches: true, addEventListener() {} }) };
  vm.runInNewContext(script, {
    document, window, URLSearchParams, Date,
    location: { search: '', protocol },
    localStorage: { getItem: key => stored.get(key) ?? null, setItem: (key, value) => stored.set(key, String(value)) },
    setInterval: (fn, ms) => { timers.push({ fn, ms }); return timers.length; }
  });
  return { root, body, document, timers, window, stored };
}

const bay = page => page.root.dataset.kcTheme;
const mode = page => page.root.dataset.kcMode;
const deliver = (page, payload) => page.window.__kinocutLiveTheme(payload);
const pressB = page => page.document.handlers.keydown({ key: 'b', target: { tagName: 'BODY' } });

// A page built without a live source never polls and has no handler to call.
const plain = boot('file:', scripts.bare);
assert.equal(plain.timers.length, 0, 'nothing to poll, no interval');
assert.equal(plain.body.children.length, 0, 'nothing to poll, no script tag');
assert.equal(plain.window.__kinocutLiveTheme, undefined, 'nothing to poll, no handler');

// A page served over HTTP cannot load a file from disk, so it never polls either.
assert.equal(boot('http:', scripts.wired).timers.length, 0, 'a served page never polls');

const page = boot('file:', scripts.wired);
assert.equal(page.timers.length, 1, 'one poller');
assert.equal(page.timers[0].ms, 1500, 'every second and a half');
assert.equal(page.body.children.length, 1, 'the first pull happens at once');
assert.ok(page.body.children[0].src.startsWith(liveSrc + '?t='), 'cache-busted, so the file is read again');

// The theme as Kinocut resolves it now wins over whatever the page was built with.
deliver(page, { v: 1, system: 'safelight-fixer', polarity: 'dark', theme: 'kanagawa', changed: 100 });
assert.deepEqual([bay(page), mode(page)], ['safelight-fixer', 'dark']);

// A bay picked on the page itself stays until the theme really changes.
pressB(page);
assert.equal(bay(page), 'silver-halide');
page.timers[0].fn();
assert.equal(page.body.children.length, 2, 'a poll appends one script tag');
page.body.children[1].onload();
assert.equal(page.body.children.length, 1, 'a tag that loaded is dropped again');
deliver(page, { v: 1, system: 'safelight-fixer', polarity: 'dark', theme: 'kanagawa', changed: 100 });
assert.equal(bay(page), 'silver-halide', 'the same file again changes nothing');

// A real change is picked up on the next poll, light mode and all.
page.timers[0].fn();
deliver(page, { v: 1, system: 'ecn2-bath', polarity: 'light', theme: 'tokyo-night', changed: 101 });
assert.deepEqual([bay(page), mode(page)], ['ecn2-bath', 'light']);
assert.equal(page.stored.get('kinocut.theme.system'), 'ecn2-bath', 'the next page opens in the followed bay');

// Nothing changes for a payload that names no bay, and a hidden page does not poll.
for (const junk of [null, 'x', {}, { v: 1, system: 'no-such-bay', polarity: 'dark', changed: 102 }]) deliver(page, junk);
assert.equal(bay(page), 'ecn2-bath');
const before = page.body.children.length;
page.document.hidden = true;
page.timers[0].fn();
assert.equal(page.body.children.length, before, 'hidden: no script tag');
page.document.hidden = false;
page.timers[0].fn();
assert.equal(page.body.children.length, before + 1, 'visible again: one script tag');
page.body.children[page.body.children.length - 1].onerror();
assert.equal(page.body.children.length, before, 'a missing file is dropped, quietly');
console.log('live theme verified');
"""


LIVE_SRC = "file:///tmp/data/omarchy-live-theme.js"


def _node(tmp_path: Path) -> subprocess.CompletedProcess[str]:
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required to exercise the shared page script")
    bare, wired, harness = tmp_path / "bare.js", tmp_path / "wired.js", tmp_path / "inspector.cjs"
    bare.write_text(fct.build_bath_inspector_js(), encoding="utf-8")
    wired.write_text(fct.build_bath_inspector_js(LIVE_SRC), encoding="utf-8")
    harness.write_text(_HARNESS, encoding="utf-8")
    return subprocess.run(
        [node, str(harness), str(bare), str(wired), LIVE_SRC], capture_output=True, text=True, timeout=60, check=False
    )


def test_the_page_script_follows_the_live_file_and_keeps_a_look_picked_on_the_page(tmp_path: Path) -> None:
    done = _node(tmp_path)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "live theme verified"


def _chrome() -> str | None:
    """A browser found on PATH, on Linux only."""
    if not sys.platform.startswith("linux"):
        return None
    for name in ("google-chrome", "chromium", "chromium-browser"):
        if (found := shutil.which(name)) is not None:
            return found
    return None


def test_a_page_opened_from_disk_follows_the_live_theme_file_in_a_real_browser(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    chrome = _chrome()
    if chrome is None:
        pytest.skip("the real-browser proof runs on Linux with Chrome or Chromium on PATH")
    home, data, state = tmp_path / "home", tmp_path / "data", tmp_path / "omarchy" / "current"
    (state / "theme").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("KINOCUT_DATA_DIR", str(data))
    monkeypatch.setenv("KINOCUT_OMARCHY_DIR", str(state))

    def omarchy_theme(name: str, mode: str) -> None:
        (state / "theme.name").write_text(f"{name}\n", encoding="utf-8")
        (state / "theme" / "colors.toml").write_text(f'mode = "{mode}"\naccent = "#c14a4a"\n', encoding="utf-8")

    omarchy_theme("kanagawa", "dark")
    fct.save_theme_config(system="omarchy")
    assert on.write_live_theme()["system"] == "safelight-fixer"
    # The live theme is only wired into the bay that stays on this machine: Kinocut's own review folder.
    page = Path(write_review_surface(str(review_open.review_dir()))["html_path"])
    assert 'data-kc-theme="safelight-fixer" data-kc-mode="dark"' in page.read_text(encoding="utf-8")

    # Omarchy switches to a light theme; only the live file is rewritten, the page is not rebuilt.
    omarchy_theme("tokyo-night", "light")
    live = on.write_live_theme()
    assert (live["system"], live["polarity"]) == ("silver-halide", "light")

    profile = tmp_path / "chrome-profile"
    cmd = [
        chrome,
        "--headless=new",
        "--disable-gpu",
        "--no-first-run",
        f"--user-data-dir={profile}",
        "--virtual-time-budget=3000",
        "--dump-dom",
        page.as_uri(),
    ]
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        cmd.insert(1, "--no-sandbox")  # a container that runs as root has no user namespace for Chrome's sandbox
    done = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
    opening = next((line for line in done.stdout.splitlines() if line.startswith("<html")), "")
    assert 'data-kc-theme="silver-halide"' in opening and 'data-kc-mode="light"' in opening, done.stderr[-2000:]
