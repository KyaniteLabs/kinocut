"""The B key switches bays on every Edit-Bay page that embeds the shared inspector script."""

from __future__ import annotations

import shutil
import subprocess

import pytest

from kinocut.film_chemistry_themes import build_bath_inspector_html, build_bath_inspector_js

# Runs the generated script in Node with just enough of a page: the inspector's own elements,
# a place for document-level handlers to land, and a store the script can write to.
_HARNESS = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const js = fs.readFileSync(process.argv[2], 'utf8');

const root = { dataset: { kcTheme: 'ecn2-bath', kcMode: 'dark' }, style: { setPropertyValue() {} } };
const element = props => Object.assign({
  hidden: false, attrs: {}, events: {}, innerHTML: '', textContent: '', value: '',
  setAttribute(name, value) { this.attrs[name] = value; },
  addEventListener(type, listener) { this.events[type] = listener; },
  focus() {}
}, props);
const popover = element({ hidden: true });
const trigger = element();
const cards = ['silver-halide', 'ecn2-bath', 'safelight-fixer'].map(id => element({ dataset: { themeId: id } }));
const modes = ['light', 'dark', 'auto'].map(id => element({ dataset: { modePref: id } }));
const named = { kcInspectorPopover: popover, kcInspectorBtn: trigger };
const document = {
  documentElement: root,
  readyState: 'complete',
  handlers: {},
  getElementById: id => named[id] || null,
  querySelector: () => null,
  querySelectorAll: selector => selector === '[data-theme-id]' ? cards : selector === '[data-mode-pref]' ? modes : [],
  addEventListener(type, listener) { this.handlers[type] = listener; }
};
const stored = new Map();
vm.runInNewContext(js, {
  document,
  localStorage: { getItem: key => stored.get(key) ?? null, setItem: (key, value) => stored.set(key, String(value)) },
  location: { search: '' },
  URLSearchParams,
  window: { matchMedia: () => ({ matches: true, addEventListener() {} }) }
});

const bay = () => root.dataset.kcTheme;
const press = (key, extra = {}) => document.handlers.keydown({ key, target: { tagName: 'BODY' }, ...extra });
const pressUntil = target => { for (let i = 0; i < 4 && bay() !== target; i += 1) press('b'); assert.equal(bay(), target); };

assert.equal(bay(), 'ecn2-bath', 'starts in the default bay');

// B walks Calcite -> Edit Bay -> Safelight -> Calcite, and only the active card stays pressed.
pressUntil('silver-halide');
const seen = [bay()];
for (let i = 0; i < 3; i += 1) { press('b'); seen.push(bay()); }
assert.deepEqual(seen, ['silver-halide', 'ecn2-bath', 'safelight-fixer', 'silver-halide']);
pressUntil('safelight-fixer');
assert.deepEqual(cards.filter(card => card.attrs['aria-pressed'] === 'true').map(card => card.dataset.themeId), ['safelight-fixer']);
assert.equal(stored.get('kinocut.theme.system'), 'safelight-fixer', 'the choice is remembered for the next page');

// Shift+B opens the inspector without switching; Escape closes it; the trigger still toggles it.
press('b', { shiftKey: true });
assert.equal(bay(), 'safelight-fixer', 'Shift+B does not switch bays');
assert.equal(popover.hidden, false, 'Shift+B opens the inspector');
assert.equal(trigger.attrs['aria-expanded'], 'true');
press('b', { shiftKey: true });
assert.equal(popover.hidden, false, 'Shift+B keeps an open inspector open');
press('Escape');
assert.equal(popover.hidden, true, 'Escape closes the inspector');
trigger.events.click({ stopPropagation() {} });
assert.equal(popover.hidden, false, 'the trigger opens the inspector');
trigger.events.click({ stopPropagation() {} });
assert.equal(popover.hidden, true, 'the trigger closes it again');

// Nothing switches while typing or holding a shortcut key.
for (const tagName of ['INPUT', 'TEXTAREA', 'SELECT']) {
  press('b', { target: { tagName } });
  assert.equal(bay(), 'safelight-fixer', `typing in ${tagName} does not switch bays`);
}
for (const modifier of ['ctrlKey', 'metaKey', 'altKey']) {
  press('b', { [modifier]: true });
  assert.equal(bay(), 'safelight-fixer', `${modifier}+B does not switch bays`);
}

// Picking a card in the inspector still switches straight to that bay.
cards[0].events.click();
assert.equal(bay(), 'silver-halide');
console.log('bay key verified');
"""


def test_b_key_switches_bays_in_the_shared_inspector_script(tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required to exercise the shared inspector script")
    script = tmp_path / "inspector.js"
    script.write_text(build_bath_inspector_js(), encoding="utf-8")
    harness = tmp_path / "inspector.cjs"
    harness.write_text(_HARNESS, encoding="utf-8")
    done = subprocess.run([node, str(harness), str(script)], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "bay key verified"


def test_inspector_names_both_keys():
    html = build_bath_inspector_html()
    assert 'title="Edit Bay Inspector (Shift+B) · B: next bay"' in html
    assert "B: next bay · Shift+B: inspector · Esc" in html
