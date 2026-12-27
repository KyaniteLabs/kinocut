# Arch Linux / Omarchy AUR Packaging (`kinocut`)

This directory holds the AUR `PKGBUILD` recipe for `kinocut`, built from the published PyPI sdist.

## Status

Kinocut's MCP server runs on mcp 2.x (2.3 and later), which is what Arch ships (`python-mcp` 2.4.1
on x86_64 and 2.3.0 on ARM when this was written). The recipe's `check()` completes a real MCP
handshake with the system's `python-mcp`. A release older than the port (2.5.0 and earlier) fails
it, because those releases need `mcp<2`. Do not weaken `check()` to get past it.

Until a release that carries the port is on PyPI, the way to install Kinocut on Arch and Omarchy
is `uv tool install kinocut`, which keeps Kinocut and its own `mcp` in an environment apart from
the system packages (see `packaging/omarchy/README.md`).

## What is in the recipe

`depends` lists Kinocut's nine runtime dependencies, each as the package Arch ships for it
(`python-mcp`, `python-anyio`, `python-click`, `python-cryptography`, `python-pyjwt`,
`python-pydantic`, `python-python-multipart`, `python-starlette`, `python-rich`), plus `ffmpeg`.
The optional extras Kinocut has (image, audio, AI) are not dependencies of the package; install
their Arch packages when a workload asks for them.

## Local build & check (Arch Linux / Omarchy)

```bash
cd packaging/aur
makepkg -f            # builds, then runs check(): a real MCP handshake on the system's python-mcp;
                      # it fails on 2.5.0 and earlier, which need mcp<2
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
