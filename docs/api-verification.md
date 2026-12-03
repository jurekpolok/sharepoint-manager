# API verification log

Everything below was checked on **2026-10-26** against Microsoft Learn, plus one Microsoft 365 developer blog post for the Teams connector retirement. The checks were AI-assisted, so re-read the linked page before you rely on a claim in a formal decision. Dates in particular have moved more than once.

**Verdicts:**

- **✅ Confirmed:** the docs say so.
- **⚠ Partly / undocumented:** we design defensively and validate it in the pilot.
- **❌ Contradicted:** the docs say otherwise, and the design was changed.

## Microsoft Graph: sites, drives, delta

| Claim | Verdict | Design consequence | Source |
|---|---|---|---|
| `GET /drives/{id}/root/delta` accepts app-only `Sites.Read.All`; `Files.Read.All` is listed as least privileged | ✅ | `Sites.Read.All` alone covers discovery + delta | [driveitem-delta](https://learn.microsoft.com/en-us/graph/api/driveitem-delta?view=graph-rest-1.0) |
| `$select`, `$expand`, `$top` supported on delta; max page size | ✅ / ⚠ undocumented | estimates assume 200 items/page; the pilot measures the real size | driveitem-delta, [delta overview](https://learn.microsoft.com/en-us/graph/delta-query-overview) |
| `nextLink` while more pages remain, `deltaLink` on the last page, never both | ✅ | cursor logic | driveitem-delta |
| Invalid token → **HTTP 410 Gone** + `Location` header with a fresh enumeration URL | ✅ | key on 410 + Location | driveitem-delta |
| Resync error-code names | ⚠ inconsistent between pages (`resyncChangesApplyDifferences` vs `resyncApplyDifferences`, `resyncRequired`) | don't depend on the names; walk `innererror` only for logging | driveitem-delta, [OneDrive errors](https://learn.microsoft.com/en-us/onedrive/developer/rest-api/concepts/errors) |
| `parentReference.path` not returned in delta; folder rename doesn't return descendants | ✅ | never store paths; keep `webUrl` for flagged files and refresh it weekly | driveitem-delta |
| Deleted items on SharePoint omit `name` (and `cTag`) | ✅ | item index keyed by id holds size/ext/site | driveitem-delta |
| Same item may appear multiple times; last occurrence wins | ✅ | upsert semantics | driveitem-delta, delta overview |
| Folder delete reports each child individually | ⚠ undocumented | cascade via `parentId` + 30-day rolling reconciliation | driveitem-delta |
| Delta token lifetime for drives | ⚠ undocumented (lifetimes are only given for directory objects, education and Outlook) | treat any token as expirable; health alert on repeated resyncs | delta overview |
| Saved `nextLink` still resumable after an hour | ⚠ undocumented | fall back to re-baseline on 410 | — |
| Delta supported only on root for SharePoint | ⚠ not stated in v1.0 docs; all documented paths are `/root/delta` | we only use `/root/delta` | driveitem-delta |
| `deltashowsharingchanges` requires `Sites.FullControl.All` | ✅ | **we don't track sharing** | driveitem-delta, [scan guidance](https://learn.microsoft.com/en-us/onedrive/developer/rest-api/concepts/scan-guidance) |
| Hashes: `quickXorHash` is the only one guaranteed on SharePoint/OneDrive for Business; `sha256Hash` "don't use"; hashes "if available" | ✅ | duplicates on quickXorHash + size; tolerate null | [hashes](https://learn.microsoft.com/en-us/graph/api/resources/hashes?view=graph-rest-1.0) |
| `GET /sites/getAllSites` is v1.0, app-only `Sites.Read.All` | ✅ | site discovery | [site-getallsites](https://learn.microsoft.com/en-us/graph/api/site-getallsites?view=graph-rest-1.0) |
| Site collection archive state via `siteCollection.archivalDetails.archiveStatus` | documented field; ⚠ pilot: confirm it is returned by rolling discovery or a direct site read for an archived site with the scanner identity | skip only explicit `recentlyArchived`, `fullyArchived`, or `reactivating` states; verify a formerly archived site is readable before resuming | [siteArchivalDetails](https://learn.microsoft.com/en-us/graph/api/resources/sitearchivaldetails?view=graph-rest-1.0) |
| A `$filter` on `isPersonalSite` for getAllSites | ⚠ undocumented | filter personal sites client-side (URL + property) | site-getallsites, [site-list](https://learn.microsoft.com/en-us/graph/api/site-list?view=graph-rest-1.0) |
| `GET /sites/{id}/sites` lists a site's subsites: v1.0, application `Sites.Read.All` is the least privileged permission (checked 2026-10-27; page updated 2025-07-23) | ✅ / ⚠ the page doesn't mention `$select` or paging, or say whether only direct children come back | the whole site collection is scanned: subsite libraries are listed through it. The walk follows `@odata.nextLink`, reads each subsite once even if a deeper one is returned again, and stops at 100 subsites (pilot 15) | [site-list-subsites](https://learn.microsoft.com/en-us/graph/api/site-list-subsites?view=graph-rest-1.0) |
| Whether getAllSites returns subsites as well as site collections | ⚠ undocumented | either way a subsite is read with its site collection, never as a site of its own (`Probes.stats.subsitesInSites`) | site-getallsites |
| Sharing links carry their site in the path (`/:x:/s/<site>/…`, `/:x:/t/<team>/…`, `/:x:/r/<full path>`) | ⚠ undocumented URL format | links in the settings and for local-run are resolved from the URL alone; other forms are refused with a message. No `/shares` call, which could redeem the link | observed in SharePoint |
| `Sites.Selected` can enumerate sites / call getAllSites / search | ❌ | `Sites.Selected` rejected for a tenant-wide scanner | getAllSites, [site-search](https://learn.microsoft.com/en-us/graph/api/site-search?view=graph-rest-1.0), [selected permissions](https://learn.microsoft.com/en-us/graph/permissions-selected-overview) |
| Granting `Sites.Selected` per site needs `Sites.FullControl.All` for the granter | ✅ | adds ops cost per site | [site-post-permissions](https://learn.microsoft.com/en-us/graph/api/site-post-permissions?view=graph-rest-1.0) |
| Drive `quota` fields: total, used, remaining, deleted (recycle bin), state | ✅ fields / ⚠ whether per library or per site collection | pilot compares `quota.used` with `site.Usage.Storage` and the admin center | [quota](https://learn.microsoft.com/en-us/graph/api/resources/quota?view=graph-rest-1.0) |
| Graph exposes library versioning settings | ❌ (list/listInfo have no versioning properties) | **SharePoint REST permission (P3) required** | [list](https://learn.microsoft.com/en-us/graph/api/resources/list?view=graph-rest-1.0), [listInfo](https://learn.microsoft.com/en-us/graph/api/resources/listinfo?view=graph-rest-1.0) |
| Graph exposes site collection admins for non-group sites | ❌ | SharePoint REST | [site](https://learn.microsoft.com/en-us/graph/api/resources/site?view=graph-rest-1.0) |
| `GET /groups/{id}/owners`: least-privileged app permission `GroupMember.Read.All` (no longer used: owners aren't read) | ✅ | P2 | [group-list-owners](https://learn.microsoft.com/en-us/graph/api/group-list-owners?view=graph-rest-1.0) |
| Site → group mapping on the Graph site resource | ❌ (only group → site documented) | use SharePoint REST `site.GroupId` | site, [group-list](https://learn.microsoft.com/en-us/graph/api/group-list?view=graph-rest-1.0) |
| `$batch` max 20 requests; each inner request throttled individually, SDKs don't retry inner 429s | ✅ | retry inner 429s ourselves | [JSON batching](https://learn.microsoft.com/en-us/graph/json-batching), [Graph throttling](https://learn.microsoft.com/en-us/graph/throttling) |

## SharePoint Online: throttling, REST, reports, storage

| Claim | Verdict | Design consequence | Source |
|---|---|---|---|
| RU costs: single GET and delta **with** token = 1 RU; multi-item and delta **without** token = 2 RU; permission operations = 5 RU; REST/CSOM higher, with internal limits | ✅ | prefer Graph; budget 2 RU per baseline page | [SharePoint throttling](https://learn.microsoft.com/en-us/sharepoint/dev/general-development/how-to-avoid-getting-throttled-or-blocked-in-sharepoint-online) |
| Per-app limits are **per minute and per 24 h**: ≤1k licences 1,250/min and 1.2 M/day; 1k–5k 2,500 and 2.4 M; 5k–15k 3,750 and 3.6 M; 15k–50k 5,000 and 4.8 M; 50k+ 6,250 and 6 M. A tenant-wide 5-min bucket is shared by all apps | ❌ (I first assumed a 5-min per-app window) | limiter targets ≤ 40 % of the per-minute budget; baseline at night | SharePoint throttling |
| SharePoint returns IETF `RateLimit-*` headers | ❌ "does not return or support" them (leftover text on the same page says otherwise) | reactive throttling only: Retry-After + AIMD | SharePoint throttling |
| 429 (app over limit) vs 503 (service load), both with Retry-After; throttled calls still count | ✅ | retry policy | SharePoint throttling |
| User-Agent `NONISV\|Company\|App/Version` for in-house apps; decorated traffic is prioritised | ✅ | `NONISV\|<organisation>\|SharePointManager/<version>`, the name from `SPM_ORGANISATION` | SharePoint throttling |
| A managed identity can call SharePoint REST app-only (Microsoft tutorial assigns an "Office 365 SharePoint Online" app role to a Function's MI via `New-MgServicePrincipalAppRoleAssignment`) | ✅ mechanism / ⚠ `Sites.Read.All` on MI not shown explicitly | first pilot call verifies it | [SharePoint webhooks azd tutorial](https://learn.microsoft.com/en-us/sharepoint/dev/apis/webhooks/sharepoint-webhooks-using-azd-template), [app-only](https://learn.microsoft.com/en-us/sharepoint/dev/solution-guidance/security-apponly-azuread) |
| List properties `EnableVersioning`, `EnableMinorVersions`, `MajorVersionLimit`, `MajorWithMinorVersionsLimit` | ✅ in CSOM / ⚠ the archived REST reference omits the limit properties | pilot confirms they come back via REST `$select` | [CSOM List](https://learn.microsoft.com/en-us/dotnet/api/microsoft.sharepoint.client.list?view=sharepoint-csom) |
| Reading automatic/time-based version policies read-only (REST `VersionPolicies` etc.) | ⚠ undocumented; only the admin cmdlet `Get-SPOListVersionPolicy` is documented. ✅ readable delegated with `$expand=VersionPolicies` (local test run, 2026-10-26); app-only open | D3: the daily check reads it ([values](#what-the-versionpolicies-values-mean)), and falls back to count limits if the expanded query fails | [library version limits](https://learn.microsoft.com/en-us/sharepoint/library-version-limits), [org version limits](https://learn.microsoft.com/en-us/sharepoint/set-default-org-version-limits) |
| A site's own version limit for new libraries, read-only: REST `GET /_api/site/VersionPolicyForNewLibrariesTemplate?$expand=VersionPolicies` | ⚠ undocumented. Microsoft documents only `Get-SPOSite … EnableAutoExpirationVersionTrim, ExpireVersionsAfterDays, MajorVersionLimit` (SharePoint admin). The REST call and the meaning of `MajorVersionLimit = −1` (site follows the organisation) come from PnP CLI `spo site versionpolicy get`. Checked 2026-10-28 | daily check reads it (`SiteVersionPolicyMode`). ✅ readable delegated (local run 2026-10-28); the `−1` case and app-only are pilot 16 | [site version limits](https://learn.microsoft.com/en-us/sharepoint/site-version-limits), [PnP CLI source](https://github.com/pnp/cli-microsoft365/blob/main/src/m365/spo/commands/site/site-versionpolicy-get.ts) |
| Version-limit defaults: Manual, 500 major versions; org → site → library inheritance; org changes reach only new libraries | ✅ | the "10 versions" standard must be checked per library | [version history limits](https://learn.microsoft.com/en-us/sharepoint/document-library-version-history-limits) |
| Version storage usage report jobs are read-only | ❌ they **write a CSV into a library** and need admin rights (that page also names the *delete* cmdlet where it means the report cmdlet) | excluded from the tool | [version usage report](https://learn.microsoft.com/en-us/sharepoint/tutorial-generate-version-usage-report) |
| `Site.Usage` → `UsageInfo.Storage`, `StoragePercentageUsed` | ✅ exist / ⚠ units and refresh rate undocumented | pilot validates against the admin center | [UsageInfo](https://learn.microsoft.com/en-us/dotnet/api/microsoft.sharepoint.client.usageinfo?view=sharepoint-csom) |
| `Web.LastItemUserModifiedDate`, `Site.GroupId`, `User.IsSiteAdmin` | ✅ exist / ⚠ semantics and `siteusers?$filter=IsSiteAdmin eq true` usage undocumented | pilot | [CSOM Web](https://learn.microsoft.com/en-us/dotnet/api/microsoft.sharepoint.client.web?view=sharepoint-csom), [Site](https://learn.microsoft.com/en-us/dotnet/api/microsoft.sharepoint.client.site?view=sharepoint-csom), [User](https://learn.microsoft.com/en-us/dotnet/api/microsoft.sharepoint.client.user?view=sharepoint-csom) |
| `getSharePointSiteUsageDetail`: `Reports.Read.All`; 302 to a short-lived CSV; D7–D180 | ✅ | — | [site usage detail](https://learn.microsoft.com/en-us/graph/api/reportroot-getsharepointsiteusagedetail?view=graph-rest-1.0) |
| Concealment keeps Site Id in clear text | ❌ it hides **Site IDs and URLs** (on by default, applies to Graph reports too) | **`Reports.Read.All` dropped from the default request (O1/D11)** | [activity reports](https://learn.microsoft.com/en-us/microsoft-365/admin/activity-reports/activity-reports?view=o365-worldwide), [site usage report](https://learn.microsoft.com/en-us/microsoft-365/admin/activity-reports/sharepoint-site-usage-ww?view=o365-worldwide) |
| Report data latency | ⚠ "usually 24–72 h"; storage excludes the last 24–48 h | not used for alerts | activity reports, [site storage limits](https://learn.microsoft.com/en-us/sharepoint/manage-site-collection-storage-limits) |
| A read-only API for tenant storage **capacity** | ❌ none in Graph. CSOM `Tenant.StorageQuota` exists, but its app-only permission is undocumented (samples use `Sites.FullControl.All`) | quota = config value (D7) or licence-derived (O2) | [Tenant.StorageQuota](https://learn.microsoft.com/en-us/previous-versions/office/sharepoint-csom/dn174972(v=office.15)), [Get-SPOTenant](https://learn.microsoft.com/en-us/powershell/module/sharepoint-online/get-spotenant?view=sharepoint-ps) |
| Capacity = 1 TB + 10 GB per licence (+ Extra File Storage); OneDrive not included | ✅ | O2 formula | [SharePoint limits](https://learn.microsoft.com/en-us/office365/servicedescriptions/sharepoint-online-service-description/sharepoint-online-limits) |
| `subscribedSkus` least privilege `LicenseAssignment.Read.All`; returns units, not storage | ✅ | O2 | [subscribedsku-list](https://learn.microsoft.com/en-us/graph/api/subscribedsku-list?view=graph-rest-1.0) |
| `sharepointSettings` (`SharePointTenantSettings.Read.All`) has storage-limit flags, not capacity | ✅ | not needed | [sharepointSettings](https://learn.microsoft.com/en-us/graph/api/sharepointsettings-get?view=graph-rest-1.0) |
| Graph Data Connect: SharePoint Files dataset exists; sinks require **service-principal** auth; billed per 1,000 objects; ~45 min overhead per run | ✅ | alternative for > 20 M items only | [GDC datasets](https://learn.microsoft.com/en-us/graph/data-connect-datasets), [GDC FAQ](https://learn.microsoft.com/en-us/graph/data-connect-faq) |

## Azure platform

| Claim | Verdict | Design consequence | Source |
|---|---|---|---|
| Flex Consumption is GA; all triggers incl. timer supported (Blob needs Event Grid) | ✅ | scanner host | [Functions hosting](https://learn.microsoft.com/en-us/azure/azure-functions/functions-scale), [Flex plan](https://learn.microsoft.com/en-us/azure/azure-functions/flex-consumption-plan) |
| Flex timeout default 30 min, max unbounded (60-min scale-in grace) | ✅ | 10-min budget is well inside | Functions hosting |
| Flex Python 3.10–3.14 | ✅ | Python 3.12 | Flex plan |
| Flex: OneDeploy only, no slots, one app per plan, **no `WEBSITE_TIME_ZONE`** | ✅ | UTC schedules; pipeline deploy | [deployment technologies](https://learn.microsoft.com/en-us/azure/azure-functions/functions-deployment-technologies) |
| Flex available in Norway East, Norway West, Sweden Central, North and West Europe | ✅ (via `az functionapp list-flexconsumption-locations`) | D6 | [Flex how-to](https://learn.microsoft.com/en-us/azure/azure-functions/flex-consumption-how-to) |
| Linux Consumption plan retires 30 Sep 2028 | ✅ | don't build on it | [Consumption plan](https://learn.microsoft.com/en-us/azure/azure-functions/consumption-plan) |
| Azure Automation: 3 h fair share; PowerShell 7.6/7.4/5.1; **Python 3.10 only** | ✅ | weaker fit for Python | [runbook execution](https://learn.microsoft.com/en-us/azure/automation/automation-runbook-execution), [runbook types](https://learn.microsoft.com/en-us/azure/automation/automation-runbook-types) |
| Logs Ingestion API: DCR `kind: Direct` has its own endpoint (no DCE) unless Private Link; can't add a DCE to an existing DCR | ✅ | create the DCR as Direct from day one | [Logs Ingestion API](https://learn.microsoft.com/en-us/azure/azure-monitor/logs/logs-ingestion-api-overview) |
| Sender needs **Monitoring Metrics Publisher** on the DCR; custom tables `_CL` must exist first | ✅ | RBAC + Bicep order | Logs Ingestion API |
| Limits: 1 MB per call, 64 KB per field, 2 GB/min, 12k requests/min per DCR | ✅ | chunked uploads (the SDK does this) | [service limits](https://learn.microsoft.com/en-us/azure/azure-monitor/fundamentals/service-limits) |
| Legacy HTTP Data Collector API support ended 14 Sep 2026 | ✅ | not used | [Data Collector API](https://learn.microsoft.com/en-us/previous-versions/azure/azure-monitor/logs/data-collector-api) |
| Table plans: Analytics = full alerts; Basic = simple log alerts only; Auxiliary = no alerts | ✅ | all SPM tables on Analytics | [table plans](https://learn.microsoft.com/en-us/azure/azure-monitor/logs/logs-table-plans) |
| Retention default 30 days (90 with Sentinel), up to 2 years interactive | ✅ | per-table retention set in Bicep | [retention](https://learn.microsoft.com/en-us/azure/azure-monitor/logs/data-retention-configure) |
| Sentinel Azure-portal experience ends after **31 Mar 2027** (Defender portal); workbooks and analytics rules keep working | ✅ | no impact on SPM tables | [Sentinel in Defender](https://learn.microsoft.com/en-us/azure/sentinel/microsoft-sentinel-defender-portal), [move to Defender](https://learn.microsoft.com/en-us/azure/sentinel/move-to-defender) |
| Action groups have a native Teams action | ❌ | Logic App → Workflows webhook | [action groups](https://learn.microsoft.com/en-us/azure/azure-monitor/alerts/action-groups) |
| Office 365 Connectors in Teams retired (final shutdown May 2026); replacement: Workflows "When a Teams webhook request is received" | ✅ | Workflows webhook | [M365 dev blog](https://devblogs.microsoft.com/microsoft365dev/retirement-of-office-365-connectors-within-microsoft-teams/) |
| Workflows webhook set to "Anyone" = the URL is the credential; payload ≤ ~28 KB | ✅ partly | URL in Key Vault; small cards | [Teams connector](https://learn.microsoft.com/en-us/connectors/teams/), [securing Logic Apps](https://learn.microsoft.com/en-us/azure/logic-apps/logic-apps-securing-a-logic-app) |
| Conditional Access for workload identities covers managed identities | ❌ "Managed identities aren't covered" | no CA for the scanner; rely on RBAC and detections | [CA workload identities](https://learn.microsoft.com/en-us/entra/identity/conditional-access/workload-identity) |
| `AADManagedIdentitySignInLogs` via Entra diagnostic settings (Security Administrator) | ✅ | detection input | [table reference](https://learn.microsoft.com/en-us/azure/azure-monitor/reference/tables/aadmanagedidentitysigninlogs) |
| Graph activity logs: **Entra ID P1/P2 required**; `MicrosoftGraphActivityLogs` with AppId, ServicePrincipalId, RequestMethod, RequestUri; latency ≤ 30 min typical, up to 2 h | ✅ / ⚠ MI requests not named explicitly | pre-consent condition; pilot confirms MI rows appear | [Graph activity logs](https://learn.microsoft.com/en-us/graph/microsoft-graph-activity-logs-overview) |
| Least role to grant Microsoft Graph app roles: Privileged Role Administrator (Global Administrator may be needed in practice) | ✅ with caveat | §8.3 | [grant admin consent](https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/grant-admin-consent), [appRoleAssignedTo](https://learn.microsoft.com/en-us/graph/api/serviceprincipal-post-approleassignedto?view=graph-rest-1.0) |
| "Assignment required" also restricts Global Administrators | ❌ it "will not be applicable" to them | dashboard checks the app role in code too | [restrict app to users](https://learn.microsoft.com/en-us/entra/identity-platform/howto-restrict-your-app-to-a-set-of-users) |
| App Service Easy Auth can be single-tenant + assignment required | ✅ | dashboard auth | [Easy Auth with Entra](https://learn.microsoft.com/en-us/azure/app-service/configure-authentication-provider-aad) |
| SWA built-in Entra provider limited to one tenant; SWA managed functions support MI | ❌ / ❌ | SWA rejected | [SWA auth](https://learn.microsoft.com/en-us/azure/static-web-apps/authentication-authorization), [SWA APIs](https://learn.microsoft.com/en-us/azure/static-web-apps/apis-functions) |
| **Log Analytics Data Reader** exists and supports table conditions; Log Analytics Reader is far broader | ✅ | dashboard role | [manage access](https://learn.microsoft.com/en-us/azure/azure-monitor/logs/manage-access) |
| `azure-monitor-query` LogsQueryClient (2.x); query limits 500k rows / ~100 MB / 10 min | ✅ | dashboard backend | [monitor-query readme](https://learn.microsoft.com/en-us/python/api/overview/azure/monitor-query-readme) |
| Table Storage: keys can't contain `/ \ # ?` or control chars; batch ≤ 100 entities, same partition, ≤ 4 MiB; entity ≤ 1 MiB | ✅ | hex-encode hashes; batch per drive | [Table data model](https://learn.microsoft.com/en-us/rest/api/storageservices/understanding-the-table-service-data-model), [batch transactions](https://learn.microsoft.com/en-us/rest/api/storageservices/performing-entity-group-transactions) |

## Dashboard actions and recycle bins (v0.3)

| Claim | Verdict | Design consequence | Source |
|---|---|---|---|
| `DELETE /drives/{id}/items/{id}` moves the item to the recycle bin (204), not a permanent delete | ✅ | the only write the dashboard makes | [driveitem-delete](https://learn.microsoft.com/en-us/graph/api/driveitem-delete?view=graph-rest-1.0) |
| `If-Match` (eTag or cTag) is supported; a mismatch returns 412 and nothing is deleted | ✅ | eTag from the scan; 412 = "changed since scan, skipped" | driveitem-delete, [Graph errors](https://learn.microsoft.com/en-us/graph/errors) |
| Delegated `Files.ReadWrite` is listed as least privileged, but only covers the user's own files. `Files.ReadWrite.All` covers site libraries the user can edit | ⚠ partly (the "practical minimum" is an inference) | delegated `Files.ReadWrite.All` | driveitem-delete, [permissions reference](https://learn.microsoft.com/en-us/graph/permissions-reference) |
| Delegated `Files.ReadWrite.All` does not require admin consent; delegated calls never exceed the user's own rights | ✅ | grant admin consent up front anyway (tenant consent policies) | permissions reference, [permissions overview](https://learn.microsoft.com/en-us/graph/permissions-overview) |
| `POST …/items/{id}/permanentDelete` exists in v1.0 and needs **the same permissions** as DELETE | ✅ | **blocked by path in the backend** | [driveitem-permanentdelete](https://learn.microsoft.com/en-us/graph/api/driveitem-permanentdelete?view=graph-rest-1.0) |
| Lock bypass (`Prefer: bypass-shared-lock`, `bypass-checked-out`) is documented. No delete-specific error codes for locked, checked-out or retained items | ⚠ | never send bypass; record any 4xx as "skipped" with the raw error | driveitem-delete, Graph errors |
| Graph `GET /sites/{id}/recycleBin/items` is **beta only**, with no stage property and no deletedBy. Restore exists only for SharePoint Embedded containers | ❌ for our needs | scanner uses SharePoint REST instead | [recyclebin-list-items](https://learn.microsoft.com/en-us/graph/api/recyclebin-list-items?view=graph-rest-beta), [recycleBinItem](https://learn.microsoft.com/en-us/graph/api/resources/recyclebinitem?view=graph-rest-beta) |
| CSOM/REST `Site.GetRecycleBinItems(…, itemState)` with FirstStageRecycleBin=1 / SecondStageRecycleBin=2; RecycleBinItem has Size, ItemState, DeletedDate, DeletedBy | ✅ (REST URL syntax not shown on these pages) | sum `Size` per stage; never store DeletedBy | [RecycleBinItemState](https://learn.microsoft.com/en-us/dotnet/api/microsoft.sharepoint.client.recyclebinitemstate), [MS-CSOMSPT](https://learn.microsoft.com/en-us/openspecs/sharepoint_protocols/ms-csomspt/b8edcba5-459c-4e3a-a7a5-3234570d1bf8) |
| App-only `Sites.Read.All` can read the second-stage recycle bin | ⚠ undocumented (the UI needs site collection admin) | pilot item 11; no escalation without a new change | [site collection recycle bin](https://learn.microsoft.com/en-us/sharepoint/restore-deleted-items-from-site-collection-recycle-bin) |
| 93 days in total across both stages; emptying the first stage moves items to the second stage | ✅ | UI copy | site collection recycle bin, [Purview retention for SharePoint](https://learn.microsoft.com/en-us/purview/retention-policies-sharepoint) |
| **The first stage counts toward the site quota. The second stage does not** (except subsites), and is capped at 200% of the site quota | ✅ | moving to the recycle bin frees nothing; storage layers count the first stage only | site collection recycle bin |
| A retention policy or hold keeps a copy in the Preservation Hold Library; record-labelled items can't be deleted | ✅ | per-file result messages | Purview retention for SharePoint, [retention](https://learn.microsoft.com/en-us/purview/retention) |
| Easy Auth: token store + `X-MS-TOKEN-AAD-ACCESS-TOKEN`; `loginParameters` with `scope=`; `/.auth/refresh` needs `offline_access`; a managed-identity credential can replace the client secret | ✅ | delegated Graph calls from the backend | [Easy Auth tokens](https://learn.microsoft.com/en-us/azure/app-service/configure-authentication-oauth-tokens), [Graph as user](https://learn.microsoft.com/en-us/azure/app-service/scenario-secure-app-access-microsoft-graph-as-user) |
| Purview has FileRecycled / FileDeleted events; whether a Graph delegated delete is logged under the user's identity | ✅ / ⚠ undocumented | keep our own action log; pilot item 13 | [audit activities](https://learn.microsoft.com/en-us/purview/audit-log-activities) |

### Merge duplicates into one (v0.4): to verify before building

| Claim | Verdict | Design consequence | Source |
|---|---|---|---|
| A `.url` internet shortcut uploaded through Graph (`PUT …:/{name}.url:/content`) shows and opens as a link in a modern document library, like an item from **New › Link** | ⚠ verify | the link mechanism of the merge | try on a test site |
| The upload works with delegated `Files.ReadWrite.All` wherever the operator can edit | ⚠ verify (expected) | no new permission | Graph `driveitem-put-content` |
| A link format that still works after the kept file is renamed or moved | ⚠ verify | otherwise links break on rename (R22) | try `Doc.aspx?sourcedoc=` for Office files |
| How search and Copilot treat `.url` items | ⚠ verify | user-facing note | test tenant |

### Version trimming (v0.5): checked 2026-10-27

| Claim | Verdict | Design consequence | Source |
|---|---|---|---|
| Trim jobs delete versions **permanently**: they bypass the recycle bin and can't be recovered without a backup | ✅ | the tool doesn't trim; an admin runs a reviewed script after a change record (R24) | [Trim existing versions](https://learn.microsoft.com/en-us/sharepoint/trim-versions), [New-SPOSiteFileVersionBatchDeleteJob](https://learn.microsoft.com/en-us/powershell/module/sharepoint-online/new-spositefileversionbatchdeletejob) |
| Queued by a SharePoint or Global Administrator in SharePoint Online PowerShell; no Graph or REST API is documented | ✅ / ⚠ the overview page also says "site admins" can trim | `infra/trim-versions.ps1` uses `Connect-SPOService` with the admin's own account | Trim existing versions, [version history limits](https://learn.microsoft.com/en-us/sharepoint/document-library-version-history-limits) |
| Rules: count limits (`-MajorVersionLimit` with `-MajorWithMinorVersionsLimit`), `-DeleteBeforeDays` (at least 30, and always deletes versions from before 1 Jan 2023), `-Automatic` | ✅ (parameter sets checked in module 16.0.26615) | default: keep 10 (D17); the script offers count limits only | cmdlet pages, local `Get-Command` |
| Site and library jobs, each with `-WhatIf`, a progress cmdlet and a stop cmdlet; stopping doesn't bring back deleted versions | ✅ | Preview, Progress and Stop actions | Trim existing versions, cmdlet pages |
| A version storage report job writes a CSV to a URL in the site collection (site and library variants) | ✅ | optional Report action; the scanner never runs it (it writes a file) | [New-SPOSiteFileVersionExpirationReportJob](https://learn.microsoft.com/en-us/powershell/module/sharepoint-online/new-spositefileversionexpirationreportjob) |
| Versions under a retention policy, eDiscovery hold or record label are kept: the job sets an expiry date instead | ✅ | R25 | version history limits |
| Changing a library's limit doesn't trim existing versions by itself | ✅ implied (not stated outright) | the dialog tells the admin to set the library's limit too | Trim existing versions |
| How soon storage drops after a trim | ⚠ not stated | the scanner's daily run shows it | – |

### Archive, costs and version limits (v0.6): checked 2026-10-28

| Claim | Verdict | Design consequence | Source |
|---|---|---|---|
| Archived sites and files leave the SharePoint storage quota. Nobody can open them; search, retention, holds and eDiscovery keep working | ✅ | archive candidates on the Archive page (§16.7) | [Microsoft 365 Archive overview](https://learn.microsoft.com/en-us/microsoft-365/archive/archive-overview), [manage archive](https://learn.microsoft.com/en-us/microsoft-365/archive/archive-manage) |
| Archive storage costs $0.05/GB/month (US list), charged only when archived plus active storage exceed the quota | ✅ | the cost table on the Archive page; R27 | [archive pricing](https://learn.microsoft.com/en-us/microsoft-365/archive/archive-pricing), [pay-as-you-go meters](https://learn.microsoft.com/en-us/microsoft-365/documentprocessing/syntex-pay-as-you-go-services) |
| Storage beyond the quota: $0.20/GB/month on pay-as-you-go (public preview since June 2026), or the Office 365 Extra File Storage add-on in 1 GB steps | ✅ | the cost table | pay-as-you-go meters, [add storage space](https://learn.microsoft.com/en-us/microsoft-365/commerce/add-storage-space) |
| Reactivation: instant and free within 7 days, then up to 24 hours. "No reactivation fee" since 31 March 2025, but the admin center shows "an estimated price for reactivation" | ⚠ the pages disagree | the script and dialog tell the admin to check the price shown | archive pricing, manage archive, [archive states](https://learn.microsoft.com/en-us/microsoft-365/archive/archive-states) |
| A reactivated site or file can't be archived again for 120 days (overview) or four months (pricing) | ⚠ the pages disagree | the dialog says "about four months" | overview, pricing |
| `Set-SPOSiteArchiveState -Identity <site> -ArchiveState Archived\|Active [-NoWait] [-Force] [-WhatIf]`; needs a SharePoint administrator who is also a site collection admin, and Microsoft 365 Archive turned on | ✅ (syntax also checked in module 16.0.26615) | `infra/archive-sites.ps1` (D20) | [Set-SPOSiteArchiveState](https://learn.microsoft.com/en-us/powershell/module/microsoft.online.sharepoint.powershell/set-spositearchivestate) |
| `Get-SPOSite` shows a site's archive state | ⚠ not on the cmdlet pages; the module's `-ArchiveStatus` filter knows NotArchived, RecentlyArchived, FullyArchived, Reactivating, Archived | the script prints `ArchiveStatus` when the module returns it | local `Get-Command` |
| Channel sites, publishing sites and some older templates can't be archived; admins can't archive OneDrive | ✅ | channel sites are left off the candidate list | overview, manage archive |
| Tenant storage = 1 TB + 10 GB per licence; licensed users' OneDrive isn't in it; a tenant that stays above its quota risks being made read-only | ✅ | the quota card | [SharePoint limits](https://learn.microsoft.com/en-us/office365/servicedescriptions/sharepoint-online-service-description/sharepoint-online-limits) |
| Organisation version limit: `Set-SPOTenant -EnableAutoExpirationVersionTrim $false -MajorVersionLimit <n> -ExpireVersionsAfterDays 0`; applies to new libraries only; view with `Get-SPOTenant` | ✅ | D19 | [org version limits](https://learn.microsoft.com/en-us/sharepoint/set-default-org-version-limits) |
| The admin center accepts 100–50,000 major versions at organisation level; the PowerShell range isn't documented (the module has no range check) | ⚠ | D19: if 10 is refused, 100 for the organisation and 10 per site | org version limits, local `Get-Command` |
| `GET /drives/{id}/items/{id}/versions`, least privileged `Files.Read.All` (`Sites.Read.All` also allowed); each version has `size` ("the size of the content stream"), newest first | ✅ | check C2 with the scanner's existing permission | [list versions](https://learn.microsoft.com/en-us/graph/api/driveitem-list-versions?view=graph-rest-1.0), [driveItemVersion](https://learn.microsoft.com/en-us/graph/api/resources/driveitemversion) |
| Whether that list includes the current version, whether it pages, and whether `$select` works on it | ⚠ not stated. `$select` ✅ accepted delegated (local run 2026-10-28, 1,000 files); the rest open | the scanner treats the newest entry as the current file, follows `nextLink`, and always sends `$select` so who made a version never comes back. Pilot 17 | list versions |
| A log search alert queries at most two days, even if the query asks for more; evaluation at most once a day; one alert per dimension value | ✅ (portal how-to; the ARM reference doesn't state the cap) | C7 keeps its own 35-day history in the scanner instead of `series_decompose_anomalies` over weeks of data | [create a log search alert](https://learn.microsoft.com/en-us/azure/azure-monitor/alerts/alerts-create-log-alert-rule) |

## Pilot validation list

Each item is checked on 3–5 pilot sites before the full baseline. The run log records the result.

1. The managed identity gets SharePoint REST data with SharePoint `Sites.Read.All` (first call).
2. Delta page size and latency → recompute the baseline estimate.
3. A saved `nextLink` resumes after ≥ 1 h.
4. Folder delete: are children reported individually?
5. `quota.used` vs `site.Usage.Storage` vs the admin center → confirm the site-storage source, and see how fresh each one is. Since 2026-10-27 `Usage.Storage` is the source hourly and daily, with Graph as the fallback: check that it moves within hours of an upload, not only once a day.
6. REST returns `MajorVersionLimit` / `MajorWithMinorVersionsLimit`. Can automatic/time-based policy be read read-only (D3)?
7. `siteusers?$filter=IsSiteAdmin eq true` works, and system and role-claim principals can be excluded.
8. `SPM_Tenant_CL.UsedBytes` (every site collection, in scope or not) vs SharePoint's own total from `infra/check-tenant-storage.ps1` (Loop / SharePoint Embedded gap, check C8). Also: does getAllSites list subsites? The total counts each site collection once either way.
9. `MicrosoftGraphActivityLogs` contains rows for `id-spm-scanner` (detection rules depend on it).
10. getAllSites personal-site flag is reliable, or URL-based filtering is needed. Personal sites are skipped either way and never stored; the run log counts them (`Probes.stats.personalSitesSkipped`).
11. App-only SharePoint `Sites.Read.All` can call `GetRecycleBinItems` for **second-stage** items. If it can't, show the first stage only (R20).
12. A delegated `DELETE` with `If-Match`: 204 on a match, 412 after an edit. Also check the response for a record-labelled file and for a file under a retention policy.
13. Purview audit shows a delegated Graph delete as FileRecycled under the operator's own account.
14. Folder `StorageMetrics` on each library's root folder, hidden libraries included (probe `p14_storageByLibrary`): what `TotalSize`, `TotalFileStreamSize` and `AdditionalFileStreamSize` include, whether the libraries add up to the site's storage, and whether app-only can read them. This decides checks C1 (Preservation Hold Library size) and C3 (exact version overhead). C3 uses it daily since 2026-10-26.
15. Subsites: on a pilot site with subsites, every subsite's libraries are listed and scanned with the site (`librariesDiscovered`, library rows with `SubsiteUrl`), subsites from getAllSites are counted (`subsitesInSites`), and `/sites/{id}/sites` works app-only.
16. The site's own version limit (`site/VersionPolicyForNewLibrariesTemplate`): readable delegated and app-only, `MajorVersionLimit` is −1 on a site that follows the organisation, and the local-run line `Site limit` matches `Get-SPOSite -Identity <site> | fl MajorVersionLimit, EnableAutoExpirationVersionTrim, ExpireVersionsAfterDays` run by a SharePoint admin on one site with its own limit and one without.
17. Files with many old versions (check C2): on a file known to have many versions, `$select=id,size,lastModifiedDateTime` works on its versions, the newest version listed is the current file (same size), a long list pages or not, and app-only can read it. Compare the local run's figures with the file's version history in SharePoint.
18. Archived sites: on one archived test site, how getAllSites, Graph and `/_api/site/usage` see it, so the tenant total and the site checks can treat it as archived rather than as "not read".

## What the `VersionPolicies` values mean

A library read with `$expand=VersionPolicies` returns, for example, `{"DefaultExpireAfterDays": 0, "DefaultTrimMode": 0}`. Seen in a delegated local test run on 2026-10-26:

| Field | Value | Meaning | Source |
|---|---|---|---|
| `DefaultTrimMode` | 0 / 1 / 2 | count limit / time limit / automatic | PnP CLI `spo site versionpolicy get` ([source](https://github.com/pnp/cli-microsoft365/blob/main/src/m365/spo/commands/site/site-versionpolicy-get.ts)). Community code, ⚠ not Microsoft documentation |
| `DefaultExpireAfterDays` | 0 | versions never expire by age | [Set-SPOListVersionPolicy](https://learn.microsoft.com/en-us/powershell/module/sharepoint-online/set-spolistversionpolicy): 0 = never expire, otherwise ≥ 30 days |
| `MajorVersionLimit` | −1 (site template only) | the site inherits the tenant setting | PnP CLI, same source |

A plain `$select` leaves `VersionPolicies` out: it is a linked object and needs `$expand`. Still open: app-only access, and a library that is really on automatic, to confirm the value 2.

## Your own local runs

Before a pilot, run `python -m spm local-run` on one to three of your own sites (see [scanner/README.md](../scanner/README.md)). It reads delegated, as you, and stores nothing. Record each run with the [local run template](templates/local-run-record.md) in your organisation's own records, not in this repository: the record names your sites and their sizes.
