# DocPrep docs

The [project README](../README.md) owns quick start and status.

| Need | Read |
| --- | --- |
| Quick start, commands, status | [README](../README.md) |
| Agent flow, source grounding, trust boundaries | [architecture.md](architecture.md) |
| Ordered onboarding, worked provenance and safe extension | [developer-guide.md](developer-guide.md) |
| Provider/privacy/logging contracts and troubleshooting | [operations.md](operations.md) |
| Independent scoring and offline/live status | [evaluations.md](evaluations.md) |
| Foundation vs deferred phases, acceptance areas | [roadmap.md](roadmap.md) |
| Runtime and optional dependency groups, license caveats | [dependencies.md](dependencies.md) |
| Implemented settings loader and lookup order | [README](../README.md#implemented-configuration-boundary) |
| Standalone provider/query check, credentials, safe output and errors | [README](../README.md#standalone-endpoint-checker) |
| Explicit provider/threshold/preset configuration example | [docprep.yaml](../docprep.yaml) |

Phase 0–1 is implemented and passed its live acceptance test once, on synthetic
documents. Keep Git-ignored task plans in
`plan/<task>/`; move durable decisions into `decisions/`.
