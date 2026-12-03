# Risk register: SharePoint Manager scanner identity and permissions

A starting list for your organisation's own risk assessment. Copy it into your records, add an **Owner** and a **Status** column, and add risks of your own. Keep the filled-in register out of this repository.

**Scope:** the user-assigned managed identity `id-spm-scanner`, its read-only Microsoft Graph and SharePoint application permissions, the Azure resources that can run code as that identity, and the data the tool stores.
**Method:** likelihood × impact matrix (Low/Medium/High → Low/Medium/High/Critical). The levels are "before" and "after" mitigation.

## Summary

The main risk is the scope of `Sites.Read.All`. It is read-only, but it can read **every file's content** in every SharePoint site and OneDrive in the tenant, and Microsoft Graph has no "metadata-only" permission. The scanner never downloads content, but **anyone who can run code as the identity gets that read access too.** So the Azure RBAC on the scanner's resource group is as sensitive as the Graph consent. Most mitigations below address that.

**Since v0.3:**
- **The scanner** still can't change content: no write permission.
- **The dashboard** can move flagged files to the recycle bin, but only as the signed-in operator, through delegated Graph with that person's own SharePoint rights.
- **New risks:**
  - an operator moving the wrong files (R16)
  - the dashboard being abused to delete files (R17)
- Deletion goes only to the recycle bin, so every action can be undone for 93 days.

**Since v0.5 (proposed):** old versions can be trimmed, which deletes them permanently. Only a SharePoint admin does it, with a reviewed script and a change record; the tool only plans (R24–R25).

**Since v0.4:** the dashboard can also merge duplicates: each copy it moves to the recycle bin is replaced by a link to the kept copy. New risks: links that don't work for some people (R22), and the link upload being abused to write content (R23).

## Risk register (prioritised)

| # | Risk | Cat. | L | I | Before | Mitigation | After |
|---|------|------|---|---|--------|------------|-------|
| R1 | **Code execution as the identity.** Someone with Contributor/Website Contributor on the Function App, or *Managed Identity Operator* on the identity, deploys code or attaches the identity to another resource and reads tenant-wide content. | Security | M | H | **High** | Dedicated resource group. Standing access: only `Reader`. Write roles only through PIM (eligible, approval, 4 h max). No *Managed Identity Operator* assignments. Disable basic-auth publishing (FTP/SCM). Deploy only from the pipeline. Delete lock on the RG. Sentinel rule for role assignments and code deployments on the RG. Before deploying, check the subscription for anyone else who can assign roles or change the code, pipelines and automation included. Alerts on role assignments and federated credentials in the RG, and on any write to the code package. | Medium |
| R2 | **Compromise of the scanner's token or runtime** (e.g. a vulnerable dependency) used to exfiltrate SharePoint content. | Security | L | H | **Medium** | No inbound HTTP triggers on the scanner app. Locked dependency versions plus Dependabot. Outbound traffic only to Graph, SharePoint and Azure endpoints (hardening option: VNet + NAT/firewall allow-list). **Graph activity logs** to Sentinel with rules: any non-GET call, any `/content` download, any `/personal/` (OneDrive) URL, request volume > 3× baseline. `AADManagedIdentitySignInLogs` to Sentinel. Note: **Conditional Access for workload identities doesn't cover managed identities**, so these are detective controls, and Graph activity logs can lag up to 2 h. | Low–Medium |
| R3 | **Over-permissioning:** `Sites.Read.All` (Graph + SharePoint) grants content read although only metadata is needed. | Compliance | H | M | **High** | No metadata-only permission exists. `Files.Read.All` is no narrower for content, and it can't enumerate sites. `Sites.Selected` was evaluated: it can't enumerate sites and needs a grant per site from an admin with `Sites.FullControl.All` (every site, plus every new one), so it isn't practical (see [ADR-001](../adr/ADR-001-scanner-compute-and-identity.md)). Accept, with R1/R2 compensating controls. Re-review yearly or when Microsoft ships a narrower scope. | Medium |
| R4 | **Personal data in Log Analytics.** File names and URLs of flagged files may contain people's names and, depending on the organisation, special-category (Art. 9) hints. | Compliance | M | H | **High** | Data minimisation ([architecture §6](../architecture.md#6-gdpr-data-inventory)): names and URLs **only for flagged files**, never for the general inventory. No user identities stored. 90-day table retention. Dashboard limited to a named security group. Table-level read access. No file names in Teams alerts or Application Insights logs. ROPA/DPIA entry reviewed by the DPO before go-live. | Low |
| R5 | **`Reports.Read.All` reach:** it can read *all* Microsoft 365 usage reports (mail, Teams, OneDrive per-user activity), and per-site use would require turning report concealment off tenant-wide (concealment hides Site IDs too). | Compliance | M | M | **Medium** | **Avoided: the permission isn't requested** (O1/D11). The stale check uses content activity instead of page views. If it's added later: DPO decision on concealment, allow-list on the two SharePoint report endpoints, and a Graph activity log rule for any other `/reports/` path. | n/a |
| R6 | **Closed: `GroupMember.Read.All` reach.** The scanner no longer reads site owners, so this permission isn't requested. An identity granted it earlier should have it removed. | Compliance | – | – | – | Permission removed | – |
| R7 | **The scanner modifies or deletes content.** | Operational | L | H | **Medium** | Technically impossible: the scanner has no write scopes. The code adds a second layer: the HTTP client permits only `GET` (and `POST /$batch` whose inner requests are all `GET`). A test suite asserts this. Dashboard actions are separate (R16–R19). | Low |
| R8 | **Wrong permission granted at consent time** (e.g. `Sites.ReadWrite.All` instead of `Sites.Read.All`). | Security | L | H | **Medium** | Grant via a reviewed script with hard-coded app-role IDs. A post-grant verification step lists all app-role assignments and compares them with the approved list. A second admin reviews the output (four-eyes). | Low |
| R9 | **Misleading insights** (missed deletes after delta-token expiry, report lag of ~48 h, version history not counted in file sizes) leading to wrong clean-up decisions. | Operational | M | M | **Medium** | Resync with mark-and-sweep on token expiry. "Data freshness" shown on every dashboard tile. Site storage taken from SharePoint's own figures, not summed file sizes. Weekly reconciliation of inventory against quota. The tool only *flags*: people decide, in SharePoint. | Low |
| R10 | **Scanner consumes SharePoint throttling budget** and slows other integrations. | Operational | L | M | **Low** | Bounded concurrency. Honour `Retry-After` and `RateLimit-*` headers. Decorated User-Agent. Baseline scheduled at night. Measured RU use in the run log. | Low |
| R11 | **Teams Workflows webhook URL leaks:** anyone with the URL can post fake alerts to the channel. | Security | L | L | **Low** | URL stored only in Key Vault. Read only by the Logic App's identity. Rotate yearly or on suspicion. | Low |
| R12 | **Dashboard exposure:** the web app is reachable from the internet. | Security | L | M | **Low** | Entra sign-in (Easy Auth, single tenant) with *assignment required* to one security group, **plus an app-role check in code**, because Global Administrators bypass "assignment required". Covered by the user Conditional Access baseline (MFA). Read-only queries with fixed KQL, so no user-supplied query text. The dashboard identity has Log Analytics Data Reader on the SPM tables only. | Low |
| R13 | **Cost overrun** (e.g. far more media files than estimated, so large daily findings snapshots). | Financial | L | L | **Low** | Daily ingestion cap on the workspace. Budget alert on the RG. Ingestion volume tracked in the run log. | Low |
| R14 | **Platform deprecations** (e.g. the legacy HTTP Data Collector API, Teams O365 connectors, Linux Consumption plan). | Strategic | M | L | **Low** | Use only current APIs (Logs Ingestion API, Workflows webhooks, Flex Consumption). Dependencies tracked in the runbook. Yearly review. | Low |
| R15 | **Ownership gap:** only one person understands the tool, and alerts go unanswered. | Operational | M | M | **Medium** | Runbook. Health alerts (no successful run in 3 h). Second admin trained. Alerts go to a shared channel and mailbox, not a person. | Low |

