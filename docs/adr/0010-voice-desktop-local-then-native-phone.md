# ADR-0010: Voice editing — desktop-local core first, then small local models, then a bounded native phone adapter

**Status:** Proposed by Product (KLH-279 V01, 2026-12-22) for Engineering/Security review in the kinocut PR that lands `docs/voice/`. Supersedes the sequencing in `docs/PLATFORM_PARITY.md` (pinned baseline `939aecc`); keeps its shared-processing-service and client-parity goals.
**Context:** spec §6 "Phone-specific work": the voice program changes the *order* of the parity plan, not its semantics. PLATFORM_PARITY emphasises a shared processing service with client parity (desktop first, other clients as adapters). The voice qualification ladder (C0 → L24 → L2.6 → P2.6) requires the complete workflow to run **on one desktop with outbound networking denied** before any phone claim, and forbids treating a phone-shaped browser view, a simulator, or remote control of a desktop as a phone qualification.

## Decision

1. **Desktop-local core first.** The conversation controller, removal compiler, preview/export binding, receipts and runtime QC run fully on one named desktop with networking denied (tier L2.6 on the reference desktop; tier L24 on a *different* named desktop because no 24B-A2B weights fit the reference host — see RUNTIME_MANIFEST). The desktop is the first "client" of the parity plan.
2. **Small local models before any phone work.** LFM2.5-2.6B (text) + separate local ASR/TTS components are the reasoning/speech stack; "reasoning-only local" earns no offline credit (spec §6). Phone work starts only after L2.6 passes.
3. **Native phone adapter is bounded and last.** The phone implements the same language-neutral capability/command/job/receipt contract (`kinocut/runtime/protocol.py` **(new)**) natively: private media import, local inference and speech, preview/encoding, persistence, cancellation, recovery, export-to-files. Desktop Python packaging, subprocess groups and hard-link assumptions are explicitly *not* the portability plan. Qualify one platform/device first; the other stays "unsupported" until measured.
4. **Common semantics across all tiers:** identical operation set, QC rules, receipt identity, execution-location disclosure (contract D8/D12). Clients differ only in transport and in the native adapter.

## Consequences

- `docs/PLATFORM_PARITY.md` gains a "Sequencing under the voice program" section pointing here; its shared-service design remains the desktop-internal shape (controller + kernels) that the native adapter mirrors.
- The support matrix (V07 output) states qualified desktop profiles first; the phone row reads "unqualified — no named device" until V08.
- Hardware facts recorded in V01: reference desktop RTX 2060 Max-Q 6 GiB / 15.7 GB RAM hosts L2.6 only; L24 host not yet named; no physical phone candidate in org inventory (concrete missing prerequisite, nonblocking).

## Compliance

Spec §6: "Retain common operation/QC/receipt semantics and explicit execution-location disclosure. Update the platform document so the two directions are reconciled." This ADR is that update's decision record; the document edit lands with `docs/voice/` in the voice-contract PR (Engineering-owned), reviewed by Security for the loopback/origin rules of the desktop web service.
