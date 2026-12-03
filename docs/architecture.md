# SharePoint Manager: architecture proposal

**Status:** the product's design. Each organisation approves its own deployment with its own change process ([change request template](templates/change-request.md)).
**Version:** 0.6
- **New in 0.3:** dashboard actions (move flagged files to the recycle bin), and recycle-bin size per stage. See [§16](#16-dashboard-actions-v03).
- **New in 0.4:** merge duplicates into one (keep one copy, replace the others with links to it). See [§16.5](#165-merge-duplicates-into-one-v04).
- **Proposed for 0.5:** version trimming, planned in the dashboard and run by a SharePoint admin with `infra/trim-versions.ps1`. See [§16.6](#166-version-trimming-v05-proposed).
- **Proposed for 0.6:** archiving inactive sites with Microsoft 365 Archive, planned in the dashboard and run by a SharePoint admin with `infra/archive-sites.ps1`, and what each way out of a full quota costs. Four more read-only checks: files with many old versions (C2), approved exceptions (C4), unusual growth per site (C7) and storage in no site (C8). See [§16.7](#167-archiving-and-storage-costs-v06-proposed).
**Who approves a deployment:** the organisation's M365 service owner, Security (identity and permissions), DPO (data inventory) and Azure subscription owner
**Companion documents:** [change request template](templates/change-request.md) · [risk register template](templates/risk-register.md) · [API verification log](api-verification.md) · [ADR-001 compute and identity](adr/ADR-001-scanner-compute-and-identity.md) · [ADR-002 storage](adr/ADR-002-state-and-analytics-storage.md) · [ADR-003 dashboard and alerting](adr/ADR-003-dashboard-and-alerting.md)

> Every API claim in this document was checked against Microsoft Learn on 2026-10-26. The [verification log](api-verification.md) gives the source per claim and marks what Microsoft **doesn't** document.
>
> Items marked **⚠ pilot** are undocumented behaviours. We measure them on 3–5 pilot sites before the full baseline and don't rely on them until then.
>
> The checks were AI-assisted, so re-read the linked pages before this goes to formal review.

---

## 1. Summary

- **Scanner:**
  - Azure Function App on the **Flex Consumption** plan, written in **Python 3.12**, with two timer functions: hourly and daily.
  - It authenticates as a **user-assigned managed identity** (`id-spm-scanner`) that has only read-only permissions.
  - No secrets, no inbound endpoints, every call a GET.
- **Incremental scanning:**
  - Microsoft Graph **delta queries per document library**.
  - The first pass is a full baseline, split across runs with saved checkpoints. After that, only changes are read.
  - An expired token (410) triggers a full resync with mark-and-sweep. A rolling 30-day reconciliation catches drift.
- **Storage:**
  - **Azure Table Storage** holds mutable state: delta cursors, a compact item index *without file names*, and findings.
  - A **dedicated Log Analytics workspace** holds history, snapshots and run logs, written through the **Logs Ingestion API** (DCR, no DCE).
  - Sentinel queries it cross-workspace.
- **Alerts:** Azure Monitor log search alert rules → action group (email) + Logic App → Teams **Workflows** webhook. The webhook URL is in Key Vault.
- **Dashboard:**
  - A small web app on App Service.
  - Entra sign-in, limited to one group plus an app-role check.
  - Its own identity, which can read **only the SPM tables**.
- **Permissions:** **three** read-only application permissions:
  - Graph `Sites.Read.All`
  - SharePoint `Sites.Read.All`
  - Two further permissions are optional and **not requested by default** ([§8](#8-identity-and-permissions-for-approval)).
- **Actions (v0.3):**
  - Operators can move flagged files to the recycle bin from the dashboard.
  - The action runs **as the signed-in admin**, through delegated Graph with their own SharePoint rights.
  - The scanner identity stays read-only, and no app identity gets write access.
  - Files are only ever moved to the recycle bin, never permanently deleted. See [§16](#16-dashboard-actions-v03).
- **Merging duplicates (v0.4):** an operator keeps one copy of a duplicate, and each other copy is replaced by a link to it before going to the recycle bin. See [§16.5](#165-merge-duplicates-into-one-v04).
- **Expected runtime:**
  - incremental runs **1–3 min**
  - daily run **6–10 min**
  - baseline **~45 min to ~3.5 h of scanning in total**, depending on item count, delivered in runs of ≤ 10 min ([§9](#9-runtime-and-capacity))

## 2. Requirements

### 2.1 Requested checks

| Check | Rule (all thresholds configurable) | Source | Cadence |
|---|---|---|---|
| Very large files | size ≥ `LARGE_FILE_BYTES` (default 2 GiB) | Graph delta | hourly |
| Files that likely don't belong | extension category, list configurable:<br>**video**: mp4, mov, mxf, avi, mkv, m4v, wmv<br>**raw audio**: wav, aiff/aif<br>**disk image**: iso, dmg, vhd, vhdx, vmdk<br>**archive**: zip, 7z, rar, tar, gz<br>**mailbox**: pst, ost<br>**executable**: exe, msi, dll, bat, cmd, ps1, pkg | Graph delta | hourly |
| Likely duplicates | same `quickXorHash` **and** same size in ≥ 2 locations<br>only files ≥ `DUP_MIN_BYTES` (default 50 MB) are indexed<br>wasted bytes = (copies − 1) × size | Graph delta, then a hash index | daily |
| Storage per site, growth trend, fastest growers this week/month | site storage sampled hourly; KQL computes the trend | SharePoint REST `site.Usage.Storage`: the site collection's own figure, the one the admin center shows. Graph drive `quota.used` only when REST can't be read: it counts the default library's drive and leaves out lists and pages (local test: 310.6 vs 312.0 GB), and sites without a default library have none. ⚠ pilot 5: how fresh `Usage.Storage` is | hourly |
| New, deleted and large uploads since the last run | counts and bytes per library and category for every change<br>file-level rows for flagged files | Graph delta | hourly |
| Stale sites | newest of (latest file modification in any library, `web.LastItemUserModifiedDate`) older than `STALE_MONTHS` (default 6) | Graph delta + SharePoint REST | daily |
| Version limit differs from the standard | per library: versioning off, **or** `MajorVersionLimit` ≠ 10, **or** an automatic/time-based policy (D3, read from `VersionPolicies`, ⚠ pilot)<br>per site: the limit the site gives **new** libraries, the same rule. −1 means the site follows the organisation's limit (`tenant`), which only a SharePoint admin can read, so it is shown but not judged (⚠ pilot 16) | SharePoint REST (not in Graph): library list properties; `site/VersionPolicyForNewLibrariesTemplate` for the site | daily |
| Recycle bins per site, first and second stage (v0.3) | items, bytes and oldest item per stage. Only the **first stage counts toward storage**. The second stage doesn't count and holds up to 200% of the site quota | SharePoint REST `Site.GetRecycleBinItems` with ItemState 1 / 2, summing `Size` (Graph has no stage). **Pilot 11: a reader is denied (403), with personal access and app-only alike.** Then the site's size comes from Graph drive `quota.deleted`, which every library of the site reports (status `quota`; no stages, counts or ages; ⚠ which stages it covers isn't documented) | daily |
| Tenant storage vs quota | Σ storage of **every** SharePoint site collection ÷ tenant quota, including sites outside the allow-list (one figure per site, nothing else read)<br>warning at 80 %, alert at 90 % | SharePoint REST `site.Usage.Storage` per site + quota source ([§8.4](#84-tenant-storage-quota-source)) | daily |

**About "activity":** page views are only in the M365 usage report. With report concealment on (the default), that report hides **Site IDs as well as URLs**, so its rows can't be matched to sites. The stale check therefore uses *content* activity by default. Decision **D11** covers adding page views.

### 2.2 Additional checks I suggest

All of these use data the scanner already collects, so they need no extra permissions.

1. **Version-history overhead per site**:
   - site storage minus the sum of current file sizes
   - shows where versions, not files, consume storage
   - pairs with the version-limit check
2. **Recycle bin size per site**: `quota.deleted`. The recycle bin counts toward storage.
3. **Cold large content**:
   - files ≥ 100 MB not modified for more than 2 years, summed per site
   - candidates for Microsoft 365 Archive or clean-up
4. **Mass change or mass delete spike**:
   - more than N deletes or modifications in one library in one run
   - catches sync accidents and ransomware-like behaviour, so it goes to Sentinel as a security rule
5. **Very large libraries**: more than 100,000 items (configurable), where sync and views degrade.
6. **Empty or abandoned sites**: no files and created more than 90 days ago.
7. **Scanner health**:
   - no successful run in 3 h
   - repeated resyncs on a library
   - a rising throttling rate

### 2.3 More coverage and precision (proposed after the prototype review)

**Already in the prototype** as suggested checks:
- very large libraries
- empty sites
- old large files
- the mass-delete rule

**Proposed next.** The first nine need no new permissions:

| # | Check | Adds | Source | Status |
|---|---|---|---|---|
| C1 | **Preservation Hold Library size per site** | Coverage. Retention policies keep copies of every edited or deleted file in a hidden library. It is often a top storage driver, and delta doesn't see it | SharePoint REST, folder `StorageMetrics` (P3) | ⚠ verify `StorageMetrics` fields (pilot 14, probe in `local-run`) |
| C2 | **Version-heavy files**: files ≥ 50 MB with many versions (a 400 MB deck saved 300 times is 120 GB) | Coverage: names the files behind version overhead | Graph `GET /drives/{id}/items/{id}/versions`, large files only, weekly (P1) | **built 2026-10-28, daily.** Files from the duplicate index (≥ 50 MiB), flagged when their old versions take ≥ 2 GiB (`SPM_VERSION_HEAVY_FILE_BYTES`). A file is read once after each content change and, when flagged, weekly; at most 1 000 files a day (`SPM_VERSION_FILE_CHECKS`). Only id, size and date of each version are requested, never who made it. ⚠ pilot 17: whether the newest version listed is the current file |
| C3 | **Exact version overhead per library** instead of the site-level estimate | Precision | SharePoint REST `StorageMetrics` TotalSize vs TotalFileStreamSize (P3) | **built 2026-10-26, daily.** Libraries where old versions take more than half the space (and ≥ 10 GiB) are flagged. File streams matched the delta scan in the local test; app-only still open (pilot 14) |
| C4 | **Approved exceptions** (site or library + reason + expiry, e.g. "Media Production / Raw footage may hold video") | Precision: findings move to "approved" and stop counting | config file in the repo, reviewed by pull request. The tool stays read-only | **built 2026-10-28.** `scanner/spm/exceptions.json`: site (any link), optional library, finding types, categories, reason, change record and expiry (at most 2 years ahead, D21). An invalid entry stops the daily run. Covered rows get `ApprovedUntil` and `ApprovalRef` in `SPM_Findings_CL`; the dashboard lists them under their own filter and leaves them out of the counts |
| C5 | **MIME type as well as extension** | Precision: catches renamed files and avoids wrong categories | `file.mimeType`, already in delta | documented |
| C6 | **Video and audio metadata** (duration, resolution, bitrate) | Precision: tells raw camera masters from short clips | driveItem `video` / `audio` facets | ⚠ verify they are filled on SharePoint |
| C7 | **Anomaly-based growth alerts** per site, against the site's own history, instead of one fixed threshold | Precision: fewer alerts from big media sites, catches odd growth in small ones | the scanner's own daily storage figure per site | **built 2026-10-28.** A log alert can query at most two days, so KQL alone can't compare with weeks of history. The scanner keeps 35 daily figures per site in its state and marks `IsGrowthAnomaly`: growth since yesterday above the median daily growth + 5 scaled median absolute deviations, above twice the median, and at least 5 GiB (`SPM_GROWTH_ANOMALY_MIN_BYTES`), once 14 days of history exist. Alert rule *Unusual site growth* |
| C8 | **Unattributed storage** = admin center total − Σ sites | Precision: shows what we can't see (Loop, SharePoint Embedded, excluded sites) | `SPM_Tenant_CL.UsedBytes` against `infra/check-tenant-storage.ps1`, run by an admin | **built 2026-10-28** in `infra/check-tenant-storage.ps1`: `-AdminCenterUsedTB` shows the storage in no listed site, `-ScannerUsedBytes` the sites the scanner didn't count |
| C9 | **Long paths and very large folders** (path > 400 characters; > 5 000 items in one folder) | Coverage: sync errors and view-threshold problems | `webUrl` length at ingest; `parentId` counts in the index | no names stored unless flagged |
| C10 | **Files checked out for more than 30 days** | Coverage: content invisible to others | driveItem `publication` facet | ⚠ verify it appears in delta |
| C12 | **Page views in the stale check** | Precision of the stale check | needs `Reports.Read.All` + concealment off (D11) | **privacy trade-off. DPO decision** |

**Recommended next:** C1, C2, C4, C5 and C7. C3 is built.

**Still out of scope:** sharing and permissions, because they need `Sites.FullControl.All`. SharePoint Advanced Management or Graph Data Connect covers them better.

Explicitly **out of scope:** Microsoft's *version storage usage report* jobs (`New-SPO…VersionExpirationReportJob`). They **write a CSV into a document library** and need SharePoint admin rights, so they break the read-only rule. An admin can run them by hand as a separate, approved action: the version trim procedure in [section 16.6](#166-version-trimming-v05-proposed) does that.

### 2.4 Non-functional requirements

| Requirement | Target |
|---|---|
| Read-only | enforced twice: read permissions only, and a GET-only HTTP client ([§4.9](#49-read-only-enforcement-in-code)) |
| Run length | ≤ 10 min per run (configurable; Flex allows 30 min by default). Incremental runs typically take 1–3 min |
| Freshness | file-level findings and growth ≤ 1 h. Site-level checks ≤ 24 h. SharePoint's own storage figures may lag; their refresh rate is undocumented ⚠ pilot |
| Resilience | delta is cumulative, so a missed or failed run is caught up by the next. A failing library doesn't block the others |
| Privacy | data minimisation per check ([§6](#6-gdpr-data-inventory)) |
| Secrets | none in code or config. The only secret is the Teams webhook URL, in Key Vault |
| Cost | < €50/month ([§10](#10-cost-estimate)) |

### 2.5 Assumptions to confirm or measure

- **A1, tenant size:**
  - single geo
  - the sizing example in this document: 250 sites, 10 TB
  - an assumed **2–5 million items** (files + folders) in about **600 document libraries**
  - the pilot and first run measure the real numbers
- **A2, scope:**
  - SharePoint sites only; OneDrive personal sites are excluded (**D1**)
  - excluded **client-side**, because getAllSites has no documented personal-site filter
  - the unit is the **site collection**: every document library in it is scanned, those of its subsites included (Graph `/sites/{id}/sites`, up to 100 subsites per site). A subsite that getAllSites returns is read with its site, not as a site of its own. Subsite libraries count in their site's totals and findings; their version settings aren't checked yet (the version check reads the top-level site)
  - the allow-list and the exclusions take a link to anything in a site (the site, a library, a folder, a file, a page or a sharing link), and each means the whole site collection. A link that names no site stops the scanner at startup
  - the pilot scans 3–5 sites; **after the pilot every site is scanned** (`SPM_SCAN_ALL_SITES`), and the exclusions keep chosen sites out
- **A3, throttling tier:**
  - limits are per app, per minute and per 24 h, and depend on licence count
  - I planned against the lowest tier (≤ 1,000 licences: **1,250 RU/min, 1.2 M RU/24 h**)
  - all apps also share a tenant-wide 5-minute bucket
- **A4, region:** any Azure region where Flex Consumption is available (**D6**). The `location` parameter defaults to the resource group's region.

## 3. High-level design

```
                        Microsoft 365 tenant  (read-only access)
 ┌──────────────────────────────────────────────────────────────────────────┐
 │  Microsoft Graph                          SharePoint REST (_api)         │
 │  sites · drives · delta · quota ·         site usage · GroupId ·         │
 │                                           library versioning             │
 └───────────────▲─────────────────────────────────────▲────────────────────┘
                 │   HTTPS · GET only · managed-identity tokens (2 audiences)
 ┌───────────────┴─────────────────────────────────────┴────────────────────┐
 │ rg-spm  (Azure, your region)                                              │
 │                                                                           │
 │  Function App "func-spm-scanner"  (Flex Consumption, Python 3.12, no HTTP)│
 │    • scan_hourly  timer :05 every hour (UTC) ─┐ serialised by blob lease  │
 │    • scan_daily   timer 02:30 UTC ────────────┘ identity: id-spm-scanner  │
 │            │ state read/write              │ Logs Ingestion API           │
 │            ▼                               ▼                              │
 │  Storage account (Tables)          DCR "dcr-spm" (kind Direct)            │
 │   sites · drives · items ·            └─► Log Analytics "law-spm"         │
 │   findings · hashes                        SPM_*_CL tables (Analytics plan)│
 │                                            App Insights (ids only)        │
 │                                              │                  │         │
 │                               log search alert rules     fixed KQL (read) │
 │                                     │                           │         │
 │                               Action group              Web app "app-spm-dashboard"
 │                                ├─ email (shared mailbox) App Service B1    │
 │                                └─ Logic App ─► Teams     Entra sign-in     │
 │                                    Workflows webhook     own identity:     │
 │                                    (URL in Key Vault)    SPM tables only   │
 └───────────────────────────────────────────────────────────────────────────┘

 Existing Sentinel workspace (Defender portal after 31 Mar 2027)
   ◄── Graph activity logs + AADManagedIdentitySignInLogs (detections on id-spm-scanner)
   ──► cross-workspace queries on law-spm (workbook, mass-delete analytics rule)
```

### 3.1 Components

| Component | Responsibility | Key choices |
|---|---|---|
| **Scanner**: Function App, Flex Consumption, Python 3.12 | discovery, delta per library, classification, aggregates, daily site checks, emitting to Log Analytics | timer triggers only (UTC; Flex doesn't support `WEBSITE_TIME_ZONE`). One active run at a time. Bounded concurrency. Time budget per run ([ADR-001](adr/ADR-001-scanner-compute-and-identity.md)) |
| **`id-spm-scanner`**: user-assigned managed identity | the only identity with Microsoft 365 access | user-assigned, so consent happens once in the change and survives app rebuilds |
| **State store**: Table Storage | delta cursors, per-library counters, item index (no names), findings, hash index | key-based upserts. Cheap at millions of rows. Shared-key access disabled ([ADR-002](adr/ADR-002-state-and-analytics-storage.md)) |
| **Log Analytics `law-spm`** + DCR | history, snapshots, change summaries, run log; feeds alerts, dashboard and Sentinel | dedicated workspace (**D4**). Analytics plan, because Basic and Auxiliary limit alerting. Per-table retention |
| **Alerting** | threshold and health alerts to email and Teams | log search alerts, then an action group, then a Logic App and a Workflows webhook. Action groups have no native Teams action ([ADR-003](adr/ADR-003-dashboard-and-alerting.md)) |
| **Dashboard**: App Service B1 | read-only web UI | Easy Auth, single tenant, assignment required **plus** an app-role check in code (Global Administrators bypass assignment). Fixed parameterised KQL |
| **Key Vault** | Teams webhook URL | RBAC mode. Only the Logic App identity can read the one secret |
| **Application Insights** | scanner telemetry and failures | ids only, never file names or URLs (log filter, tested) |

## 4. Scan design

### 4.1 Run types

| Run | Schedule (UTC) | Work |
|---|---|---|
| `scan_hourly` | every hour at :05 | 1. cheap discovery of new sites<br>2. for every library: incremental delta, or continue a baseline or resync within the time budget<br>3. site-storage sample<br>4. emit change summaries, flagged-file events and the run log |
| `scan_daily` | 02:30 | - SharePoint REST per site: usage, versioning, `GroupId`, last user modification<br>- Graph drive quota per site (recycle bin size)<br>- library discovery<br>- duplicates<br>- findings snapshot (URL refresh weekly)<br>- site, library and tenant rows<br>- **rolling reconciliation slice** (1/30 of libraries) |

Both runs use one blob lease, so they never overlap. A run that can't take the lease logs `Skipped` and exits. The next run catches up, because delta is cumulative.

Graph reports the site collection archive state. Both runs skip confirmed archived or reactivating sites and keep their delta cursors for reactivation. The next run checks the archive state again and resumes when library discovery succeeds. With the archive inventory on, the inventory decides instead: a reactivated site is scanned again after the next sync, so press **Sync** after archiving or reactivating a site (`SPM_ARCHIVE_INVENTORY_MAX_AGE_DAYS` warns when the last sync is old). A library HTTP 423 without archive confirmation still makes the hourly run `Partial`. The run log counts confirmed skips in `Probes.stats.archivedSitesSkipped`.

The dashboard uses archive rows in `SPM_Sites_CL` to show these sites under **Archived**, with the date of the last site snapshot when available. Archive rows have `ArchiveStatus` and `LastScannedAt` and leave `SnapshotDate` empty, so the daily metrics keep their own cadence. Archived site storage that SharePoint does not expose is outside the measured tenant total, which is marked incomplete.

### 4.2 Per-library state machine

```
 NEW ──► BASELINE ──(deltaLink saved)──► READY ◄─────────┐
            ▲  │ time budget reached:                    │ each hourly run: follow
            │  └─ save nextLink, continue next run       │ nextLink pages until deltaLink
            │                                            │
            └── RESYNC ◄── 410 Gone (token no longer valid)
                 full re-enumeration into a new "generation", then mark-and-sweep;
                 also used by the 30-day rolling reconciliation and by manual reset

 any state ──► GONE   (404 on library or site: counters zeroed, findings closed)
```

### 4.3 Paging, checkpoints and idempotency

- **Request:**
  - `GET /drives/{drive-id}/root/delta?$select=id,name,size,file,folder,package,deleted,parentReference,createdDateTime,lastModifiedDateTime,webUrl,root`
  - `$select` is supported on delta.
  - **Page size is service-controlled and undocumented.** The estimates assume a conservative 200 items per page.
- **Paging:**
  - Follow `@odata.nextLink` until `@odata.deltaLink`. A page never carries both.
  - For each page, the scanner **writes state first, then persists the cursor**. Processing is at-least-once.
  - Re-processing a page is harmless, because every write is an upsert keyed by item id.
- **Duplicates in the feed:** the same item can appear more than once. **The last occurrence wins**, as documented.
- **Event ids:** every event row has a deterministic `EventId` (hash of library, item, cTag/eTag and type), so replays can be de-duplicated in KQL.
- **Time budget:**
  - Near the limit, the scanner stops fetching pages, saves `nextLink` and continues next run.
  - **⚠ pilot:** whether a saved `nextLink` still works an hour later is undocumented.
  - If it returns 410, that library restarts its baseline. That costs time, not data.

### 4.4 Throttling and retries

- **Retry-After is honoured** on 429 (the app exceeded a limit) and 503 (the service is under load), for both Graph and SharePoint REST.
  - Without the header: exponential backoff with jitter, 2→32 s, at most 6 attempts.
  - After that, the library is marked failed for this run and the others continue.
  - Throttled calls still count against the limits, so the client never retries in tight loops.
- **SharePoint sends no RateLimit headers.** Its throttling page says it doesn't support IETF RateLimit headers. So the scanner paces itself:
  - A global limiter targets **≤ 40 % of the per-app budget**. A baseline page costs 2 RU, an incremental page 1 RU, and the lowest tier is 1,250 RU/min.
  - 4 libraries run in parallel by default.
  - After a 429, concurrency is halved and then recovers slowly (AIMD).
  - The baseline runs at night, because the tenant-wide 5-minute bucket is shared with every other app.
- **Graph over REST where possible:**
  - Graph delta with a token costs 1 RU.
  - SharePoint REST/CSOM costs more and has extra internal limits.
  - REST is used only for what Graph lacks.
- **Decorated User-Agent:** `NONISV|<organisation>|SharePointManager/<version>`, the documented format for in-house apps, with the name from `SPM_ORGANISATION`. Decorated traffic is prioritised over undecorated traffic.
- **Batching:**
  - `$batch` (≤ 20 requests) for per-site Graph calls.
  - Inner requests are throttled individually, and SDKs don't retry them, so each inner 429 is retried by our code.
- **Tokens:**
  - from `azure-identity` (cached, auto-refreshed)
  - two audiences: `https://graph.microsoft.com` and `https://<tenant>.sharepoint.com`

### 4.5 Token expiry, resync and reset

- **410 Gone:**
  - The delta token is no longer valid. The scanner follows the `Location` header, which holds a fresh enumeration URL.
  - It keys **only on 410 + Location**, because Microsoft's pages disagree on the error-code names (`resyncRequired`, `resyncChangesApplyDifferences`, `resyncApplyDifferences`).
- **Resync:**
  - a full re-enumeration into a new *generation*, with every item seen stamped with it
  - at the end, items still on the old generation are removed from the index (**mark-and-sweep**)
  - counters are rebuilt and findings recomputed
  - one `LibraryResynced` event with before/after counts replaces thousands of per-file events
- **Token lifetime:**
  - Microsoft documents no lifetime for drive delta tokens, so every token is treated as able to expire.
  - A health alert fires if a library resyncs more than twice in 7 days.
- **Rolling reconciliation:**
  - every library goes through a full resync every 30 days, 1/30 per night, on the same code path
  - catches drift from undocumented behaviour (see folder deletes below)
  - costs about 3 % of the baseline per day
- **Manual reset** (runbook): `spm reset-delta --drive <id>`, `--site <id>` or `--all` sets libraries to RESYNC, and the next runs rebuild them.

### 4.6 Deletes, moves and renames

- **Deletes:**
  - Deleted items arrive with the `deleted` facet but **without `name`** on SharePoint (documented).
  - Size, extension and site come from our item index. That index is the reason we keep one.
- **Renames and moves:**
  - Delta **never returns `parentReference.path`**, and renaming or moving a folder **doesn't return its descendants** (documented).
  - So we never store paths. A flagged file keeps the `webUrl` captured when it was last seen.
  - That URL is refreshed weekly with `$batch`, at about findings/20 requests. The dashboard shows "link as of <date>".
- **Folder deletes, ⚠ pilot:**
  - Microsoft doesn't document whether deleting a folder reports each child.
  - On a folder delete, the scanner looks up orphaned children through `parentId` in the index and cascades.
  - The rolling reconciliation is the safety net.
- **Cross-library moves:** arrive as a delete in the source plus a create in the target.

### 4.7 Classification at ingest

- Each file is classified once, when it's seen:
  - extension → category
  - size ≥ threshold → large
  - last modified → cold
  - the hash goes into the hash index if the file is ≥ `DUP_MIN_BYTES`
- **Only flagged files** go into `findings` with name and `webUrl`. All other files go into the index **without a name**.
- **Hashes:**
  - `quickXorHash` is the only hash guaranteed on SharePoint, and it may be missing.
  - `sha256Hash` is documented as "don't use".
  - A file without a hash is skipped for duplicates and counted in the run log.

### 4.8 Incremental aggregates

- Each library keeps running counters:
  - files and bytes
  - bytes per category
  - cold bytes
  - newest file modification (used by the stale check)
- Each change adjusts the counters by new − old, with the old values read from the index.
- Daily emission therefore costs O(libraries), not O(files).
- A resync rebuilds the counters from scratch.

### 4.9 Read-only enforcement in code

- **One HTTP client** serves Graph and SharePoint:
  - It **refuses every method except GET**.
  - `POST /$batch` is allowed only when every inner request is a GET.
  - Logs Ingestion uses a separate client that can only reach the DCR endpoint.
- **Content endpoints are refused:** `/content`, `/$value`, `OpenBinaryStream`, `/_layouts/…/download.aspx`.
- **Path allow-list:**
  - Graph: `/sites/getAllSites`, `/sites/{id}`, `/sites/{host}` (the root site, local runs), `/sites/{id}/drives`, `/sites/{id}/drive`, `/sites/{id}/sites` (subsites), `/drives/{id}/root/delta`, `/drives/{id}/items/{id}` (metadata only), `/drives/{id}/items/{id}/versions` (id, size and date of each version, check C2; never a version's content)
  - SharePoint: `/_api/site`, `/_api/site/usage`, `/_api/site/recyclebin`, `/_api/site/VersionPolicyForNewLibrariesTemplate` (the site's version limit), `/_api/web`, `/_api/web/lists`, `/_api/web/lists(guid'…')/rootfolder` (storage metrics)
- **Query allow-list** (since the pre-pilot review, 2026-10-26): only the query parameters the scanner uses, only the fields it reads in `$select`, and `$expand` only for `VersionPolicies` and `StorageMetrics`. Item metadata and site-user calls must carry a `$select`. So no download URL, thumbnail, permission, list item or email field is reachable, even by a bug.
- **Paths are checked as sent:** encoded `.`, `/`, `\` or `%`, dot segments, `;`, control characters, user info and non-standard ports are refused. A `$batch` body must be exactly `{"requests": […]}` with `{id, method: "GET", url}` entries, checked on the raw JSON.
- **OneDrive is blocked:** any `-my.sharepoint.com` or `/personal/` URL is refused, and so is any Graph site id whose host isn't the tenant's SharePoint host. Personal sites are skipped at discovery and never stored. Drive ids are opaque, so the guard can't tell a OneDrive library by its drive id; the scanner only learns drive ids by listing an in-scope site's libraries, which is refused for OneDrive.
- **No leaks to the environment:** the HTTP client ignores proxy and CA settings from environment variables, and its request-URL logging is off.
- **Tests:** unit tests prove every guard, including each bypass found in the review. This is defence in depth, since the granted permissions can't write anything anyway.

## 5. Data model

### 5.1 State store (Azure Table Storage)

| Table | PartitionKey | RowKey | Fields | Personal data |
|---|---|---|---|---|
| `sites` | `site` | siteId | url, title, template, groupId, inScope, firstSeen, storageHistory (the last 35 daily storage figures, check C7) | low: site URL and title. OneDrive sites are never stored |
| `drives` | `drive` | driveId | siteId, status, deltaLink / nextLink, generation, counters (JSON), lastSuccessUtc, failures, lastError | no |
| `lease` | `lease` | `scanner` | owner (run id), expires: one run at a time | no |
| `items` | driveId | itemId | isFolder, parentId, size, ext, quickXorHash, lastModified, flags, generation | **no**: no names, no users |
| `findings` | driveId | itemId | name, webUrl, size, ext, category, flags, firstSeenUtc, lastModified, urlRefreshedUtc | **yes**: name and URL of flagged files only |
| `hashes` | hex(quickXorHash) + `_` + size | driveId + `_` + itemId | (none) | no |
| `versions` | `version` | driveId + `_` + itemId | hashKey, checkedAt, count, bytes, heavy: the last version check of a large file (C2) | no: counts and bytes, never who made a version |

`quickXorHash` is base64 and can contain `/`, which isn't allowed in Table keys, so it's hex-encoded. Batches are at most 100 entities per partition.

### 5.2 Log Analytics custom tables (DCR-based, `_CL`, Analytics plan)

| Table | Grain | Main columns | Retention (default) |
|---|---|---|---|
| `SPM_RunLog_CL` | per run | RunId, RunType, Status, DurationSec, Libraries{Processed,Baseline,Resync,Failed}, ItemsProcessed, Requests, EstimatedRU, Throttled, Errors, Notes, Probes (dynamic) | 1 year |
| `SPM_SiteStorage_CL` | per site per hour | SiteId, StorageUsedBytes, StorageQuotaBytes, RecycleBinBytes, Source (`sharepoint-site-usage`, or `graph-drive-quota` as the fallback) | 2 years |
| `SPM_Changes_CL` | per run × library × category | RunId, SiteId, DriveId, Category, Created{Count,Bytes}, Modified{Count,NetBytes}, Deleted{Count,Bytes} | 2 years |
| `SPM_FileEvents_CL` | per **flagged** file change | RunId, EventId, EventType, SiteId, DriveId, ItemId, **FileName, WebUrl**, Extension, Category, SizeBytes, IsLarge | **90 days** |
| `SPM_Findings_CL` | per open finding per day | SnapshotDate, FindingType (LargeFile/Category/Duplicate/ColdLarge/VersionHeavy), SiteId, DriveId, ItemId, **FileName, WebUrl**, Extension, SizeBytes, LastModified, VersionCount, VersionBytes (C2), ApprovedUntil, ApprovalRef (C4), DuplicateGroup, FirstSeen | **90 days** |
| `SPM_Sites_CL` | per site per day | SiteId, SiteUrl, SiteTitle, Template, IsGroupConnected, LastContentActivity, IsStale, StorageUsedBytes, FileBytes, VersionOverheadBytes, VersionOverheadSource (storage-metrics or estimate), RecycleBinBytes, FileCount, LibraryCount, NonStandardLibraries, VersionHeavyLibraries, SiteVersionPolicyMode (manual, automatic, time, tenant or unknown), SiteMajorVersionLimit, IsSiteVersionCompliant (empty for `tenant`), ColdBytes, BytesByCategory (dynamic), FilesByType (dynamic: files and bytes per file type, every file), TopExtensions (dynamic: the 20 largest extensions by size), Growth1dBytes, GrowthUsualBytes, IsGrowthAnomaly (C7) | 2 years |
| `SPM_Libraries_CL` | per library per day | SiteId, DriveId, LibraryName, SubsiteUrl, ItemCount, FileBytes, FileCount, StorageBytes, VersionBytes, IsVersionHeavy, VersioningEnabled, MajorVersionLimit, VersionPolicyMode, IsVersionCompliant | 1 year |
| `SPM_Tenant_CL` | per day | UsedBytes (every site collection), UsedSource, SitesRead, SitesNotRead, SitesExcluded, IsComplete, InScopeUsedBytes, QuotaBytes, PercentUsed, QuotaSource, QuotaConfirmedDate, SiteCount (sites checked), FileBytes | 2 years |
| `SPM_RecycleBins_CL` (v0.3) | per site per day | SiteId, FirstStage{Items,Bytes,OldestDays}, SecondStage{Items,Bytes,OldestDays}, Status (`ok`, `quota`: stages unknown and the size is on `SPM_Sites_CL.RecycleBinBytes`, `denied`, `failed`). **No item names, no DeletedBy** | 2 years |
| `SPM_Actions_CL` (v0.3) | per dashboard action | ActionId, At, **ActorUpn**, Action, SiteId, DriveId, ItemId, **FileName**, SizeBytes, Result, ErrorCode | **1 year** (accountability) |

- The baseline writes **no per-file rows**, only findings and aggregates.
- Changes to unflagged files are stored **only as counts and bytes**.
- Ingestion stays at roughly 0.5–2.5 GB/month.

## 6. GDPR data inventory

| Data | Stored where | Needed by | Personal data? | Retention |
|---|---|---|---|---|
| File **content** | **never**: no content endpoint is ever called | none | n/a | n/a |
| Created by / modified by (names, emails, ids) | **never** | none of the checks | n/a | n/a |
| Site owner / admin identities | **never**: not read at all (owners were dropped in 2026-11) | n/a | n/a | n/a |
| Usage report (owner names, UPNs) | **not read**: `Reports.Read.All` not requested (D11) | n/a | n/a | n/a |
| Sharing links and permissions | **never** | n/a | n/a | n/a |
| Folder names and paths | **only inside the URL of a flagged file** (next row) | n/a | see next row | see next row |
| OneDrive personal sites (URL, owner's name) | **never**: skipped at discovery, only counted | n/a | n/a | n/a |
| Name + URL of **flagged** files | `findings` table, `SPM_Findings_CL`, `SPM_FileEvents_CL` | large / category / duplicate / cold checks: needed to locate and act | **yes, possibly**: file names, and the folder path in the URL, can contain people's names or hint at special-category data. ⚠ **DPO decision** (pre-pilot review G6): the daily snapshot re-sends every open finding, so one name can sit in up to 90 daily copies. The alternative is ids only in Log Analytics (`SPM_FILE_NAMES_IN_LOGS=false`); the dashboard then looks names up in the `findings` table ([ADR-003](adr/ADR-003-dashboard-and-alerting.md#file-names-when-log-analytics-holds-ids-only)) | 90 days in Log Analytics. Removed from the table when the finding closes, or when its site has been archived for longer than `SPM_ARCHIVED_FINDINGS_DAYS` (90 days by default) |
| Name of **unflagged** files | **never** | n/a | n/a | n/a |
| Item ids, sizes, extensions, hashes, timestamps | `items`, `hashes`, change summaries | aggregates, deletes, duplicates | no: pseudonymous technical ids | while the item exists |
| Site URL, title | `sites`, `SPM_Sites_CL` | every site check | low: some site names contain a person's name | 2 years |
| Archive inventory (URL and archive state of **in-scope** archived sites, capture time, object id of the admin who synced) | `spmarchiveinventory` table, one row | skipping archived sites (archive sync) | low: site URLs as above; the admin's Entra object id, not their name | replaced by each sync. Sites outside the scanner's scope are left out |
| Files per type and per extension (counts and bytes, every file) | drive counters, `SPM_Sites_CL.FilesByType` / `TopExtensions` | the site page's file types | no: counts per extension from a fixed list (others count as "other"), never names | 2 years |
| Old versions of large files (count and bytes per file) | `versions` table; `SPM_Findings_CL.VersionCount` / `VersionBytes` for flagged files | check C2 | no: the guard only lets the scanner ask for each version's id, size and date. Who made a version is never requested | while the file exists; flagged rows 90 days |
| Approved exceptions (site, library, reason, change record id, expiry) | the file `SPM_EXCEPTIONS_FILE` names, kept in the organisation's private deployment repository and copied into the package; `SPM_Findings_CL.ApprovedUntil` / `ApprovalRef` | check C4 | no: the change record says who approved, the file holds no names | until removed from the file |
| Daily storage per site (35 days) | `sites` table | check C7 | no | 35 days |
| Recycle-bin items (names, DeletedBy) | **never**: only counts, bytes and oldest age per stage | recycle-bin check | read in memory only | 0 |
| Run notes and pilot probes | `SPM_RunLog_CL.Notes` / `Probes` | troubleshooting, pilot answers | low: error text can hold a site URL; probes hold library titles and a raw version-policy sample, never file or user names | 1 year |
| **Who moved which file** (actor UPN, file name, site) | `SPM_Actions_CL` | accountability for dashboard actions (v0.3) | **yes**: the operator's identity | 1 year |

**Controls:**

- Teams and email alerts carry **no file names and no user names**, only site, metric, value and a dashboard link.
- Application Insights receives ids only.
- With `SPM_FILE_NAMES_IN_LOGS=false`, Log Analytics receives ids only too (G6); the name and link stay in the state store.
- Dashboard access is limited to one named group and an app role.
- The dashboard identity reads only the SPM tables, plus, with ids only in Log Analytics, the state store's `findings` table (read-only, that table alone).
- Only the scanner identity can reach Table Storage, with two narrow exceptions: the dashboard identity reads the `findings` table above, and with archive sync on, the separate archive sync identity (`id-<namePrefix>-dashboard-archive-sync`) can write the `spmarchiveinventory` table and nothing else.
- `SPM.ArchiveSync` allows the archive sync only. It doesn't open the dashboard: the admin who runs the sync needs `SPM.Reader` too.
- Report concealment **stays on**.
- The dashboard's **Privacy** page shows the purpose (organising storage), that file contents are never read, what is kept and for how long. The written version is the [privacy statement template](templates/privacy-statement.md).

**Needs DPO input:**

- lawful basis (likely legitimate interest for IT operations and cost control)
- the ROPA entry
- whether 90 days is right for flagged file names

The DPO reviews this table **before** consent is granted, all the more if the organisation processes special-category (Art. 9) data. This is pre-consent condition 4 in the [risk register](templates/risk-register.md).

## 7. Alerts

| Alert | Logic (KQL over SPM tables) | Evaluated | Severity | Default (D2) |
|---|---|---|---|---|
| Tenant storage high | latest `SPM_Tenant_CL.PercentUsed`. When `IsComplete` is false some sites couldn't be read, so the figure is a lower bound: the run log notes how many | daily | Warning ≥ 80 %, Error ≥ 90 % | 90 % |
| Unusual site growth (C7) | `SPM_Sites_CL` where `IsGrowthAnomaly`: growth since yesterday far above the site's own usual daily growth (the scanner compares with its 35-day history). One alert per site | daily | Warning | **≥ 5 GiB** and unusual for that site |
| Site grew fast | Σ net bytes (created + modified − deleted) per site over 24 h from `SPM_Changes_CL`. This is fresh, from our own delta data, but **excludes version growth**. Storage samples drive the trend charts | hourly | Warning | **X = 20 GB / 24 h** |
| Very large upload | `SPM_FileEvents_CL` where EventType = Created and SizeBytes ≥ Y | hourly | Warning | **Y = 5 GiB** |
| Scanner unhealthy | - no `Succeeded` run in 3 h<br>- **or** ≥ 3 consecutive failures<br>- **or** a library resynced > 2× in 7 days | hourly | Error | (fixed) |
| Code change (R1) | `StorageBlobLogs`: any write or delete in the `deployments` container, which holds the code package the identity runs. Every deployment fires it too; check each against the change record | every 15 min | Error | (fixed) |
| Mass delete / change *(suggested)* | > N deletes in one library in one run (`SPM_Changes_CL`) | hourly | Sentinel incident | N = 500 |

- **Email:** to a shared mailbox, via the action group.
- **Teams:**
  - The action group triggers a Logic App, which formats a card and posts it to a **Teams Workflows** webhook. Its URL is in Key Vault.
  - Office 365 connectors in Teams **stopped working in May 2026**, and action groups have no native Teams action.
  - The workflow should have co-owners, because Workflows are user-owned.
- **Thresholds:** Bicep parameters, so changing one redeploys only the alert rules.

## 8. Identity and permissions (for approval)

### 8.1 Scanner identity `id-spm-scanner` (user-assigned managed identity)

I recommend a user-assigned identity over a system-assigned one:

- it can be created and consented **before** any code exists, as one controlled change
- it survives deletion or rebuild of the Function App
- it has one stable object id for the detection rules

**Requested (all application permissions, all read-only):**

| # | API | Permission | Used for | What breaks without it | Narrower alternative considered |
|---|---|---|---|---|---|
| **P1** | Microsoft Graph | **`Sites.Read.All`** | - `GET /sites/getAllSites` (accepts only `Sites.Read.All`/`ReadWrite.All`)<br>- `/sites/{id}/drives`<br>- `/drives/{id}/root/delta`<br>- drive `quota`<br>- `$batch` metadata reads | everything | **`Files.Read.All`** is listed as least privileged for delta alone, but can't enumerate sites, so it adds nothing.<br>**`Sites.Selected`** can't enumerate sites (getAllSites, `/sites`, search) and needs a per-site grant by an admin with `Sites.FullControl.All`. That means one grant per site, hundreds in a large tenant, and new sites stay invisible. **Rejected** |
| **P3** | SharePoint (Office 365 SharePoint Online) | **`Sites.Read.All`** | REST:<br>- library versioning settings<br>- `GroupId`<br>- `LastItemUserModifiedDate`<br>- `site.Usage` (storage) | no version-limit check, no site-storage fallback | none: **Graph doesn't expose versioning settings** (verified) |

**Optional, not requested by default:**

| # | API | Permission | Adds | Why not by default |
|---|---|---|---|---|
| O1 | Microsoft Graph | `Reports.Read.All` | page views in the stale check; Microsoft's tenant storage trend | With concealment on (the default), the per-site report **hides Site IDs**, so rows can't be matched. Turning concealment off affects **all** M365 usage reports tenant-wide (privacy, audited), and the permission can read every usage report (mail, Teams, OneDrive). **D11** |
| O2 | Microsoft Graph | `LicenseAssignment.Read.All` | tenant quota computed from licence counts | a configured value is simpler and needs no permission. **D7** |

**Never requested:**

- `*.ReadWrite.*`, `Sites.Manage.All`, `Sites.FullControl.All`. FullControl is needed for sharing changes in delta and is likely needed for tenant-admin APIs.
- `Files.Read.All`, which is redundant with P1.
- `User.Read.All`, `Directory.Read.All`, `AuditLog.Read.All`.

**Scope caveat**, also in the [risk register](templates/risk-register.md):

- P1 and P3 technically allow reading **file content** in every site and OneDrive in the tenant. Graph has no metadata-only scope.
- The tool never calls a content endpoint, and OneDrive URLs are blocked in code.
- **Conditional Access for workload identities doesn't cover managed identities** (verified).
- The compensating controls are therefore PIM, pipeline-only deployment, and Graph activity log detections.

### 8.2 Azure RBAC

| Principal | Role | Scope | Why |
|---|---|---|---|
| `id-spm-scanner` | Monitoring Metrics Publisher | DCR `dcr-spm` only | send rows through the Logs Ingestion API |
| `id-spm-scanner` | Storage Table Data Contributor | state storage account | delta cursors, index, findings |
| `id-spm-scanner` | Storage Blob Data Owner | Functions host storage | identity-based `AzureWebJobsStorage` (timer lease, deployment package) |
| Dashboard web app (system-assigned) | **Log Analytics Data Reader**, with a table condition on `SPM_*_CL` | `law-spm` | dashboard queries, with no access to other tables. Log Analytics Reader is much broader |
| Logic App (system-assigned) | Key Vault Secrets User | the secret `teams-webhook-url` only | post to Teams |
| Admins | Reader (standing); Contributor through **PIM** only | `rg-spm` | operations. Deploying code equals the scanner's power ([R1](templates/risk-register.md)) |
| Dashboard users | app role `SPM.Reader` + "assignment required" | dashboard enterprise app | sign-in. The role is also checked in code, because Global Administrators bypass assignment |
| **Nobody** | Managed Identity Operator | `id-spm-scanner` | prevents attaching the identity to other resources |

### 8.3 Who grants what

- **P1 and P3:**
  - Granted by a **Privileged Role Administrator**, which is the documented minimum for Microsoft Graph app roles. Microsoft notes that a Global Administrator may be needed in practice.
  - The tool is `grant-permissions.ps1`: Microsoft Graph PowerShell, `New-MgServicePrincipalAppRoleAssignment` with fixed app-role ids.
  - The script then lists every assignment for a second admin to verify.
- **Azure RBAC:** in Bicep, deployed by an Owner or User Access Administrator on `rg-spm`.
- **Entra diagnostic settings** (Graph activity logs, managed-identity sign-in logs): enabled by a **Security Administrator**.

### 8.4 Tenant storage quota source

- No read-only API returns tenant capacity:
  - Graph has none.
  - CSOM `Tenant.StorageQuota` sits behind the SharePoint admin API. Its app-only permission is undocumented, and Microsoft's samples use `Sites.FullControl.All`.
- **Why the scanner doesn't use the admin API** (`Get-PnPTenantSite`, `Get-PnPTenant`): it needs the SharePoint Administrator role, or app-only `Sites.FullControl.All`, which can change every site. The scanner's permissions are read-only, and widening them needs a new change request (R20). It reads each site's own figure instead, which is the same number.
- **Default (D7):**
  - `TENANT_QUOTA_BYTES` is a config value. A SharePoint admin gets it with `infra/check-tenant-storage.ps1` (read-only PnP cmdlets, their own account), or from SharePoint admin center → Storage.
  - It is stored with `QuotaConfirmedDate`. The dashboard shows a reminder when that date is older than 90 days, or when licences change.
- **Option O2:** compute the quota as 1 TB + 10 GB × eligible licences + Extra File Storage units, using `subscribedSkus` (`LicenseAssignment.Read.All`).
- **"Used":** the daily run reads `/_api/site/usage` for **every** SharePoint site that getAllSites lists, in scope or not, and sums them. This is the per-site figure the admin center shows as `StorageUsageCurrent`.
  - Out-of-scope sites: only that one figure is read, in memory. Their URLs and titles aren't stored and they get no per-site rows.
  - Excluded sites (`SPM_SITE_EXCLUDE`) aren't contacted. `SitesExcluded` counts them.
  - Subsites share their site collection's figure, so each collection counts once (by the collection id inside the Graph site id).
  - OneDrive isn't counted: it doesn't use the tenant's SharePoint storage.
  - A site that can't be read, or the time budget, leaves the total too low. `SitesNotRead` and `IsComplete` say so.
  - The site checks reuse the figure, so in-scope sites aren't asked twice.
  - ⚠ pilot 8: compare `UsedBytes` with `infra/check-tenant-storage.ps1`, because Loop and SharePoint Embedded containers may not appear in getAllSites.

### 8.5 Dashboard permissions for actions (v0.3)

| Identity | Permission | Type | Why |
|---|---|---|---|
| Dashboard app registration (Easy Auth) | `Files.ReadWrite.All` | **Delegated**: the user's own rights apply | `DELETE /drives/{id}/items/{id}` (moves to the recycle bin) for operators. Details in [§16](#16-dashboard-actions-v03) |
| Dashboard app registration | app roles `SPM.Reader`, `SPM.Operator` | app roles, assigned to groups | view vs. act. The role is checked in the backend on every action |

There is still **no application (app-only) write permission anywhere**.

## 9. Runtime and capacity

Assumptions:

- ~200 items per delta page (conservative; undocumented)
- ~1 s per page
- 4 libraries in parallel ≈ 240 pages/min ≈ **480 RU/min**, which is ~38 % of the lowest tier's 1,250 RU/min

### 9.1 Baseline (one-off, and per library after a resync)

| Items | Delta pages | RU (2 per page) | Scan time | Hourly runs of ≤ 10 min | "Catch-up mode" (every 15 min, first night) |
|---|---|---|---|---|---|
| 2 M | ~10,000 | ~20,000 | ~45 min | ~5 runs (≈ 5 h elapsed) | ≈ 1 h |
| 5 M | ~25,000 | ~50,000 | ~1 h 45 min | ~11 runs (≈ 11 h) | ≈ 3 h |
| 10 M | ~50,000 | ~100,000 | ~3 h 30 min | ~21 runs (≈ 21 h) | ≈ 5–6 h |

- A larger real page size shrinks these times proportionally.
- Even the 10 M case uses under 10 % of the daily per-app limit.
- The pilot measures page size and latency, so the estimate can be corrected before the full baseline.

**Measured in a pilot** (local delegated run on one site): up to about 900 items per page and ≈ 25,000 items/min with **one** library at a time, 0 throttled. That is about twice the per-library speed the table above assumes (≈ 12,000 items/min):

| Items | Scan time, 1 library at a time | Scan time, 4 in parallel (if it scales) |
|---|---|---|
| 2 M | ~1 h 20 min | ~20 min |
| 5 M | ~3 h 20 min | ~50 min |
| 10 M | ~6 h 40 min | ~1 h 40 min |

Keep the table above as the planning figure until the pilot measures app-only speed and parallel scans.

### 9.2 Recurring runs

| Run | Requests | RU | Expected duration |
|---|---|---|---|
| Hourly incremental | ≈ 900 in total:<br>- ~600 libraries × 1 delta call + changed pages<br>- ~250 storage samples<br>- ~3 discovery pages | ~1,000 | **1–3 min** |
| Daily | ≈ 2,600–4,100 in total:<br>- ~4 REST calls × 250 sites<br>- storage metrics: 1 REST call per non-empty library (~600)<br>- drive quotas (1 batch per 20 sites)<br>- duplicates, findings<br>- reconciliation slice (~1/30 of baseline ≈ 300–1,700 pages) | ~4,200–6,200 (REST costs more) | **7–11 min** |
| **Per day** | | **≈ 31,000** (~2.6 % of 1.2 M) | |

## 10. Cost estimate

**Sources and caveats:**
- Prices are retail list prices for one example region, **Norway East**, read from the Azure Retail Prices API on 2026-10-26.
- They exclude VAT and any EA, CSP or nonprofit discount.
- Usage figures are estimates and get re-checked after the pilot.

| Item | Unit price (Norway East) | Our usage | Per month |
|---|---|---|---|
| App Service B1 Linux (dashboard) | €0.0156/hour | always on | **€11.39** (NOK 123) |
| Functions, Flex Consumption, on demand | first 100 000 GB-s and 250 000 executions free per month, then NOK 0.0004/GB-s | ~58 min of runs/day × 2 GB instance ≈ 210 000 GB-s | **€0–4** (€0 with a 512 MB instance) |
| Log Analytics, Analytics plan | first 5 GB/month free per billing account, then €2.89/GB | 0.5–2.5 GB/month | **€0–7** |
| Log Analytics retention past 31 days | €0.126 per GB-month | ~10–20 GB kept up to 2 years | **€1–2.50** |
| Log search alert rules (frequency ≥ 15 min) | €0.44 per rule | 4 rules (+1 Sentinel rule, no extra charge) | **€1.76** |
| Table Storage, Standard LRS | €0.0436/GB-month; €0.0003 per 10 000 operations | ~3 GB, ~2 M operations | **< €0.50** |
| Logic App (consumption), Key Vault | €0.0001–0.0002 per action; €0.0264 per 10 000 operations | a handful of alerts | **< €0.10** |
| **Total** | | | **≈ €14–28/month** (≈ NOK 150–300) |

**What changes the total:**

- **Free Log Analytics allowance.** The 5 GB/month free allowance applies only if other workspaces on the same billing account don't already use it. If they do, add up to €7.
- **Dashboard hosting (D5).** Hosting the dashboard as an Azure Workbook instead of App Service saves €11.39 a month. The total drops to about €3–17.
- **First month.** The baseline adds about NOK 20 of Function time and €0.15 of Table writes, once.
- **Graph activity logs** (security control R2, into the existing Sentinel workspace) are **not included**:
  - The volume depends on all Graph traffic in the tenant, not just ours.
  - Sentinel pay-as-you-go is €4.66/GB.
  - Measure one week before deciding. Options are a filtering transformation, a cheaper table plan or an archive to storage, each still to be verified.
- **People time is not included:** the weekly review and acting on findings.

## 11. Security controls

Each control maps to a risk ID in the [risk register](templates/risk-register.md).

- **R1, code execution as the identity:**
  - dedicated RG
  - write access only through PIM
  - delete lock
  - basic-auth publishing disabled
  - pipeline-only deployment (Flex supports only package/OneDeploy deployment)
  - no Managed Identity Operator assignments
  - before deploying, a check of the subscription for anyone else, pipelines and custom roles included, who can assign roles, add federated credentials or change the code (`infra/check-takeover-paths.ps1`, pre-consent condition 7)
  - alerts on role assignments and federated credentials in the RG ("identity change"), and on any write to the code package ("code change")
- **R2, compromise:**
  - no inbound HTTP on the scanner
  - pinned dependencies
  - **Graph activity logs** (needs Entra ID P1/P2; up to 2 h latency) and **`AADManagedIdentitySignInLogs`** to Sentinel, with rules for:
    - non-GET calls
    - content downloads
    - OneDrive URLs
    - volume spikes
  - Conditional Access isn't available for managed identities.
- **R4, privacy:** the minimisation in §6.
- **R7, writes:** the GET-only client in §4.9.
- **R8, wrong grant:** scripted grant with verification and four-eyes review.

## 12. Options considered

See the ADRs for the full trade-off tables.

| Decision | Chosen | Main alternatives | Why |
|---|---|---|---|
| Scanner compute ([ADR-001](adr/ADR-001-scanner-compute-and-identity.md)) | Functions on Flex Consumption, Python 3.12 | Azure Automation (PowerShell 7.4/7.6; Python **3.10 only**), Container Apps Job | testable with pytest, native timers, managed identity, 30-min default timeout, cheap, the current platform. Linux Consumption retires 30 Sep 2028 |
| State + analytics ([ADR-002](adr/ADR-002-state-and-analytics-storage.md)) | Table Storage + Log Analytics | Log Analytics only, Azure SQL serverless, Azure Data Explorer / Fabric, Graph Data Connect | Log Analytics is append-only, so "current state" across millions of files is costly there. Tables give cheap mutable state; Log Analytics gives KQL, Sentinel, alerts and workbooks. Graph Data Connect sinks need a service principal (not a managed identity) and bill per object |
| Dashboard + alerts ([ADR-003](adr/ADR-003-dashboard-and-alerting.md)) | App Service web app + Azure Monitor alerts | Azure Workbook only, Static Web Apps, Sentinel analytics rules for everything | a clean UI with single-tenant sign-in and least-privilege data access. SWA's built-in Entra provider accepts any tenant, and its managed functions have no managed identity. Storage alerts aren't security incidents |

## 13. Decisions each organisation makes

Each decision has a product default. Record your own choices in your organisation's records.

| # | Decision | Product default |
|---|---|---|
| D1 | Include OneDrive personal sites? | **No**: SharePoint sites only |
| D2 | Thresholds | - large file 2 GiB<br>- alert on uploads ≥ **5 GiB**<br>- site growth ≥ **20 GB / 24 h**<br>- stale after **6 months**<br>- duplicates from 50 MB<br>- tenant warning at 80 %, alert at 90 % |
| D3 | A library on Microsoft's **automatic** or time-based version limits: compliant with "10 major versions"? | **Flag separately as "non-standard (automatic)"**. ⚠ Reading the automatic/time-based policy read-only isn't documented (only the admin cmdlet `Get-SPOListVersionPolicy`). If the pilot can't read it, the check covers `EnableVersioning` + `MajorVersionLimit` only. **Update 2026-10-26:** the daily check reads `$expand=VersionPolicies` (`DefaultTrimMode` 0 count / 1 time / 2 automatic, ⚠ community mapping, [details](api-verification.md#what-the-versionpolicies-values-mean)). Those libraries get `VersionPolicyMode` `automatic` or `time` and count as non-standard. If the expanded query fails, the check falls back to count limits and records `versionPolicies:<status>` in `ChecksFailed`. App-only still open. **Update 2026-10-28:** the site's own limit for new libraries is read the same way (`SiteVersionPolicyMode`); a failed read records `siteVersionPolicy:<status>` and leaves the fields empty |
| D4 | Workspace | **Dedicated `law-spm`**: isolated RBAC and retention, no Sentinel per-GB charge. Sentinel queries it cross-workspace |
| D5 | Dashboard hosting | **App Service B1** web app. A Workbook can be added later on the same KQL |
| D6 | Region | **Any region with Flex Consumption** (`location`; defaults to the resource group's region) |
| D7 | Tenant quota source | **Config value** with a "confirmed on" date. O2 is the alternative |
| D8 | Language | **Python 3.12**. PowerShell is possible, but testing and concurrency are weaker |
| D9 | Alert recipients | a shared mailbox (`alertEmail`) + one Teams channel |
| D10 | Store file names of flagged files? | **Yes, with 90-day retention**. The alternative is ids and site only, which makes findings hard to act on |
| D12 | Who gets the **SPM.Operator** role (may move files to the recycle bin)? | A small named group: M365 admins only, reviewed every quarter. Everyone else is **SPM.Reader** |
| D13 | Limits per action | **50 files** per action. Type the count to confirm from **10 files**. Duplicates always keep one copy |
| D14 | Later: a "move to second stage" action (empties first stage, which frees storage and stays restorable until day 93)? | **Not now.** Needs a delegated SharePoint permission. Revisit after the pilot |
| D15 | Merging duplicates (v0.4): which copy is kept by default? | **The copy changed longest ago**, as the likeliest original; the operator can pick another. A later refinement could fetch `createdDateTime` on demand |
| D16 | Merging copies that are in other sites | **Allowed after an extra confirmation** that people in those sites can open the kept file: their access isn't checked by the tool. Same-site merges only was the alternative |
| D17 | Version trimming (v0.5): default rule? | **Keep 10 major versions per file** (the version standard, `SPM_VERSION_STANDARD`), with minor versions for those 10. Microsoft's automatic mode and an age limit are the alternatives |
| D18 | Version trimming: who runs it, and how is it approved? | **A SharePoint admin runs `infra/trim-versions.ps1` with their own account**; the dashboard only plans. One change record per trim, a second admin reviews the plan and the script's hash, and the site owner agrees. For sites with records or legal holds (finance, HR), the DPO or records owner agrees first |
| D19 | The organisation's version limit for new libraries | **The version standard (10 by default)**, set once by a SharePoint admin: `Set-SPOTenant -EnableAutoExpirationVersionTrim $false -MajorVersionLimit 10 -ExpireVersionsAfterDays 0`. ⚠ The admin center accepts 100–50,000 at this level and Microsoft doesn't document the PowerShell range. If 10 is refused: 100 for the organisation and 10 per site with `Set-SPOSite`, or Microsoft's automatic limits. It changes new libraries only. `infra/check-tenant-storage.ps1` prints the current value |
| D20 | Archiving (v0.6): who decides, who runs it | The site owners agree (for a site without an owner, the M365 service owner), a change record is approved, and a SharePoint admin runs `infra/archive-sites.ps1` while a second admin reviews. Turning on Microsoft 365 Archive with pay-as-you-go billing is a separate decision for the M365 service owner and the Azure subscription owner |
| D21 | Approved exceptions (C4): who approves | The site owner asks, the M365 service owner approves in a change record, and a reviewed pull request in the organisation's deployment repository adds the entry to its exceptions file (`SPM_EXCEPTIONS_FILE`). At most 2 years, then decided again |
| D22 | Dashboard component library | **HeroUI v3** (React 19, Tailwind CSS v4, React Aria), with a neutral default theme; each organisation can supply its own theme, locale and time zone. The prototype is built this way. Details in [ADR-003](adr/ADR-003-dashboard-and-alerting.md#frontend-component-library-and-theming) |
| D11 | Page views in the stale check? | **No**: content activity only. Adding views needs O1 *and* turning report concealment off tenant-wide (a DPO decision) |

## 14. What to revisit as it grows

- **Beyond ~20 M items or ~2,000 sites:**
  - Graph Data Connect (SharePoint Files dataset) into Fabric or Azure Data Explorer for the inventory
  - keep delta for alerts
  - Graph Data Connect needs a service principal with a certificate, and adds about 45 min of overhead per run
- **Sharing and permission insights** would need `Sites.FullControl.All` through delta, which breaks least privilege. The Graph Data Connect Permissions dataset is the better route.
- **Graph change notifications** instead of hourly polling, if alerts must arrive within minutes.
- **SharePoint Advanced Management:** if it's licensed, its inactive-site and site-ownership policies overlap with checks here. Compare before extending.
- **Sentinel moves to the Defender portal after 31 Mar 2027.** Workbooks and analytics rules keep working; incident grouping moves to the Defender XDR engine.

## 15. Delivery plan

1. **Scanner + tests + Bicep.** Pilot on 3–5 sites (`SITE_ALLOWLIST`) to settle every **⚠ pilot** item ([list](api-verification.md#pilot-validation-list)), then run the full baseline overnight.
   - **Status:** the scanner is built (`scanner/`, with tests; see [test-plan.md](test-plan.md)), along with the infrastructure (`infra/`), the [deployment guide](deployment.md) and the [pilot plan](pilot.md). The next step for an organisation is deployment and permission grant by its own admins.
2. **Alerts:**
   - the rules
   - the action group
   - the Logic App and Workflows webhook
   - end-to-end alert tests
3. **Dashboard:** design pass ([against real pilot data](dashboard-design-pass.md), 2026-11-06), then build. The v0.4 merge is built only after its ⚠ checks pass on a test site ([section 16.5](#165-merge-duplicates-into-one-v04)).
4. **Go-live:**
   - code review
   - deploy checklist
   - runbook: setup, monitoring, troubleshooting, resetting delta tokens

## 16. Dashboard actions (v0.3)

**Change from v0.2.**
- In v0.2 the whole tool was read-only.
- In v0.3 the **scanner stays read-only** (same identity, same three read permissions).
- The **dashboard** can now move flagged files to the recycle bin, as the signed-in admin.
- No app identity gets write access to SharePoint.

### 16.1 What operators can do

| Action | Where in the UI | Not offered, and why |
|---|---|---|
| Move one or more flagged files to the site's recycle bin (up to 50 per action) | Flagged files (select + "Move to recycle bin"), site drawer, Duplicates (per copy; the last copy is protected) | **Permanent delete** is irreversible, so not offered |
| **Merge duplicates into one** (v0.4): keep one copy, replace the others with links to it (section 16.5) | Duplicates ("Merge into one" per group) | Replacing the copies *without* a link would break every path people use to reach the file |
| | | **Emptying recycle bins:** the first stage is a later option (D14); the second stage is permanent |
| | | **Deleting old versions** in the dashboard: trimming is permanent and needs a SharePoint admin, so the dashboard only **plans** it and an admin runs `infra/trim-versions.ps1` (section 16.6) |

### 16.2 How it works

```
 Operator's browser ──(Entra sign-in, Easy Auth: single tenant, app role SPM.Operator)──► app-spm-dashboard
     │  POST /api/actions/recycle { findingIds: [...] }   (+ anti-CSRF header)
     ▼
 Dashboard backend (App Service)
   1. checks the SPM.Operator role in the user's token (Global Admins bypass "assignment required")
   2. resolves each finding id → driveId, itemId, eTag from the latest findings snapshot
      (the API never accepts raw drive or item ids, so it can't be used as a general delete proxy)
   3. calls Microsoft Graph AS THE USER (delegated token from the Easy Auth token store):
        DELETE /drives/{driveId}/items/{itemId}   with  If-Match: <eTag from the scan>
      → 204: moved to the site's recycle bin · 412: file changed, skipped · 403: no access · other 4xx: skipped
   4. writes one SPM_Actions_CL row per file (who, what, result) and returns the grouped results
```

- **Permission:**
  - The dashboard's app registration gets **delegated `Files.ReadWrite.All`**, plus `openid`, `profile` and `offline_access`.
  - A delegated call can never do more than the user's own SharePoint rights allow. A SharePoint or Global Administrator doesn't automatically have access to every site's content, and the UI explains "no access" with the fix.
  - The docs say admin consent isn't required for this scope. We grant it up front anyway, because tenant consent policies may block user consent.
- **Hard blocks in the backend:**
  - The only Graph call allowed is `DELETE /drives/{id}/items/{id}`.
  - `POST …/permanentDelete` needs exactly the same permission, so it is blocked by path, along with every other write.
  - The backend never sends `Prefer: bypass-shared-lock` or `bypass-checked-out`.
- **Retention and records:**
  - Files with a record label are refused by SharePoint.
  - Files under a retention policy or hold are deleted, but a copy goes to the Preservation Hold Library, so storage doesn't drop.
  - The UI shows both outcomes.
- **Storage reality:**
  - Moving a file to the recycle bin **frees no storage**, because the first stage counts toward the site quota.
  - Space comes back when the first stage is emptied: the files move to the second stage, which doesn't count, and stay restorable until day 93.
  - The UI says this in the confirm dialog and the result message.
- **Audit:**
  - Every action is in `SPM_Actions_CL`, with actor UPN, file, site and result, kept 1 year.
  - Microsoft Purview has FileRecycled / FileDeleted events. ⚠ pilot: confirm a delegated Graph delete is logged under the operator's own identity.
- **Easy Auth setup:**
  - token store on
  - `loginParameters`: `response_type=code id_token`, `scope=openid offline_access profile https://graph.microsoft.com/Files.ReadWrite.All`
  - the client credential is a managed-identity federated credential, so no secret is stored
  - refresh with `/.auth/refresh`
  - the access token header is read server-side only

### 16.3 Safeguards (in the prototype now)

- **Confirm dialog:**
  - lists the files, total size and site count
  - explains the 93-day restore, that storage isn't freed, that it runs with your rights, and that changed files are skipped
  - the button repeats the verb (a UI writing rule)
- **Typing the number** of files is required from 10 files. At most 50 files per action.
- **Results are grouped by reason:** moved, no access, changed since scan, record label, kept by retention.
- **Duplicates:** the last remaining copy can't be moved.
- **Reader role:** no checkboxes and no action buttons.
- **Planned for the real build:**
  - Conditional Access requiring MFA and a compliant device for the operator group
  - a Sentinel rule on `SPM_Actions_CL` (e.g. > 200 files moved by one person in 1 hour)
  - a quarterly access review of SPM.Operator

### 16.3a As built (2026-11-11)

The design in 16.2 with the Easy Auth token store was replaced to meet 16.4:

- **A separate operator app registration** ("assignment required", app role `SPM.Operator`, delegated `openid` and `Files.ReadWrite.All`). A deployment can reuse it for archive sync: it then also has app role `SPM.ArchiveSync` and SharePoint delegated `AllSites.FullControl`, requested only by the sync flow. The dashboard's own app registration stays sign-in only, and Easy Auth's token store stays off, so readers never hold a write token.
- **Sign-in at the moment of the action.** `POST /api/actions/recycle` checks the selection (at most 50, ids in the scanner's formats) and keeps it for 10 minutes; the browser goes to the operator app's sign-in (authorization code with PKCE, `login_hint` the dashboard user, scope without `offline_access`). Entra applies Conditional Access to the operator app there.
- **Server-side code exchange.** `GET /api/actions/callback` swaps the code for the Graph token with the operator identity's federated credential (a user-assigned managed identity with no Azure role; no secret exists), checks the ID token's audience, tenant, nonce, object id (the same person as the dashboard session) and the `SPM.Operator` role, moves the files and drops the token. Each request is one use.
- **The only write call** is `DELETE /drives/{drive-id}/items/{item-id}` with `If-Match` on the eTag the scanner recorded; the transport refuses any other URL. Files without an open finding or an eTag are skipped.
- **Log first:** every file is written to `SPM_Actions_CL` as `Requested` before anything moves (if that fails, nothing moves) and again with its result. The log has its own data collection rule, so the dashboard can't write the scanner's tables. File names follow `SPM_FILE_NAMES_IN_LOGS`.
- **Merging duplicates** stays out of the live dashboard until v0.4.

Code: `dashboard/backend/spmdash/actions.py`; setup: [deployment.md](deployment.md), "Operator actions".

### 16.4 Go-live conditions from the pre-pilot review (H2, 2026-10-26)

As designed above, every sign-in, readers included, would put a `Files.ReadWrite.All` access token and a refresh token in the Easy Auth token store. A backend bug or a compromised web app would then act with every signed-in user's write rights. Before the actions go live:

- `Files.ReadWrite.All` is requested only for SPM.Operator, at action time: incremental consent, or a separate operator-only app registration with "assignment required". Readers never get a write token.
- No `offline_access`: no refresh token for the write scope.
- Conditional Access (MFA, compliant device, short sign-in frequency) on that app is a **condition**, not a plan.
- Operators act with dedicated admin accounts.

This is a design decision for the dashboard phase; the scanner pilot doesn't depend on it.

### 16.5 Merge duplicates into one (v0.4)

**Status:** designed, with D15 and D16 as in [section 13](#13-decisions-each-organisation-makes). Not built yet: the ⚠ checks at the end of this section come first, and each organisation's change approvals apply.

**What the operator sees.** In Duplicates, an expanded group shows a "Keep" choice per copy and a **Merge into one** button. The dialog lists the kept file and the copies to be replaced, warns when copies are in other sites, and needs an extra tick in that case (D16). The prototype shows the whole flow with simulated outcomes.

**What happens, per copy, as the signed-in operator:**

1. Upload `<copy name>.url` into the copy's folder: an internet shortcut (`[InternetShortcut]` / `URL=<kept file's link>`), the same kind of item SharePoint's own **New › Link** creates. `PUT /drives/{drive-id}/items/{parent-id}:/{name}.url:/content`, conflict behaviour `fail`.
2. Move the copy to the recycle bin: `DELETE /drives/{id}/items/{id}` with `If-Match` on the eTag from the last scan, as for any other action.
3. If step 2 fails (changed since the scan, no access, record label), delete the new link again, so nobody sees both a copy and a link. The copy stays as it was and the result says why.

**Why links, and their limits:**

- People who open the copy's old place, in the library or a synced folder, find a link with the same name that opens the kept file.
- Links to the *copy's* own URL, from Teams messages, pages or other files, still break: the info message says so and asks operators to check with the site owner.
- The link points at the kept file's URL. If that file is later moved or renamed, the link stops working. A stable form (for example a `Doc.aspx?sourcedoc={uniqueId}` link for Office files) is a pilot question.
- People who use a copy in another site may not have access to the kept file's site. The tool doesn't read permissions, so it asks the operator to confirm (D16).
- Storage is freed only when the recycle bins are emptied, as for every action. The copies' own version history goes to the recycle bin with them.

**What changes in the permission model.** No new permission: delegated `Files.ReadWrite.All` already covers creating files. But it is a **new kind of write**: v0.3 promised "recycle bin only". The backend gains exactly one more call, the upload of a `.url` file whose name and content it builds itself from two finding ids (copy and kept file), so a client can't upload arbitrary content. Each merge is logged in `SPM_Actions_CL` (action `MergeDuplicates`, kept file and copy ids, link item id, result).

**To verify before building** (⚠): a `.url` uploaded through Graph shows and opens as a link in a modern library and in Teams Files; the upload works with delegated `Files.ReadWrite.All` on sites where the operator can edit; how search and Copilot treat `.url` items; a link format that survives a rename.

### 16.6 Version trimming (v0.5, proposed)

**Why.** Old versions are often the biggest single use of storage. In an early local test run, old versions made up about nine tenths of one library's storage, most likely kept from before its 10-version limit. Lowering a library's limit doesn't remove existing versions: only a trim job does.

**What SharePoint offers** (Microsoft Learn, checked 2026-10-27; [details](api-verification.md#version-trimming-v05-checked-2026-10-27)):

- Trim jobs per site or library, with three rules: keep a number of major versions, delete versions older than a number of days, or Microsoft's automatic rule.
- **Trimmed versions are deleted permanently.** They bypass the recycle bin and can't be restored, unless a backup holds them.
- Only a **SharePoint or Global Administrator** can queue one, in SharePoint Online PowerShell. There is no Graph or REST API.
- Versions under a retention policy, eDiscovery hold or record label are kept: the job sets an expiry date instead.
- Jobs run in the background and can take days. They can be followed and stopped; versions already deleted stay deleted.

**So the tool doesn't trim.** Giving the scanner or the dashboard SharePoint admin rights would undo the read-only design, and permanent deletion contradicts "recycle bin only" (v0.3). Instead:

1. **The dashboard plans.** The site page shows each library's current files and old versions (check C3). An operator opens **Plan a trim** for a library or the whole site: it shows the old versions, the rule (default 10, D17), what the trim does and doesn't do, and the exact commands for the admin. Nothing in SharePoint changes.
2. **A change record** is approved for that site or library. The site owner agrees, and for sites with records or legal holds, the DPO or records owner too (D18).
3. **The admin runs `infra/trim-versions.ps1`** with their own account:
   - **Preview** (default): the plan, the site's lock state, the library's version policy, and a `-WhatIf` run. Changes nothing.
   - **Report** (optional): SharePoint's version storage report, a CSV in the site, to see what would be removed before running.
   - **Run**: needs `-ChangeRecord` and a typed confirmation of the site URL (and library name). It queues the job and prints a block for the change record.
   - **Progress** and **Stop**.

   The script refuses OneDrive, links that aren't a site collection, a minor-version limit above the major one, and report files outside the site. It prints its own SHA-256 for the second admin.
4. **Afterwards:** set the library's version limit to the standard, or the versions grow back. The scanner's next daily run shows the drop in the site's storage and in its old versions.

**Not in scope:** a trim button in the dashboard, tenant-wide trims (`New-SPOTenantApplyFileVersionPolicyJob`, preview, needs SharePoint Advanced Management), and changing library version settings from the tool.

**Keeping new libraries at the standard.** A trim cleans up the past; the organisation's own version limit decides what new libraries start with (500 by default). Setting it is decision D19. It doesn't change existing libraries, so the site and library checks still show any that drift.

### 16.7 Archiving and storage costs (v0.6, proposed)

**Why.** Inactive sites and old files take quota that the organisation would otherwise have to buy more of. Early local test runs found hundreds of gigabytes of files untouched for 2 years on single sites.

**What Microsoft offers** (Microsoft Learn, checked 2026-10-28; [details](api-verification.md#archive-costs-and-version-limits-v06-checked-2026-10-28)):

- **Microsoft 365 Archive** moves a site, or single files, to a cold tier. While archived they don't count toward the SharePoint storage quota. Nobody can open archived content; search, retention, holds and eDiscovery keep working.
- It costs **$0.05 per GB a month**, and only for the part where archived plus active storage exceed the quota. Storage beyond the quota costs **$0.20 per GB a month** on pay-as-you-go (in preview), or the Extra File Storage add-on at the agreed price. These are US list prices; your agreement may differ.
- Reactivation within 7 days is instant and free. Later it can take up to 24 hours. Microsoft's pages disagree about a reactivation charge, so the admin checks the price the admin center shows.
- Only a **SharePoint Administrator** (who is also a site collection admin of the site) can archive a site: `Set-SPOSiteArchiveState`, or the admin center. Channel sites, publishing sites and some older templates can't be archived.
- It needs Microsoft 365 Archive turned on, with pay-as-you-go billing in an Azure subscription.

**So the tool doesn't archive.** As with trimming, giving the tool SharePoint admin rights would undo the read-only design. Instead:

1. **The dashboard plans.** The **Archive** page shows what each way out of a full quota costs per 100 GB a month, the inactive sites largest first (channel sites left out), and the old large files in active sites per site. **Plan an archive** shows the site, what archiving does, and the exact commands.
2. **The site owners agree and a change record is approved** (D20).
3. **The admin runs `infra/archive-sites.ps1`** with their own account: **Preview** (default: size, last change, lock and archive state, and a `-WhatIf` run), **Archive** and **Reactivate** (each needs `-ChangeRecord` and a typed site URL), and **Status**. It refuses the root site, OneDrive and links that aren't a site collection, and prints its own SHA-256 for the second admin.
4. **Afterwards:** the next daily run shows the drop in the tenant total. ⚠ Pilot 18: how an archived site appears to getAllSites and the REST usage call, so the tenant total and the site checks treat it as archived, not as a failure.

**Single files:** with Microsoft 365 Archive on, editors can archive files themselves. The Archive page links each site's old large files for its owners. Automatic archiving of inactive files is a SharePoint Advanced Management preview and not part of this proposal.

**Not in scope:** an archive button in the dashboard, archiving many sites in one run, and turning on Microsoft 365 Archive or its billing (D20).