### Added in v0.3 and v0.4 (dashboard actions, recycle bins, merging duplicates)

| # | Risk | Cat. | L | I | Before | Mitigation | After |
|---|------|------|---|---|--------|------------|-------|
| R16 | **An operator moves the wrong files**: a bulk selection or a misread filter, including files someone still needs. | Operational | M | H | **High** | Recycle bin only: restorable for 93 days, permanent delete blocked in the backend. Confirm dialog with file list and total. Type the count from 10 files. Max 50 per action. eTag check skips files changed since the scan. The last copy of a duplicate is protected. Results grouped by reason. Small, reviewed SPM.Operator group (D12). | Low |
| R17 | **The dashboard is abused as a delete tool** (stolen session, CSRF, XSS). | Security | L | H | **Medium** | The API accepts only finding ids, resolved server-side, never raw drive or item ids. The backend allows only `DELETE /drives/{id}/items/{id}`. Anti-CSRF header + SameSite cookies. All data rendered as text, never HTML. Strict CSP. Conditional Access: MFA and a compliant device for the operator group. Sentinel rule on `SPM_Actions_CL` volume. | Low |
| R18 | **Insider misuse** by an operator. | Security | L | M | **Low** | Operators act with their own SharePoint rights only, never more. Every action is logged with their identity (`SPM_Actions_CL`, 1 year) and in Purview audit (⚠ pilot: confirm the identity in audit). Quarterly access review. | Low |
| R19 | **Retention conflicts**: deleting records, or expecting storage back from retained files. | Compliance | M | M | **Medium** | SharePoint itself blocks record-labelled files. Retained files keep a copy in the Preservation Hold Library, so storage doesn't drop. The UI states both outcomes per file. | Low |
| R20 | **Second-stage recycle bin can't be read** with app-only `Sites.Read.All` (undocumented), tempting a broader scanner permission. | Compliance | M | L | **Low** | Test in the pilot. If it is refused, show first stage only and report the gap. **No permission escalation without a new change request.** | Low |
| R21 | **Personal data in the action log** (operator UPN, file names). | Compliance | H | L | **Medium** | Needed for accountability. 1-year retention, readers limited to the operator group and Security. Listed in the ROPA. | Low |
| R22 | **A merged copy's link doesn't work for its users** (v0.4): they lack access to the kept file's site, or the kept file is later moved or renamed. | Operational | M | M | **Medium** | Cross-site merges need an extra confirmation (D16). The copy is restorable from the recycle bin for 93 days. The dialog says that moving or renaming the kept file breaks the links. Pilot: a rename-proof link format. | Low |
| R23 | **The link upload is abused to write content** (v0.4). | Security | L | M | **Low** | The backend builds the `.url` name and content itself from two finding ids; the client sends no file content. Conflict behaviour `fail`, so nothing is overwritten. The link is removed if the copy can't be moved. Same CSRF, CSP and Conditional Access controls as R17. | Low |

