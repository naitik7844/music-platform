# Architecture decision records

ADRs capture decisions that are expensive to reverse or that shape several parts of the system.
They record context, the decision, and its consequences. The current state of the system is still
described in [docs/architecture.md](../architecture.md).

| ADR | Title | Status | Implemented in |
| --- | --- | --- | --- |
| [0001](0001-monorepo-and-client-strategy.md) | Monorepo and client strategy | Accepted | Phase 1 |
| [0002](0002-open-catalogue-and-licence-gate.md) | Open-licensed catalogue with a licence gate | Accepted | Policy in Phase 1; gate in Phase 2 |
| [0003](0003-opaque-sessions-and-client-storage.md) | Opaque server-side sessions and per-client storage | Accepted | Phase 3 |
| [0004](0004-hls-and-licence-gated-offline.md) | HLS streaming and app-managed offline downloads | Accepted | Phase 2 (pipeline), Phase 4 (offline) |

## Adding an ADR

1. Copy the structure of an existing record and number it sequentially.
2. Set status to `Proposed` and open a pull request.
3. On merge, maintainers set the status to `Accepted` (or close the pull request with the reason
   for rejection). Superseded decisions keep their file and link to the replacement.
