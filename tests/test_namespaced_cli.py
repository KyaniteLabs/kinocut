"""Namespaced CLI alias resolver (#52)."""

from __future__ import annotations

from tests.test_public_surface import EXPECTED_CLI_COMMANDS

from kinocut.cli.namespaces import NAMESPACED_ALIASES, resolve_namespaced


def test_resolve_returns_the_flat_command_for_a_namespaced_path():
    assert resolve_namespaced("aivideo", "verdict") == "video-verdict"
    assert resolve_namespaced("aivideo", "body-swap") == "video-body-swap"


def test_every_alias_targets_a_registered_flat_command():
    for (group, action), flat in NAMESPACED_ALIASES.items():
        assert isinstance(flat, str) and flat in EXPECTED_CLI_COMMANDS, (group, action, flat)
