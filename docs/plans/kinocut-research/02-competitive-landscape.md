# Competitive landscape (Claude agent) — key findings

## Refresh 2026-12-13: the agent-video peer set

The 2026-07-09 snapshot below names none of the five other projects in this section. They were added today from public repository facts only. Nothing was installed, run or timed, and no price, licence term or commercial read is made here.

### Repository facts, read 2026-12-13

**Where each column was read.** One request per project to the public GitHub API, with no login, between 06:46:38 and 06:46:44 PST (UTC-08:00): `GET https://api.github.com/repos/<owner>/<repo>`, for example `https://api.github.com/repos/cartesiancs/cartcut`. Each column is one field of that response:

| Column | Field of the response |
| --- | --- |
| Repository | `full_name` |
| Created (UTC) | `created_at`, date part |
| Stars | `stargazers_count` |
| Forks | `forks_count` |
| Language | `language` |
| Licence | `license.spdx_id`; `none` means the API found no licence file |
| Last push (UTC) | `pushed_at`, to the minute |
| Read at (PST) | the clock on this machine just before the request was sent |
| Own description | `description`, the repository's own line, unedited |

| Project | Repository | Created (UTC) | Stars | Forks | Language | Licence | Last push (UTC) | Read at (PST) | Own description |
| --- | --- | --- | ---: | ---: | --- | --- | --- | --- | --- |
| Kinocut | [KyaniteLabs/kinocut](https://github.com/KyaniteLabs/kinocut) | 2026-03-21 | 307 | 68 | Python | Apache-2.0 | 2026-12-12 21:20 | 06:46:38 | Guardrailed video editing MCP server for AI agents. FFmpeg, Hyperframes, repurposing tools, Python client, and CLI. Local, fast, free. |
| Cartcut | [cartesiancs/cartcut](https://github.com/cartesiancs/cartcut) | 2022-08-26 | 844 | 79 | TypeScript | MIT | 2026-12-09 08:42 | 06:46:39 | Video Editor for AI agents, built on the belief that open source can beat commercial tools |
| Kinetograph | [0xS4N4TG/kinetograph](https://github.com/0xS4N4TG/kinetograph) | 2026-10-23 | 578 | 43 | TypeScript | Apache-2.0 | 2026-12-13 05:57 | 06:46:40 | A blazingly fast programmatic video engine, made for agents. |
| Oh My Cassette | [Cassette-Editor/oh-my-cassette](https://github.com/Cassette-Editor/oh-my-cassette) | 2026-06-10 | 218 | 15 | Python | MIT | 2026-12-11 23:23 | 06:46:41 | 你的随身 AI 剪辑搭档 \| Pocket AI co-editor for video montage — AI video editing plugin & MCP server for Claude Code, Codex, Hermes & OpenCode |
| VibeVideo-MCP | [hyepartners-gmail/vibevideo-mcp](https://github.com/hyepartners-gmail/vibevideo-mcp) | 2025-06-01 | 217 | 24 | TypeScript | none | 2025-06-05 21:41 | 06:46:42 | Agent MCP for ffmpeg |
| VibeFrame | [vericontext/vibeframe](https://github.com/vericontext/vibeframe) | 2026-02-01 | 185 | 34 | TypeScript | MIT | 2026-12-13 13:50 | 06:46:43 | Frontier AI video generation for coding agents - Seedance, Runway, Veo, Kling on your own keys, behind a hard cost cap. CLI + MCP. |

### What each README says, read 2026-12-13

Every cell is quoted from the project's README as it renders (HTML tags and link targets removed), or says "not stated" where the README does not say. `L12` is line 12 of that README at the commit named in the row. Each README was read between 06:46:38 and 06:46:44 PST at `https://github.com/<owner>/<repo>/blob/<commit>/<file>`. "MCP: not stated" means the README does not contain the letters "mcp" in any case. A README's links were not followed, so a number that lives on another page is not in this table.

The last column is not a quotation. It is Income's reading of the lines cited in it, through Product's screening lens of 2026-12-02: if a stronger model arrives, does it help this project or replace it, and what durable thing does the project own (a gate, a receipt, a record or data). It is a reading, not a prediction and not Product's verdict.

| Project (README at commit) | How an agent calls it | Host apps it names | Guardrails it states | Licence, as the README states it | Price, as the README states it | Lens: better model helps or replaces; durable thing owned |
| --- | --- | --- | --- | --- | --- | --- |
| Kinocut (README.md at `d9fa166`) | "A local, guardrailed video-editing MCP server, Python client and `kino` CLI." (L13); "On Hermes: `hermes plugins install kinocut`" (L18) | "Add it to Claude Code" (L48); "any MCP client that reads a JSON config (Claude Desktop, Cursor, Windsurf, Zed)" (L54); "Codex CLI, Windsurf, Zed, Cline/Roo Code, OpenCode, Hermes, Gemini CLI, Chrome Companion" (L77) | "New files, not overwrites. Writing over an existing file needs an explicit `overwrite`." (L193); "Checked before FFmpeg runs." (L194); "No network calls you didn't ask for." (L196); "Nothing gets posted." (L198) | "Free, Apache-2.0." (L14); "Apache 2.0. See LICENSE." (L294) | "Free, Apache-2.0." (L14); "Everything runs on your machine. No account, no upload, no credits." (L41); "KyaniteLabs installs and configures Hermes Agent setups for a fixed price:" (L290) | Helps: a better agent calls the same tools. Owns: the check before FFmpeg runs (a gate) and the Video Receipt (a receipt). (L36–39) |
| Cartcut (README.md at `d1aea26`) | "Cartcut exposes its live timeline over MCP" (L77); "Install the plugin, which carries both the editing skill and the connection:" (L82) | "for Claude Code and for other agents" (L93); "Any other MCP client (Claude Desktop, Cursor, Codex)" (L102) | "Its edits land in your own undo history, so ⌘Z takes them back." (L79–80) | "We are adopting the MIT license." (L175) | not stated | Helps: the agent works inside an editor that a model does not replace. Owns: the project file and its undo history. (L54, L77–80) |
| Kinetograph (README.md at `db4711c`) | "You (or an agent) write a video in TypeScript with Remotion's API, or as a plain HTML page." (L17–18); "`npx kinetograph skills update`" (L33); MCP: not stated | "agent skills for Claude Code, Codex and Cursor, user-wide" (L33); "Paste this into Claude Code, Codex or another coding agent:" (L42) | "Paste this into Claude Code, Codex or another coding agent:" (L42); "ask before installing anything system-wide or installing the Kinetograph agent skills." (L48) | "Kinetograph is open source under the Apache License 2.0, free for any use, including commercial." (L103) | "free for any use, including commercial." (L103) | Helps: a better agent writes better video code for the same engine. Owns: the render engine; no gate, receipt, record or data is named. (L17–19) |
| Oh My Cassette (README.md at `ce38720`) | "A plugin for the Cassette desktop app: the app serves the editing tools on your computer, and this adds them, with a skill, to your agent." (L9); "cassette-mcp ──socket──▶ Cassette app ──▶ Cassette cloud" (L72) | "from Claude Code, Codex, OpenCode or Hermes" (L8); "For OpenCode, Hermes or any other MCP host" (L61) | "The first time your agent uses the tools, Cassette asks whether it may. Allow it once; Cassette remembers the program." (L67); "Cassette remembers your answer, a refusal too." (L84); "Files stay where they are." (L87) | "The code is MIT. Oh My Cassette is the plugin; Cassette and its desktop app have their own terms." (L254) | not stated | Helps: any better model still reaches Cassette's tools through this bridge. Owns: the per-program allow-or-refuse gate; the projects stay the app's. (L67, L84–85, L95–96) |
| VibeVideo-MCP (readme.md at `077f4ac`) | "This monorepo contains an MCP server for agentic video editing." (L5); "Then run the Python agent (ollamarun.py) for natural language jobs" (L17) | not stated | not stated | "Open use. Attribution requested, not required." (L127) | "Free for any use: personal, research, or commercial." (L121) | Helps: its agent is a local model the reader chooses. Owns: no gate, receipt, record or data is named. (L69–84) |
| VibeFrame (README.md at `990d643`) | "coding agents (Claude Code, Codex, Cursor) through the CLI or MCP" (L14); "`vibe host setup all` prints config for Claude Code, Codex, and Cursor." (L114) | "Claude Code, Codex, Cursor" (L14); "For Claude Desktop" (L115) | "a ceiling it cannot cross is enforced before the request is sent" (L10); "The file that came back is measured against what was asked" (L12); "The command exits 1, so an agent loop stops there" (L79) | "MIT. See LICENSE." (L170) | "on your own provider keys" (L8); "With no key at all, the pipeline still runs for $0 on local narration and HTML scenes" (L54) | Helps: built for models that keep improving and swapping. Owns: the cost ceiling (a gate) and the take record (a record). (L6–11) |

README commits in full: KyaniteLabs/kinocut `d9fa166bf677f6e29ede45be929c493094c7580e` (README.md); cartesiancs/cartcut `d1aea264d0b13a92f5c821abe314604116710805` (README.md); 0xS4N4TG/kinetograph `db4711cf91a6d8e434013c4231d68957910f110b` (README.md); Cassette-Editor/oh-my-cassette `ce3872077e53cadb1498e9d9d91da624a3ed3d41` (README.md); hyepartners-gmail/vibevideo-mcp `077f4acaa07f1575d4a2c0c6fd6f1f6522770ad4` (readme.md); vericontext/vibeframe `990d6430d2ec5b8905a1b795b95284971f2b5f53` (README.md).

### Where Kinocut stands in this set, by the numbers

By the facts table above, read 2026-12-13: Kinocut is third of the six by stars, with 307, against Cartcut's 844 (2.75 times Kinocut) and Kinetograph's 578 (1.88 times), and ahead of Oh My Cassette (218), VibeVideo-MCP (217) and VibeFrame (185). It is second by forks, with 68, against Cartcut's 79. Kinetograph was created 51 days before this read and Kinocut 267 days before it, and the younger project has 271 more stars. VibeVideo-MCP's last push was 2025-06-05, 555 days before this read. Against Kinocut's own baseline, 71 stars and 19 forks at the 2026-07-09 snapshot, it now has 307 and 68: 236 more stars in 157 days. Stars are not revenue: no count in this section says whether anyone pays for any of the six.

## Snapshot 2026-07-09 (text unchanged)

The figures below are dated by their own header. Where each was read was not recorded in this file, and none of them was re-read on 2026-12-13.

SNAPSHOT BASELINE (2026-07-09): the project, then named `mcp-video`, had 71 stars/19 forks and 119 tools. The stale kinocut.dev "81 tools, FFmpeg + Remotion" copy observed during research was corrected in the Phase 0 site cutover. Re-check live counts before external use.

DIRECT FFMPEG MCPS (snapshot): Kinocut exceeded the feature depth of video-creator/ffmpeg-mcp, egoist, and misbahsy. Roughly 40 video MCPs existed, including 7+ FFmpeg wrappers; none in the snapshot combined Kinocut's preflight and quality checkpoints.
NAME COLLISION: studiomeyer-io/mcp-video (npx mcp-video!) 4★ active — has browser recording (Playwright), LUT color grading, beat-sync compose, built-in TTS.

STANDOUT COMPETITORS:
- FireRed-OpenStoryline (Xiaohongshu) 3,069★ = highest-starred AI video editing agent: brief→finished-video autonomy, asset search/download, script gen w/ style transfer, BGM beat-sync, EDITING SKILL ARCHIVING (save workflow as reusable Skill), AI transitions, ships Claude Code skills.
- FableCut 238★ very active: whole timeline = one project.json over MCP+REST, UI hot-reloads 150ms, human-agent CO-EDITING live. The HITL answer.
- watch-skill (oxbshw) 134 stars at snapshot: "agent watches its own work and fixes it" - frame+OCR+transcript index, THE LOOP (render→critique→fix→re-verify→before/after proof). Closest to Kinocut's QC thesis, vision-based vs VMAF.
- claude-video-vision 958★: Claude plugin for watching videos.
- davinci-resolve-mcp 1,507★ (DOUBLED in 3mo — NLE-MCP cluster fastest-growing); Premiere MCP 354★ (278 tools); fcpxml-mcp 65★ (QC on timelines).
- Jumper (commercial): local visual/face/transcript search → selects → timeline export to 4 NLEs; agent gets only metadata.
- Eddie AI: multicam sync 6 cams, A/B-roll classification, narrative rough cuts, NLE export.
- auto-editor 4,523★: motion-based dead-space detection, exports Premiere XML/FCPXML/Resolve.
- burningion/video-editing-mcp 279★: OTIO export into DaVinci Resolve, semantic video search (cloud).
- Descript: API early access, NO MCP server (surprising gap); generative jump-cut smoothing, Overdub.
- OpusClip: official opus-skills for Claude Code — vendor moving into coding-agent surface.
- Shotstack: JSON timeline → cloud render; "rendering is the hardest layer... infrastructure problems not prompting problems".
- Hyperframes itself had 34,023 stars at snapshot (HeyGen) - a tailwind for Kinocut.
- Velorn 283★: ComfyUI-orbit desktop AI video workstation.

FEATURES NOBODY NAILED (snapshot discourse): 1) end-to-end brief→final-cut on real footage; 2) narrative coherence at length; 3) taste/context judgment; 4) non-linear iterative creative loop + partial-failure handling; 5) self-verification combining metric QC + vision QC + narrative QC; 6) rendering-as-infrastructure; 7) official vendor MCPs in video editing; 8) a HITL review surface non-technical humans can watch (Kinocut still lacks it); 9) C2PA provenance signing in a video MCP. Re-verify competitor and regulatory claims before publication.
