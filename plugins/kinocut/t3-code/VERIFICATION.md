# T3 Code E7 verification

Observed on `steamdeck` on December 2, 2026 (PST), starting from canonical
`master` at `c890db7f5f39430acfcf14ae8cf1f9e51da56351`. The installed T3 CLI and
the executable of the running `t3-deck.service` resolved to the same build:
`t3 v0.1.14-nightly.20261202.5611`.

## Isolated T3 Code discovery

Started a second copy of that binary from the clone with a fresh `HOME`, XDG
directories and cache under `.git/e7`, with no provider credentials:

```sh
t3 serve --mode desktop --host 127.0.0.1 --port 43817 \
  --base-dir "$PWD/.git/e7/t3-home" --no-browser "$PWD"
```

The isolated endpoint returned HTTP 200. Using an isolated bearer from `t3 auth
session issue --base-dir "$PWD/.git/e7/t3-home"` (15-minute TTL; scopes
`orchestration:read`, `orchestration:operate`, `settings:write`, `providers:manage`),
the WebSocket RPC at `/ws?orchestrationProtocol=2` reported an empty MCP server
list before registration. The `server.updateSettings` RPC received a patch like
the following, using `command` and `args` read from this directory's `.mcp.json`:

```json
{"patch":{"mcpServers":{"kinocut":{"enabled":true,"transport":{"type":"stdio","command":"uvx","args":["--from","kinocut==2.2.0","kino","--mcp"],"env":[]}}}}}
```

`server.getSettings` returned the same enabled stdio transport. `tools.list`
then returned:

```json
{"name":"kinocut","summary":"uvx --from kinocut==2.2.0 kino --mcp","definedBy":"settings","settingsEnabled":true,"enabled":true}
```

`claude plugin validate plugins/kinocut/t3-code` (Claude Code 2.1.332) also
found the same stdio server and passed, with warnings about optional version,
author, and listing icon metadata. No marketplace entry was created.

## Live MCP call

A separate Python MCP SDK client read the command and arguments directly from
`.mcp.json`, spawned `uvx --from kinocut==2.2.0 kino --mcp` (uv 0.11.13), and
sent `initialize`, `tools/list`, and `tools/call` with
`{"name":"video_doctor","arguments":{}}` over the child process's stdio.
This was the pinned PyPI release, not a mock or the checkout's editable install.

- `initialize`: `serverInfo={"name":"kinocut","version":"2.2.0"}`, protocol `2025-11-25`.
- `tools/list`: 18 tools, including `video_doctor`.
- `tools/call`: `isError=false`; structured response excerpt:

```json
{"success":true,"summary":{"required_ok":true,"missing_required":[],"total_checks":37,"passed":14,"optional_available":7}}
```

The optional checks reported missing extras, including Hyperframes and Pillow.

## Automated tests

```sh
python -m pytest -q tests/test_t3_code_plugin.py tests/test_apply_public_release_cutover.py \
  tests/test_check_catalog_pins.py tests/test_plugin_skill_tool_contract.py \
  tests/test_kinocut_distribution.py -k 'not sdist'
```

Result: `41 passed, 2 deselected in 8.88s` (serial; sdist tests left to E8).

## Scope of proof

- **Prepared:** Local provider manifest and pinned `.mcp.json`; offline tests in
  `tests/test_t3_code_plugin.py` check the manifest paths, published pin, and CLI
  entry point/arguments. The release script updates this pin only after publish.
- **Isolated:** T3's native registry read back and listed the exact launcher that
  the direct stdio client then used successfully. No T3 model turn, Claude provider
  session, or media render was used. `tools.list` proves registration and
  discovery of the configured server, not a tool invocation through a provider.
- **Production:** No installation, configuration change, restart, or publication.
  The production service stayed active with the same PID and start timestamp.
