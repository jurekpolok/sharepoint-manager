# ADR-001: Scanner compute and identity

**Status:** Proposed
**Date:** 2026-10-26
**Deciders:** M365 service owner, Security, Azure subscription owner

## Context

We need a scheduled, read-only scanner for a tenant of a few hundred SharePoint sites (the sizing example: 250 sites, 10 TB, an estimated 2–5 M items). It runs Graph delta queries per library, and SharePoint REST for the few things Graph lacks. The constraints:

- every scheduled run must be short
- it uses a managed identity, with no secrets
- the code must be testable
- it must handle throttling (429/503 + Retry-After) and resume a long baseline across runs

The team already uses Azure Functions tooling, PowerShell and Python.

## Decision

- **Host:** an **Azure Functions app on the Flex Consumption plan**, in **Python 3.12**, with two timer triggers (hourly, daily; UTC).
- **Identity:** a **user-assigned managed identity** `id-spm-scanner`.
- **Run model:**
  - one run at a time (blob lease)
  - bounded in-process concurrency (4 libraries)
  - a 10-minute time budget per run
  - checkpoints saved after every delta page
- **Not used:** queue fan-out and Durable Functions.

## Options considered

### Option A: Azure Functions, Flex Consumption, Python (chosen)

| Dimension | Assessment |
|---|---|
| Complexity | Low–Medium |
| Cost | < €5/month at ~25 short runs/day |
| Scalability | Plenty. Concurrency is capped on purpose for throttling |
| Team familiarity | Functions Core Tools already installed; Python used in other tools |

**Pros:**
- GA, and the current recommended serverless plan.
- Timer triggers supported.
- Default timeout 30 min, max unbounded.
- Python 3.10–3.14.
- Managed identity, identity-based host storage.
- Available in most European regions, among them Norway East, Sweden Central, North Europe and West Europe.
- pytest-based unit tests.
- Official SDKs for Logs Ingestion and Table Storage.

**Cons:**
- No `WEBSITE_TIME_ZONE`, so schedules are in UTC.
- OneDeploy only.
- No deployment slots.
- One app per plan.

### Option B: Azure Automation runbook (PowerShell 7.4/7.6)

| Dimension | Assessment |
|---|---|
| Complexity | Medium |
| Cost | Low (per-minute job pricing) |
| Scalability | 3-hour fair-share limit per cloud job; limited parallelism |
| Team familiarity | High for PowerShell |

**Pros:**
- Familiar to M365 admins.
- Managed identity is the default.
- Microsoft.Graph PowerShell module available.

**Cons:**
- Python is **3.10 only**.
- Harder unit testing (Pester is possible but less ergonomic).
- Module cold starts.
- Weaker async concurrency.
- Logs Ingestion needs hand-rolled REST.
- Sandbox jobs aren't restarted after the 3 h limit.

### Option C: Container Apps Job (scheduled)

| Dimension | Assessment |
|---|---|
| Complexity | Medium–High (image build, registry) |
| Cost | Low compute + container registry |
| Scalability | Good, no timeout concerns |
| Team familiarity | Lower |

**Pros:** full runtime control, any language.
**Cons:** more moving parts (registry, image pipeline, image vulnerability management) for no functional gain.

### Identity sub-decision: user-assigned vs system-assigned managed identity

- **User-assigned (chosen):**
  - created and consented once, before code exists
  - survives app rebuilds
  - a stable object id for detection rules
  - risk: anyone with *Managed Identity Operator* could attach it elsewhere → nobody holds that role
- **System-assigned:** lifecycle tied to the app, so re-creating the app means re-consent and a new change.

### Permission sub-decision: Sites.Read.All vs Sites.Selected

- **`Sites.Selected` was rejected.** It can't enumerate sites (getAllSites, `/sites` and search all exclude it), and every per-site grant needs an admin with `Sites.FullControl.All`. That is one grant per site, hundreds in a large tenant, and new sites stay invisible until someone adds a grant.
  - **To revisit:** a grant script and a site list could replace discovery, and would put OneDrive and any excluded site beyond the identity's reach (R3). That only works if the scanner's other requests work under `Sites.Selected`, which [sites-selected-test.md](../sites-selected-test.md) tests with a one-site test app.
- **`Files.Read.All` doesn't help.** It is documented as least privileged for delta only, but it can't discover sites, so it doesn't replace `Sites.Read.All`.

## Trade-off analysis

Option A trades a few platform limitations (UTC schedules, no slots) for testability, low cost and a well-supported Python SDK stack. That matters because the hard parts of this system are correctness logic: delta cursors, resync, mark-and-sweep, throttling. Those are best covered by unit tests with recorded Graph responses. Option B would be quicker to prototype for a PowerShell-first admin, but it gets expensive to keep correct.

The single-run, bounded-concurrency model keeps request rates predictable. Flex can scale out queue-triggered functions to many instances, and that would make SharePoint throttling unpredictable.

## Consequences

- **Easier:**
  - deterministic throttling behaviour
  - simple ops (one app, two timers)
  - tests in CI
- **Harder:**
  - the baseline takes several hourly runs (mitigated by "catch-up mode" on the first night)
  - schedules are in UTC
- **Revisit:** at > 20 M items, consider Graph Data Connect for the inventory and keep delta for alerts.

## Action items

1. [ ] Bicep: Flex plan + app, user-assigned MI, identity-based `AzureWebJobsStorage`, basic auth disabled.
2. [ ] `grant-permissions.ps1` / `revoke-permissions.ps1` with fixed app-role ids + verification output.
3. [ ] Scanner skeleton: GET-only client, time budget, lease, checkpointing. Tests first for cursor and resync logic.
