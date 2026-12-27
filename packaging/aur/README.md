# Arch Linux / Omarchy AUR Packaging (`kinocut`)

This directory holds the AUR `PKGBUILD` recipe for `kinocut`, built from the published PyPI sdist.

## Status: not publishable yet

Arch's `python-mcp` is 2.x (2.4.1 when this was written). Kinocut's MCP server still needs
`mcp>=1.28.1,<2`, so on a system Python the recipe installs the `kino` CLI but `kino --mcp`
refuses to start. The recipe's `check()` completes a real MCP handshake with the system's
`python-mcp` and fails on purpose until Kinocut runs on mcp 2.x. Do not weaken `check()` to
get past it.

Until then, the way to install Kinocut on Arch and Omarchy is `uv tool install kinocut`,
which keeps Kinocut and its own `mcp` in an environment apart from the system packages
(see `packaging/omarchy/README.md`).

## What is in the recipe

`depends` lists Kinocut's ten runtime dependencies, each as the package Arch ships for it
(`python-mcp`, `python-anyio`, `python-click`, `python-cryptography`, `python-pyjwt`,
`python-pydantic`, `python-pydantic-settings`, `python-python-multipart`,
`python-starlette`, `python-rich`), plus `ffmpeg`. The optional extras Kinocut has (image,
audio, AI) are not dependencies of the package; install their Arch packages when a workload
asks for them.

## Local build & check (Arch Linux / Omarchy)

```bash
cd packaging/aur
makepkg -f          # builds, then runs check(); expected to fail until the mcp 2.x port
makepkg -f --nocheck  # proves build() and package() alone
```

## Updating after a PyPI release

1. Bump `pkgver` in `PKGBUILD` to the newly published PyPI version and reset `pkgrel=1`.
2. Regenerate the sdist checksum and `.SRCINFO`:

```bash
updpkgsums
makepkg --printsrcinfo > .SRCINFO
```

3. Build and check with `makepkg -f` before pushing to `aur.archlinux.org`.
