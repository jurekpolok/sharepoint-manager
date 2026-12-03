# ADR-002: State and analytics storage

**Status:** Proposed
**Date:** 2026-10-26
**Deciders:** M365 service owner, Security, DPO

## Context

The scanner needs two kinds of storage:

1. **Mutable state.** Delta cursors per library, plus a compact index of millions of items. Delta deletes arrive without a name, so the index supplies size and extension. The state also holds per-library counters, open findings, and a hash index for duplicates.
2. **Analytics history.** Storage trends, change summaries, findings snapshots and run logs, queried by a dashboard, alert rules and, as requested, Microsoft Sentinel workbooks and analytics rules.

The GDPR constraint is to store only what each check needs.

## Decision

- **Azure Table Storage** holds the mutable state: `sites`, `drives`, `items`, `findings`, `hashes`. Access is identity-only and shared keys are disabled.
- A **dedicated Log Analytics workspace `law-spm`** holds the analytics: DCR-based custom tables (`SPM_*_CL`, Analytics plan), written through the **Logs Ingestion API** with a `kind: Direct` DCR (no DCE).
- Sentinel reaches it through cross-workspace queries.
- The baseline writes **no per-file rows** to Log Analytics.

## Options considered

### Option A: Table Storage + Log Analytics (chosen)

| Dimension | Assessment |
|---|---|
| Complexity | Medium (two stores) |
| Cost | Tables: pennies at ~3 GB. Log Analytics: ~0.5–2.5 GB/month |
| Scalability | Tables: millions of point upserts. Log Analytics: easily handles this volume |
| Team familiarity | KQL and Sentinel are already used |

**Pros:**
- Each store does what it's good at.
- KQL gives alerts, workbooks and Sentinel for free.
- Per-table retention: 90 days for file names, 2 years for aggregates.

**Cons:**
- Duplicate groups need a periodic scan of the `hashes` table, which is bounded because only files ≥ 50 MB are indexed.
- Two stores to secure.

### Option B: Log Analytics only

**Pros:** one store.

**Cons:**
- Append-only. "Current state" of every file means `arg_max` over the full history, and once the baseline ages past retention the state is lost.
- Deletes can't be attributed to a size without the previous row, which may have expired.
- Storing every file row (2–5 M) means storing names for **all** files, which fails data minimisation.

**Rejected.**

### Option C: Azure SQL Database (serverless)

**Pros:** relational queries (duplicates with `GROUP BY`), updates in place.
**Cons:** more cost (from ~€5–15/month, with auto-pause latency), schema migrations, and still needs a feed into Log Analytics for Sentinel and alerts. A reasonable alternative if ad-hoc SQL reporting becomes a need.

### Option D: Azure Data Explorer / Fabric Real-Time Intelligence

**Pros:** excellent at large-scale analytics, and KQL as well.
**Cons:** cluster or capacity cost far above our volume. Sentinel and Azure Monitor alerts work most naturally on Log Analytics. Overkill at the sizing example (10 TB, ~5 M items).

### Option E: Microsoft Graph Data Connect (SharePoint Files dataset)

**Pros:** full inventory without crawling, and suited to very large tenants.

**Cons:**
- sinks need **service-principal** auth (not a managed identity), so a certificate has to be managed
- billed per 1,000 objects, with ~45 min overhead per run
- not near-real-time

Keep it as the growth path (> 20 M items).

### Workspace sub-decision: dedicated workspace vs the existing Sentinel workspace

- **Dedicated (proposed default, D4):**
  - RBAC is isolated: the dashboard can't see security logs, and vice versa
  - its own retention
  - no Sentinel per-GB surcharge
  - Sentinel queries it cross-workspace, and workbooks and analytics rules support that
- **Existing Sentinel workspace:** one place to look, at the cost of a Sentinel charge on this volume and table-level RBAC to keep the dashboard identity away from security tables. Supported by the same Bicep through a parameter.

## Trade-off analysis

The deciding factors were mutable state and data minimisation. A compact, name-free index in Tables lets us report deletes and keep counters correct while storing file names **only for flagged files**. Log Analytics then stays small, cheap and queryable for every consumer the brief names.

## Consequences

- **Easier:**
  - alerts and Sentinel use the same tables
  - retention per data class
  - cheap state at millions of rows
- **Harder:** two stores to back up and secure. For a reset, the runbook covers both (delta reset = Tables only; Log Analytics history is kept).
- **Revisit:**
  - move to SQL if ad-hoc relational reporting is needed
  - move to Graph Data Connect beyond ~20 M items

## Action items

1. [ ] Bicep: storage account (shared key off), Log Analytics workspace, custom tables with schema and retention, DCR `kind: Direct` with one stream per table.
2. [ ] Scanner: table repository layer with batch upserts (≤ 100 per partition), hex-encoded hash keys.
3. [ ] Daily-cap and budget alert on the workspace.
