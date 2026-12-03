## Change request: read-only managed identity and Azure resources for SharePoint Manager

A template. Copy it into your organisation's change process, fill in the blanks, and strike the optional features you don't turn on. Keep the filled-in copy in your own records, not in this repository.

**Requester:** _(name)_ · **Date:** _(date)_ · **Priority:** _(priority)_
**Status:** Draft
**Related:** [architecture](../architecture.md) · [risk register template](risk-register.md) · [API verification log](../api-verification.md)

### Description

Create a dedicated Azure resource group with a scheduled, **read-only** SharePoint inventory scanner (Azure Functions), its state store, a dedicated Log Analytics workspace, alert rules and a small internal dashboard. Create a **user-assigned managed identity `id-spm-scanner`** and grant it these **read-only application permissions**:

| # | API | Permission | Type | Why |
|---|-----|-----------|------|-----|
| P1 | Microsoft Graph | `Sites.Read.All` | Application | Enumerate sites and libraries, run delta queries for file metadata, read library quota |
| P3 | SharePoint (Office 365 SharePoint Online) | `Sites.Read.All` | Application | SharePoint REST: library versioning settings, site storage, last user modification. Graph has none of these |

No write permission, no `*.ReadWrite.*` and no `FullControl` scope is requested.

`Reports.Read.All` (O1) and `LicenseAssignment.Read.All` (O2) are **not** requested. The reasons are in [architecture §8.1](../architecture.md#81-scanner-identity-id-spm-scanner-user-assigned-managed-identity): with concealment on, the usage report hides Site IDs, and tenant quota comes from a config value instead.

The dashboard gets a **separate** system-assigned identity. It can read only the SPM tables in Log Analytics and has no Graph permissions.

### Optional features (strike the ones you don't turn on)

**Dashboard actions and recycle bins (v0.3):**
- The scanner also reports recycle-bin size per site, split into first and second stage, with the same read-only permissions (SharePoint REST `GetRecycleBinItems`).
- Members of a new **SPM.Operator** group can move flagged files to the recycle bin from the dashboard. The dashboard's app registration gets **delegated** Microsoft Graph `Files.ReadWrite.All`, so every action runs with the operator's own SharePoint rights. No app-only write permission is added. Permanent delete and emptying recycle bins are not offered.
- Extra approvals: Security reviews R16–R21. The DPO approves the action log (`SPM_Actions_CL`, operator identity, 1 year).
- Communication: site owners are told that IT may move large or misplaced files to their site's recycle bin, and how to restore them within 93 days.

**Merge duplicates into one (v0.4):**
- One copy is kept, and each other copy is replaced by a link with the same name that opens the kept file. Design: [architecture section 16.5](../architecture.md#165-merge-duplicates-into-one-v04). Defaults to confirm: D15 and D16.
- No permission added, but one more kind of write: creating a `.url` link file, built by the backend from two finding ids.
- Extra approvals: Security reviews R22–R23 and the new backend call.
- Communication: duplicates may be replaced by links to one kept copy; the copies can be restored for 93 days; links pasted elsewhere to a copy will break.

**Version trimming by an admin, planned in the dashboard (v0.5):**
- Old file versions can be trimmed to your version standard (D17), one site or library at a time, by a SharePoint Administrator with the reviewed script `infra/trim-versions.ps1` (D18). The dashboard only plans. Design: [architecture section 16.6](../architecture.md#166-version-trimming-v05-proposed).
- Trimmed versions are **deleted permanently**. Each trim needs its own change record; the site owner agrees, and for sites with records or legal holds, the DPO or records owner too.
- Extra approvals: the M365 service owner and the DPO approve the procedure; Security reviews R24–R25.

**Archiving, storage costs and four read-only checks (v0.6):**
- Inactive sites can be archived with Microsoft 365 Archive, one site at a time, by a SharePoint Administrator with `infra/archive-sites.ps1` (D20). Design: [architecture section 16.7](../architecture.md#167-archiving-and-storage-costs-v06-proposed).
- Four read-only checks: files with many old versions (C2), approved exceptions (C4, D21), unusual growth per site with an alert (C7), and storage in no site, in the admin's storage script (C8). No permission added.
- Your organisation's version limit for new libraries (D19), set by a SharePoint admin.
- Extra approvals: the M365 service owner (procedure, D19–D21), the Azure subscription owner (archive billing), the DPO (the new data inventory rows: none hold names), and Security (R26–R29).

### Business justification

- **Cost and capacity:** the tenant holds _(size)_ in _(number)_ sites. Without visibility we can't tell which content (video, disk images, archives, PST, duplicates, version history) drives storage growth, so we risk buying storage we don't need.
- **Governance:** find stale sites and libraries whose version limit differs from our standard (_(number)_ major versions, `SPM_VERSION_STANDARD`).
- **Early warning:** Teams and email alerts before the tenant storage quota is reached, and when unusual growth or very large uploads happen.
- **Safety:** a scheduled read-only tool replaces ad-hoc admin scripts run under personal admin accounts.

### Impact analysis

| Area | Impact | Details |
|------|--------|---------|
| Users | None | No change to SharePoint content, sharing or settings. No user-facing component except the internal dashboard for the named admin group. |
| Systems | Low | New Azure resource group (Function App, storage, Log Analytics, Logic App, App Service, Key Vault). Read-only Graph and SharePoint API traffic, throttled and scheduled, with the baseline running at night. |
| Security | Medium | A new non-human identity with tenant-wide **read** scope. Compensating controls in the [risk register](risk-register.md) R1–R3. |
| Privacy (GDPR) | Low–Medium | File names and URLs stored **only for flagged files**, 90-day retention. No user names, emails or file content stored. Needs a ROPA/DPIA entry ([architecture §6](../architecture.md#6-gdpr-data-inventory)). |
| Processes | Low | New weekly review of findings by M365 admins. Clean-up stays a manual decision in SharePoint. |
| Cost | Low | See [architecture §10](../architecture.md#10-cost-estimate) for an estimate; check prices for your region and agreement. Graph activity log ingestion into Sentinel is measured separately. |

### Risk assessment (top items; full list in the [risk register template](risk-register.md))

| Risk | Likelihood | Impact | Mitigation |
|------|-----------|--------|------------|
| Someone runs code as the identity and reads all content | M | H | PIM-only write access to the RG, basic auth disabled, pipeline-only deploys, no Managed Identity Operator, Sentinel rules on RG changes |
| Token or runtime compromise used for exfiltration | L | H | No inbound endpoints, Graph activity log rules (non-GET, `/content`, OneDrive paths, volume spikes) |
| Wrong permission granted | L | H | Scripted grant with fixed app-role IDs, post-grant verification, four-eyes |
| Personal data in logs | M | H → L | Minimisation, 90-day retention, group-restricted dashboard, DPO review |

### Implementation plan

| Step | Owner | Timeline | Dependencies |
|------|-------|----------|--------------|
| 1. Approve architecture, permission list and GDPR data inventory | M365 admin, Security, DPO | Day 0 | This CR |
| 2. Deploy RG, storage, Log Analytics, DCR, Function App (code disabled), Key Vault via Bicep | M365/Azure admin | Day 1 | Step 1 |
| 3. Configure PIM, delete lock, disable basic auth; enable Graph activity logs (needs Entra ID P1/P2) and `AADManagedIdentitySignInLogs` in Entra diagnostic settings; enable detection rules | Azure owner, Security Administrator | Day 1–2 | Step 2 |
| 4. **Grant app permissions P1 and P3** to `id-spm-scanner` with `grant-permissions.ps1`; capture and review output | Privileged Role Administrator (or Global Admin) + second admin | Day 2 | Step 3 (pre-consent conditions) |
| 5a. Deploy scanner code with `siteAllowlist` = 3–5 pilot sites; work through the [pilot validation list](../api-verification.md#pilot-validation-list) | Developer | Day 2–3 | Step 4 |
| 5b. Scan every site (`scanAllSites`); run the full baseline overnight; monitor run log, throttling and resyncs | Developer | Day 3–4 | Step 5a |
| 6. Deploy dashboard and alert rules; test alerts end-to-end | Developer | Day 4–5 | Step 5 |
| 7. Go-live review (code review, deploy checklist, runbook hand-over) | M365 admin + reviewer | Day 5–6 | Step 6 |

### Communication plan

| Audience | Message | Channel | Timing |
|----------|---------|---------|--------|
| Security team | New read-only service identity, controls, detection rules, where alerts land | Meeting + this CR | Before step 4 |
| DPO / privacy | Data inventory, retention, purpose limitation; ROPA entry | Email + doc review | Before step 4 |
| M365 admins | Dashboard access, weekly review routine, runbook | _(channel)_ | Step 7 |
| Service desk _(contact)_ | Awareness only: no user impact; who to contact | Email | Step 7 |

### Rollback plan

- **Trigger:** unexpected API behaviour, a detection rule firing on the identity, a privacy concern raised, or the identity's permissions no longer approved.
- **Steps:**
  1. Stop the Function App: `az functionapp stop -g rg-spm -n <app>`. This stops all scanning immediately.
  2. Remove the app-role assignments with `infra/revoke-permissions.ps1`.
  3. If decommissioning, delete the user-assigned identity and resource group. Purge Log Analytics data if the DPO requires it (table retention otherwise expires it).
- **Verification:** `Get-MgServicePrincipalAppRoleAssignment -ServicePrincipalId <id>` returns nothing. No new `SPM_RunLog_CL` rows. Graph activity logs show no calls from the identity after the rollback time.

### Approvals required

| Approver | Role | Status |
|----------|------|--------|
| _(name)_ | M365 service owner | Pending |
| _(name)_ | Security officer (identity and permissions) | Pending |
| _(name)_ | DPO (GDPR data inventory) | Pending |
| _(name)_ | Azure subscription owner (resources, cost) | Pending |
| _(name)_ | Global Admin / Privileged Role Admin (performs consent) | Pending |
