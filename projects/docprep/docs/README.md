# DocPrep docs

The [project README](../README.md) owns quick start and status.

| Need | Read |
| --- | --- |
| Quick start, commands, status | [README](../README.md) |
| Intended agent flow, source grounding, trust boundaries | [architecture.md](architecture.md) |
| Foundation vs deferred phases, acceptance areas | [roadmap.md](roadmap.md) |
| Runtime and optional dependency groups, license caveats | [dependencies.md](dependencies.md) |
| Provider profiles, thresholds, chunking (draft) | [docprep.yaml](../docprep.yaml) |

These docs summarize the supplied RAG Data Hygiene Agent implementation plan
(working name: "ragprep"). They describe intended behavior unless explicitly
identified as foundation setup. The original task plan remains external design
input, not a required file for using this checkout.

Add `evaluations.md` when evaluation work starts (inputs, metrics, model IDs and
settings, token use and cost per run). Keep Git-ignored task plans in
`plan/<task>/`; move durable decisions into `decisions/`.
