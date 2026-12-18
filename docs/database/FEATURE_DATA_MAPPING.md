# PRISM 30-Feature Database Coverage Matrix

> **Authoritative Mapping Location:** The canonical feature-to-database mapping aligned 1-to-1 with all 30 authoritative feature specifications in [`../features/`](../features/README.md) now lives at [`../FEATURE_DATA_MAPPING.md`](../FEATURE_DATA_MAPPING.md).
>
> Summary at **Schema Version 5** (67 physical tables = 3 legacy + 64 `prism_*`, 1 derived VIEW `prism_knowledge_graph_edges`, 51 composite indexes, exact 4 legacy triggers):
> - **27 / 30 specifications** (`01`–`23`, `25`, `28`–`30`): **Fully supported** at the database layer (including V5 columns for #25 Consent-Based Preference Learning and #28 Change-Aware Reoptimization observability).
> - **1 / 30 specifications** (`24` Advanced Ranking & ML): **Partially supported** (offline ranking cases & experiment telemetry ready; trained ML artifacts intentionally deferred).
> - **2 / 30 specifications** (`26` Live Multi-Supplier Connectivity, `27` Experience Reality Check live weather/crowd feeds): **Requires external data** (adapter contracts, non-secret supplier registry, activity requirements, and time-bounded `prism_contextual_observations` ready; external third-party APIs intentionally out of scope).
>
> See [`../FEATURE_DATA_MAPPING.md`](../FEATURE_DATA_MAPPING.md) for the complete 30-row table with per-specification links, tables/views, persistence modes, and product implementation status.
