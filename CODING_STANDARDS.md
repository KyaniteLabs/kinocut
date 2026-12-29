# Coding standards (review-only judgment calls)

Mechanical checks live in `ruff`, `pyright`, and `pytest`. Reviewers focus on these invariants:

1. **Atomic, owner-checked writes:** Create or replace files under user-writable directories via private staging paths, identity checks (device, inode, file type, ctime where available), and atomic rename. Never delete or overwrite a path you cannot prove Kinocut created.
2. **Real error propagation:** Distinguish media/input errors (typed refusals) from environment/guardian/tool-missing errors (`FFprobeNotFoundError`, ownership/cleanup failures, `command_stdout_limit_exceeded`). Never swallow fatal errors into generic media-unmeasured codes, and never let cleanup `OSError` mask the primary failure.
3. **Single-unit clocks and explicit limits:** Keep timestamp units explicit across frame/packet/sample boundaries (avoid mixing ticks and microseconds in one variable). Reduce rational frame rates with `math.gcd`, validate floats with `math.isfinite`, format FFmpeg numbers without scientific notation, and use exact-probe timeouts for decoded frame scans.
4. **Cross-platform branches over silent skips:** Guard POSIX-only calls (`os.fchmod`, `fcntl`, `pass_fds`) by platform. Handle `Path.resolve()` symlink-loop errors across Python 3.11–3.14. Respect explicit `home=` overrides consistently across helper calls.
5. **Zero-extra core honesty:** Guard optional imports (`numpy`, `PIL`, `yaml`, ML extras) inside the code paths that require them so a plain `pip install kinocut` never crashes on import or unrelated calls.
6. **Wire parity and explicit fail-closed checks:** Preserve MCP result metadata (`annotations`, `_meta`) and fail closed if SDK internals change shape. Keep error diagnostics honest about version mismatches (such as `mcp 1.x` vs `mcp>=2.3,<3`).
7. **Red-before-green evidence:** Every bugfix test must fail on the base behavior for the right reason (an assertion against the real defect, not a setup/import error) before passing with the fix.
8. **Built-artifact honesty:** Never ship version pins inside wheel-embedded skills or shim READMEs that contradict the version being built. Verify the built wheel and sdist, not only the source tree.
