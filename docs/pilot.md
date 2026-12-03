# Pilot plan

**Goal:** before scanning every site, prove on 3–5 sites that:

- the scanner is safe and fast enough
- its numbers match SharePoint
- the undocumented behaviours on the [pilot validation list](api-verification.md#pilot-validation-list) behave as the design assumes

**Duration:** about one week. **Deployment steps:** [deployment.md](deployment.md).

## 1. Choose the pilot sites

Pick sites that between them exercise every code path. Put a link to each in `SPM_SITE_ALLOWLIST`, comma-separated. Any link inside a site works (a library, a page, a file, a sharing link) and means the whole site, subsites included.

| Pick | Why |
|---|---|
| One **large media site** (lots of video, a big library) | page size, run duration, throttling, large-file and category findings |
| One **busy office site with several libraries** | incremental changes, versioning settings that differ, version overhead |
| One **Teams site** (group-connected), ideally with a private channel site | channel sites |
| One **communication site** (no group) | a site without a Microsoft 365 group |
| A site **with subsites** (classic sites often have them) | subsite libraries scanned with their site (pilot 15) |
| A site whose **recycle bin has items in both stages** (check in SharePoint first) | first and second stage, compared with the UI |

## 2. Before the first run

- [ ] The pre-consent conditions in [deployment.md](deployment.md#pre-consent-conditions) are done: PIM, delete lock, basic auth off, Graph activity logs and managed-identity sign-in logs to Sentinel, DPO review.
- [ ] The infrastructure is deployed with `SPM_SITE_ALLOWLIST` set and `SPM_PILOT_PROBES=true`.
- [ ] `grant-permissions.ps1` has run, and a second admin has reviewed its output: exactly two app roles (P1 and P3).
- [ ] A SharePoint admin has run `infra/check-tenant-storage.ps1` (read-only, their own account). `SPM_TENANT_QUOTA_BYTES` and `SPM_TENANT_QUOTA_CONFIRMED` are set from its output, or from SharePoint admin center → Storage. Keep its "Used" figure for day 2.
- [ ] Everyone involved knows the daily run reads **one storage figure from every SharePoint site**, not only the pilot sites, for the tenant total. Nothing else is read from those sites, and their URLs aren't stored.

## 3. Day by day

| When | Do | Look at |
|---|---|---|
| Day 1 | publish the code; let the hourly run start the baselines | run log: `Status`, `DurationSec`, `ItemsProcessed`, `Throttled`, `maxPageSize` |
| Day 1, after 1 h | **Resume check (pilot 3):** the media site's baseline pauses at the 10-minute budget, and the next run must resume it | `Probes.stats.resumeOk` vs `resumeExpired` |
| Day 2 | the first daily run (03:30 local) writes sites, libraries, recycle bins, tenant and findings | the probe report (query B below) |
| Day 2 | **Folder delete test (pilot 4):** a site owner creates a test folder with two small files in a pilot site, waits for one hourly run, then deletes the whole folder | after the next run, `Probes.p4_orphansRemoved`: 0 means SharePoint reported each child, > 0 means the cascade did the work |
| Day 2 | **Compare with SharePoint (pilot 5, 8, 11):** for each pilot site, compare storage with the admin center, and the recycle-bin stages with the site's recycle bin page. Compare the tenant total with the "Used" figure from `infra/check-tenant-storage.ps1`, run again on the same day | queries C and F below |
| Day 3–5 | watch the hourly runs stay at 1–3 minutes | query A |
| Day 3 | **Security check (pilot 9):** Graph activity logs contain the scanner's calls, and only GETs | query D (in the Sentinel workspace) |
| Day 5 | review results with Security and the DPO | spot-check that only flagged files have names in `SPM_Findings_CL` / `SPM_FileEvents_CL` |

## 4. Queries

Run queries A–C, E and F in the `law-spm` workspace. Query D runs in the Sentinel workspace.

**A. Run health**

```kusto
SPM_RunLog_CL
| where TimeGenerated > ago(3d)
| project TimeGenerated, RunType, Status, DurationSec, LibrariesProcessed, LibrariesBaseline,
          ItemsProcessed, Requests, EstimatedRU, Throttled, Errors, Notes
| order by TimeGenerated desc
```

**B. Pilot probes**: one row per pilot site, from the latest daily run:

```kusto
SPM_RunLog_CL
| where RunType == "Daily" and isnotempty(Probes)
| top 1 by TimeGenerated
| extend stats = Probes.stats, pageSize = Probes.p2_maxDeltaPageSize, resumeOk = Probes.p3_resumeOk,
         resumeExpired = Probes.p3_resumeExpired, orphans = Probes.p4_orphansRemoved
| mv-expand site = Probes.sites
| project TimeGenerated, pageSize, resumeOk, resumeExpired, orphans,
          siteId = tostring(site.siteId), spRest = site.p1_spRestAccess,
          graphQuotaUsed = site.p5_graphQuotaUsed, restUsageStorage = site.p5_restUsageStorage,
          versionFields = site.p6_versionFieldsReturned, versionPolicies = site.p6_versionPoliciesReadable,
          versionPolicySample = site.p6_versionPoliciesSample, recycleBin = site.p11_recycleBin, recycleByQuota = site.p11_quotaDeleted,
          storageByLibrary = site.p14_storageByLibrary
```

**C. Numbers to compare with SharePoint**

```kusto
SPM_Sites_CL
| where TimeGenerated > ago(1d)
| summarize arg_max(TimeGenerated, *) by SiteId
| join kind=leftouter (SPM_RecycleBins_CL | summarize arg_max(TimeGenerated, *) by SiteId) on SiteId
| project SiteUrl, StorageGB = round(StorageUsedBytes / 1073741824.0, 2), FileGB = round(FileBytes / 1073741824.0, 2),
          VersionOverheadGB = round(VersionOverheadBytes / 1073741824.0, 2), VersionOverheadSource, RecycleBinBytes, IsStale,
          NonStandardLibraries, SiteVersionPolicyMode, SiteMajorVersionLimit, VersionHeavyLibraries, FirstStageGB = round(FirstStageBytes / 1073741824.0, 2),
          SecondStageGB = round(SecondStageBytes / 1073741824.0, 2), RecycleStatus = Status, ChecksFailed
```

**D. The scanner's Graph calls** (Sentinel workspace). Replace the id with the identity's object id from the deployment output:

```kusto
MicrosoftGraphActivityLogs
| where TimeGenerated > ago(1d) and ServicePrincipalId == "<id-spm-scanner object id>"
| summarize calls = count() by RequestMethod, tostring(split(RequestUri, "?")[0])
| order by calls desc
```

Expected result: only `GET`, plus `POST …/$batch`.

**E. Libraries where old versions take most of the space** (check C3):

```kusto
SPM_Libraries_CL
| where TimeGenerated > ago(1d)
| summarize arg_max(TimeGenerated, *) by SiteId, ListId
| where IsVersionHeavy
| join kind=inner (SPM_Sites_CL | summarize arg_max(TimeGenerated, SiteUrl) by SiteId) on SiteId
| project SiteUrl, LibraryName, StorageGB = round(StorageBytes / 1073741824.0, 1),
          OldVersionsGB = round(VersionBytes / 1073741824.0, 1), OldVersionsPct = round(100.0 * VersionBytes / StorageBytes, 0),
          VersionPolicyMode, MajorVersionLimit
| order by OldVersionsGB desc
```

**F. Tenant total** (pilot 8). `UsedBytes` covers every site collection; `InScopeUsedBytes` only the pilot sites:

```kusto
SPM_Tenant_CL
| top 1 by TimeGenerated
| project TimeGenerated, UsedTB = round(UsedBytes / 1099511627776.0, 2), PercentUsed, IsComplete,
          SitesRead, SitesNotRead, SitesExcluded, InScopeUsedGB = round(InScopeUsedBytes / 1073741824.0, 1),
          QuotaTB = round(QuotaBytes / 1099511627776.0, 2), QuotaConfirmedDate
```

## 5. Exit criteria (all must hold before the full baseline)

- [ ] Three days of hourly runs: `Succeeded` or `Partial`, with no run longer than its budget.
- [ ] `Throttled` is under 1 % of `Requests`.
- [ ] No `ReadOnlyViolation` in Application Insights.
- [ ] Every pilot probe is answered, and the answers are written into [api-verification.md](api-verification.md) (✅ or ❌, with the date).
- [ ] Site storage matches the admin center within 5 %. If it doesn't, pick the other source (pilot 5).
- [ ] The tenant total (query F) has `IsComplete` true and is within 5 % of the script's "Used" figure. A larger gap is storage the scanner can't see (check C8): note what it is.
- [ ] Recycle-bin stages match the site's recycle bin page. If the second stage is denied, R20 applies: show the first stage only, with no new permission without a new change request.
- [ ] Graph activity logs show only GET (and `$batch`) for the scanner.
- [ ] Security and the DPO sign off.

## 6. After the pilot: full baseline

1. Set `scanAllSites = true` and clear `siteAllowlist` in your `main.bicepparam` (in your deployment repository), commit, and redeploy, so all non-personal sites are in scope. With `scanAllSites = false`, an empty allow-list stops the scanner.
2. For the first night, set `SPM_HOURLY_SCHEDULE` to `0 */15 * * * *` ("catch-up mode"). The lease keeps runs from overlapping.
3. Watch query A, and check progress with `python -m spm status` from `scanner/` (with `SPM_STATE_TABLE_ENDPOINT` set). When no library is left in `baseline`, set the schedule back to `0 5 * * * *`.
4. Set `SPM_PILOT_PROBES=false`.
5. With many sites, the daily site checks may not fit the 10-minute budget. The run log then notes "Site checks stopped at the time budget". The next daily run starts with the sites checked longest ago (the biggest first among those), so every site still gets its turn over a few days. To check them all in one night, raise `SPM_RUN_BUDGET_SECONDS` to at most `1080`: the function's own limit is 20 minutes (`host.json`), and the run needs a little time after the budget to write its rows. The budget is a ceiling, not a timer: runs that finish early cost the same as before.