### Added in v0.5 (version trimming, proposed)

| # | Risk | Cat. | L | I | Before | Mitigation | After |
|---|------|------|---|---|--------|------------|-------|
| R24 | **The wrong site or library is trimmed**, or with the wrong rule: old versions are gone for good. | Operational | L | H | **Medium** | One site or library per run, never tenant-wide. Preview and `-WhatIf` first; optional SharePoint report. `Run` needs a change record and a typed site URL and library name. The default rule is the standard (10); a lower number needs its own reason. A second admin reviews the plan and the script's SHA-256. OneDrive and non-site links are refused. Microsoft 365 Backup, where licensed, is the only way back | Low |
| R25 | **Versions that must be kept are deleted** (records, legal or financial retention, investigations). | Compliance | L | H | **Medium** | Retention policies, eDiscovery holds and record labels keep their versions even during a trim (SharePoint sets an expiry instead). Before trimming a site with such content (for example finance or HR), the DPO or records owner agrees in the change record. Trims are logged in Purview audit and in the change record | Low |

### Added in v0.6 (archiving, costs, more checks; proposed)

| # | Risk | Cat. | L | I | Before | Mitigation | After |
|---|------|------|---|---|--------|------------|-------|
| R26 | **A site that people still need is archived**, so they can't open it. | Operational | M | M | **Medium** | Only sites without content changes for 6 months are listed. The owners agree first and a change record is approved. One site per run, a typed site URL, a second admin. Reactivation within 7 days is instant and free; later it takes up to 24 hours | Low |
| R27 | **Archive or storage charges come as a surprise.** | Financial | M | L | **Low** | Archive storage is charged only above the quota. A budget alert on the Azure subscription that carries pay-as-you-go billing. The Archive page shows list prices with their date; your organisation's own prices are checked before a decision | Low |
| R28 | **An approved exception hides content that should be cleaned up.** | Compliance | L | M | **Low** | Exceptions live in the organisation's private deployment repository (`SPM_EXCEPTIONS_FILE`) and change only by reviewed pull request with a change record. Each expires within 2 years. Approved files stay visible under their own filter, and the run log notes expired ones | Low |
| R29 | **Check C2 reads the wrong thing or costs too much**: the newest version listed may not be the current file, and reading versions adds requests. | Operational | M | L | **Low** | Pilot 17 checks the newest-version assumption. At most 1 000 files a day, only files of 50 MiB or more, within the run budget and the rate limiter. The guard allows only id, size and date of each version | Low |

### Added with the dashboard's component library (HeroUI v3)

| # | Risk | Cat. | L | I | Before | Mitigation | After |
|---|------|------|---|---|--------|------------|-------|
| R30 | **A compromised or broken npm dependency** reaches the dashboard (React, HeroUI, React Aria, Tailwind, the icon package and their dependencies). | Security | L | H | **Medium** | Exact versions in `package.json`, `package-lock.json` with integrity hashes, `npm ci` in the pipeline. Updates are deliberate and reviewed, with `npm audit` and a release-notes check. Everything is bundled at build time: no runtime CDN, and a `self`-only Content Security Policy. The dashboard has no write permissions beyond the approved actions, which run with the signed-in operator's own rights | Low |

## Residual risk statement

After mitigation, the highest remaining risks are **R1 and R3 (Medium)**. Both come from tenant-wide read scope that Microsoft Graph doesn't let us narrow. Approving the change means accepting that residual risk, on the condition that the PIM, deployment and logging controls in R1/R2 are in place **before** consent is granted.

## Pre-consent conditions (must be true before the Graph/SharePoint grant)

1. The resource group exists with PIM-only write access and a delete lock (R1).
2. Basic-auth publishing is disabled on the Function App (R1).
3. Graph activity logs (needs Entra ID P1/P2) and `AADManagedIdentitySignInLogs` flow to Sentinel through Entra diagnostic settings, which a Security Administrator enables. The four detection rules in R2 are enabled. See the [api-verification](../api-verification.md) log.
4. The DPO has reviewed the GDPR data inventory (R4).
5. The grant script has been reviewed by a second admin (R8).
