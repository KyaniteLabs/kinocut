# Directory status board

Public discovery surfaces for Kinocut. **Update this file when a directory changes.**  
Detailed history: [DIRECTORY_REBRAND_STATUS.md](DIRECTORY_REBRAND_STATUS.md).

Canonical facts: [`public_claims.json`](public_claims.json).

## Live board

| Surface | Role | Status (maintain) | Link |
| --- | --- | --- | --- |
| Product site | Marketing + GEO | Live | https://kinocut.dev/ |
| PyPI | Package | Live `kinocut` | https://pypi.org/project/kinocut/ |
| MCP Registry | Official MCP listing | Live id `tech.kyanitelabs/kinocut` | https://registry.modelcontextprotocol.io/v0/servers/tech.kyanitelabs%2Fkinocut/versions/latest |
| GitHub | Canonical source, contribution, CI, and releases | Live | https://github.com/KyaniteLabs/kinocut |
| Forgejo | Downstream mirror; automated sync cutover pending verification | Live but may lag until the cutover gate passes | https://git.kyanitelabs.tech/KyaniteLabs/kinocut |
| Glama | Directory / score | Recrawl / owner-auth & CAPTCHA gated | Track in rebrand ledger |
| Awesome MCP Servers | Curated list | PR #15050 closed 2026-10-21 (unmerged); re-check before new submission | Track in rebrand ledger |
| Docker MCP Catalog | Catalog | PR #4387 closed 2026-10-21 (stale pin) | Track in rebrand ledger |
| Smithery | MCPB-style | Blocked on native runtime gates | See MCPB.md |
| MCP.so / others | Aggregators | MCP.so #3098 closed; Protodex #26 closed; Agent-CoreX #2 open | Track in rebrand ledger |

## Release-time checklist

After every public package release:

1. Run `python scripts/verify_published_claims_live.py` (PyPI == `published_version`)  
2. Confirm Registry entry shows new version  
3. Update `published_*` counts in `public_claims.json` if the surface changed  
4. Run `pytest tests/test_public_claims.py`  
5. Spot-check kinocut.dev version language  
6. File or close directory tickets (Glama, Awesome, etc.)

## Agent instruction

When asked “is Kinocut listed on X?”, read this board and the rebrand ledger; do not invent “listed” without a live URL.
