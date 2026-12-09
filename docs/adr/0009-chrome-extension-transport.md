# Chrome Extension Transport

- Status: **Accepted and shipped in Kinocut 2.2.0.** The Companion extension, its Native Messaging host, and the installer merged in [#884](https://github.com/KyaniteLabs/kinocut/pull/884) and shipped in [v2.2.0](https://github.com/KyaniteLabs/kinocut/releases/tag/v2.2.0) on 2026-11-25. This record was first written on 2026-11-16 for the prototype and rewritten on 2026-12-09 to match the released code. The only real-browser proof recorded for it covers the prototype, not the released build.
- Scope: how a Chrome extension reaches local Kinocut. This is not a browser video editor, service deployment, Web Store package, or public identity decision.

## Context

Kinocut serves MCP over stdio: `kino --mcp` calls `mcp.run()` with the SDK's default transport (`kinocut/__main__.py`, `kinocut/server_app.py`). Clients launch that process and own its lifetime, handlers stay separate from engines (ADR 0003), and there is no service authentication boundary. A browser extension cannot launch a stdio process.

## Options

| Option | Extension security and permissions | Local server lifecycle | Fit with the architecture |
| --- | --- | --- | --- |
| Loopback HTTP MCP server | Needs a host permission for a local origin, strict Origin/Host/CORS and CSRF checks, and a pairing or auth step. A listening port is a network-reachable control surface with DNS-rebinding risk. | A detached or separately managed service: startup, port choice, health, shutdown, and stale-version ownership all become product concerns. | Needs a new network transport and a service authentication boundary. Neither exists. |
| Native Messaging host → Kinocut (**chosen**) | `nativeMessaging` is a broad permission. Chrome launches a named OS host whose manifest pins one extension ID, and traffic is browser-to-local-process, never internet-reachable. The host must cap message size and expose only the actions it intends. | Chrome starts the host on connection and owns its lifetime. No listener and no port. Registering the host is an explicit local step. | Leaves the MCP server and engines alone and adds a small, separately testable adapter. The adapter can spawn the MCP stdio server or call the engine functions directly. |
| Browser-local engine | Avoids the native permission but duplicates Kinocut in extension code, and a browser sandbox cannot run Python or FFmpeg. | Browser lifetime only, with no way to run the supported media engine. | Breaks the shared tool contracts and is not a real Kinocut call. |

## Decision

Use **Chrome Native Messaging → a narrow native host → Kinocut engine functions**. No HTTP, ports, remote endpoints, or parallel browser engine.

What shipped in 2.2.0:

- **Extension**: `extensions/chrome/` ("Kinocut Companion", Manifest V3). It requests `nativeMessaging`, `downloads` for the recent-download picker, and `storage` to remember the last input path and quality profile. It declares no `host_permissions`, `content_scripts`, `<all_urls>`, or `externally_connectable`, so web pages cannot message it. The popup sends internal runtime messages to the service worker; the worker rejects any sender that is not the extension itself and calls `chrome.runtime.connectNative("tech.kyanitelabs.kinocut")`.
- **Host**: `python -m kinocut.native_messaging` (`kinocut/native_messaging.py`). It reads Chrome's binary stdio framing (4-byte little-endian length prefix, UTF-8 JSON, 1 MiB cap) and fails closed on a malformed frame. Seven actions are allowed: `ping`, `doctor`, `info`, `quality_check`, `direct_plan`, `direct_apply`, and `review_card`. Each is a thin handler over an engine function, the same functions the MCP tools call. `doctor` makes the same `run_diagnostics(include_paths=False)` call as `video_doctor` and returns a reduced summary. An unknown action is refused without echoing the caller's string. The host does not import the MCP server, does not forward `tools/call`, and does not start it.
- **Installer**: `python -m kinocut.native_messaging --install --extension-id <id>` writes a user-level manifest and a launcher script, and pins `allowed_origins` to that one extension ID. `--browser` selects the Chromium-family directory and `--target-dir` writes somewhere else.

## Consequences

- MCP, the CLI, and the MCP stdio server are unchanged, and the extension's path adds no network listener.
- Native-host actions are a separate allowlist from the MCP tool registry. Nothing keeps the two in step, so a new action is a deliberate product and Security decision, not a side effect of registering an MCP tool.
- `direct_plan` never renders. `direct_apply` is the one action that renders, and only when the request carries `confirm: true` after the popup has shown the plan; a plan with an open question is refused. `direct_apply` and `review_card` write under job-scoped overwrite consent that defaults to false.
- `info`, `quality_check`, `direct_plan`, and `review_card` take a local media path from the browser. Each handler passes it through the same `_validate_input_path()` as every other entry point.

## Gates

- **Security**: before any change to the extension, host, or installer merges; before the host is registered anywhere outside a disposable test profile, including the method used to register it there; and before any permission or action is added. No Security approval is implied by this record or by tests.
- **Privacy and Legal**: before the extension reaches anyone outside a test profile, and again if packaging adds third-party assets or data collection. This design sends nothing remotely and adds no third-party service or dependency.
- **Simon**: Web Store submission, public identity, announcement, release, installation in a user profile, and persistent host registration. None of these is part of this decision.

## Reference browser

Chrome for Testing `156.0.8078.80` is the pinned browser for this work. Google's `known-good-versions-with-downloads.json` listing names its `linux64` build, and the archive at `https://storage.googleapis.com/chrome-for-testing-public/156.0.8078.80/linux64/chrome-linux64.zip` hashed to SHA-256 `b711c720f774be355197f32edf37e0651418ba036d92446ee2da19ac017540a7` when it was first downloaded on 2026-11-15. It did not start in that worker runtime because `libasound.so.2` was missing, so no profile, extension, or Kinocut call was made there.

Since Chrome 146, Chrome for Testing reads host manifests from its own directories, not Google Chrome's. On Linux the user-level directory is `~/.config/google-chrome-for-testing/NativeMessagingHosts/`, which is not among the installer's `--browser` choices; `--target-dir` reaches it.

## Prototype proof (2026-11-16)

The first live proof ran a prototype, not the released build. The prototype extension requested only `nativeMessaging` and called the host from its popup with no service worker. Its host started one `kino --mcp` child, forwarded only `video_doctor`, and closed the child on disconnect.

Chrome for Testing `156.0.8078.80` loaded that unpacked extension in an ephemeral container with a disposable profile. The extension reached the host, the host started the live MCP stdio server, and `video_doctor` answered with 39 checks: `success` true, `required_ready` false, `missing_required: ["ffmpeg", "ffprobe"]`. The tool call passed, and the doctor report correctly said the container had no media dependencies. Chrome exited 0.

Exposure and cleanup for that run: the host manifest lived inside the container at `/etc/opt/chrome_for_testing/native-messaging-hosts/`, DevTools listened on `127.0.0.1:9222` inside the container with the port unpublished, and the container was removed at exit. The disposable profile was removed after readback. No Kinocut listener, no persistent host registration, no credential, and no public endpoint. Rollback was removing the temporary key, the extension, and the profile. There was no Web Store submission, no install outside the test profile, no release, and no announcement.

That proof does not cover the released extension, its service worker, the released host's seven actions, or the installer. The released host calls engines in-process instead of spawning the MCP server, so no MCP tool is on the extension's path. PR #884's verification record lists an 11/11 "Live Chrome Companion Native Messaging E2E via generated launcher script"; it does not say which browser build ran it.

## Proof of the released build (owed)

A live run of the released build in Chrome for Testing `156.0.8078.80` is still owed and waits on the Security line for the registration method. The proposed method keeps every write inside one disposable directory:

- Copy `extensions/chrome/` to that directory and load it unpacked into a profile created under `--user-data-dir` inside it. Chrome derives the extension ID from the path, so the ID is known before launch.
- Point `XDG_CONFIG_HOME` at the same directory and have Kinocut's own installer write the manifest there with `--target-dir`. Nothing lands in the user's real config directory.
- Drive Chrome over `--remote-debugging-pipe`, so no DevTools port is opened. Open the popup, which sends `ping` and then `doctor` on its own, and read the rendered result.
- Read the directory back afterwards, confirm the host process is gone, then delete the directory.
