# Arch Linux / Omarchy AUR Packaging (`kinocut`)

This directory holds the AUR `PKGBUILD` recipe tracking the currently published PyPI release (`2.5.0`).

## Local build & install (Arch Linux / Omarchy)

```bash
cd packaging/aur
makepkg -si
```

Verify the installed CLI and FFmpeg availability:

```bash
kino doctor
```

Note: `python-mcp` may be installed from AUR (or an isolated environment) when running MCP stdio mode depending on your Arch repository configuration.

## Updating after a PyPI release

1. Bump `pkgver` in `PKGBUILD` to the newly published PyPI version and reset `pkgrel=1`.
2. Regenerate the sdist checksum and `.SRCINFO`:

```bash
updpkgsums
makepkg --printsrcinfo > .SRCINFO
```

3. Smoke-build with `makepkg -si` before pushing to `aur.archlinux.org`.
