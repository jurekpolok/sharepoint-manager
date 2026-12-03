# Dashboard design pass: prototype against real pilot data (2026-11-06)

The prototype in `dashboard/prototype` was built on sample data. This pass compares each view with what the scanner actually writes in a pilot (a handful of sites and a few daily snapshots) and decides what the first real build keeps, changes or leaves out.

**Scope of the first build: read-only.** Every view below, with no actions. The actions (move to the recycle bin, merge, trim and archive plans) wait for the v0.3 conditions in [architecture section 16.4](architecture.md#16-dashboard-actions-v03), because they need a delegated write permission (review finding H2). The reader role in the prototype is what the first build ships.

## 1. What the real data changed

| # | Finding | Effect on the dashboard |
|---|---|---|
| D1 | **File names and links are empty in Log Analytics** when `SPM_FILE_NAMES_IN_LOGS=false`. Every `SPM_Findings_CL` row has ids only | Names and links come from the state store's `spmfindings` table, as decided in [ADR-003](adr/ADR-003-dashboard-and-alerting.md#file-names-when-log-analytics-holds-ids-only). The backend joins by drive id and item id. A finding with no row shows its id and "no longer flagged". Build this from the start, not as an option |
| D2 | **Recycle-bin stages are often unknown.** With read-only permissions the bin itself is denied, and the scanner sizes it from the site quota (`Status = quota`): one number per site, stages empty. The tenant's stage totals are then empty too | The Recycle bins view leads with one figure per site, labelled as the site quota. Stage columns appear only for sites with `Status = ok`. The tenant layer shows "recycle bin (site quotas)" and never adds stages it doesn't have |
| D3 | **The tenant quota is unknown** until `SPM_TENANT_QUOTA_BYTES` is set (`QuotaBytes`, `PercentUsed` empty, `QuotaSource = unknown`) | Overview shows used storage without the 80 % and 90 % lines and says how to set the quota. Days-to-full is hidden without a quota |
| D4 | **The tenant total can be incomplete** (`IsComplete = false`: some sites couldn't be read) | Show the total with "at least" and the number of sites not read, from `SitesNotRead`. Don't hide it |
| D5 | **Growth checks need history.** `GrowthUsualBytes` and `IsGrowthAnomaly` stay empty for the first 14 daily runs; the trend charts have only a few points | Charts start at the first snapshot and say so ("history since …"). The unusual-growth flag shows "not enough history yet" instead of "no". 7- and 30-day growth only when that many days exist |
| D6 | **System libraries** (Site Assets, Style Library, Form Templates and their localised names) come with `VersionPolicyMode = system` and no compliance value | Leave them out of the governance counts and the library lists by default, with a "show system libraries" switch |
| D7 | **Many files fall into "other"**: in one media site, about a quarter of the files by count | The type breakdown keeps "other" visible and shows its top extensions, so the category map can be extended. Scanner follow-up: review the unmapped extensions |
| D8 | **Recent-file events can be empty for days** (`SPM_FileEvents_CL`: no large uploads or mass deletes in the pilot) | Changes shows an explicit empty state ("no large uploads or mass deletes since …"), not a blank panel |
| D9 | **The action log is empty** until actions exist | Scanner view hides the action log in the read-only build |
| D10 | **Owners are gone** (scanner change of 2026-11-05) | Already removed from the prototype's views; the README row for Sites still says "owners" and is corrected with this pass |

## 2. View by view

| View | Decision | Data | Notes for the build |
|---|---|---|---|
| **Overview** | keep, change | `SPM_Tenant_CL`, `SPM_Sites_CL`, `SPM_Findings_CL`, `SPM_SiteStorage_CL` | D3, D4, D5. Layers: files, version history, recycle bin (site quotas), the rest. Needs-attention list from findings and checks, with "not enough history" items left out |
| **Sites** | keep | `SPM_Sites_CL`, growth from `SPM_SiteStorage_CL` | Columns: title, used, files, versions share, recycle bin, growth (when history allows), last activity, flags from `ChecksFailed`. Hide the `recycle:denied` flag: it's expected with read-only permissions and is shown on the Recycle bins view instead |
| **Site page** | keep, change | all per-site tables | Libraries without system libraries (D6); file types from `FilesByType`, `TopExtensions` (D7); recycle bin per D2; flagged files with names per D1 |
| **Flagged files** | keep | `SPM_Findings_CL` + `spmfindings` | D1. Types: LargeFile, Category, Duplicate, ColdLarge, VersionHeavy; Approved under its own filter. Paging in the backend: a pilot of a few sites already has thousands of findings a day |
| **Duplicates** | keep | `SPM_Findings_CL` (`DuplicateGroup`) + `spmfindings` | Extra space = (copies − 1) × size per group |
| **Changes** | keep, change | `SPM_Changes_CL`, `SPM_FileEvents_CL` | D8. Counts and bytes per site and category; the events list only when there are events |
| **Governance** | keep, change | `SPM_Sites_CL`, `SPM_Libraries_CL` | D6. Stale sites, libraries off the version standard, empty sites, very large libraries |
| **Recycle bins** | change | `SPM_Sites_CL.RecycleBinBytes`, `SPM_RecycleBins_CL` | D2. One figure per site, link to the site's own recycle bin page. The text "emptying the first stage frees storage" stays, since that's true whatever the scanner can read |
| **Archive** | leave out | | Proposed v0.6, not built in the scanner. Back with that version |
| **Scanner** | keep, change | `SPM_RunLog_CL` | Run health, durations, throttling, freshness, items per run. Alert rules as a static list from config, not read from Azure (that would need another role). Action log hidden (D9) |
| **Privacy** | keep | static + config | Purpose, what is kept and for how long, the controller from config |

## 3. Backend queries

Fixed, parameterised KQL only; the browser never sends a query. One endpoint per view, each with a time window and a site filter at most. The first build needs these:

1. latest tenant row; tenant history (daily)
2. latest site rows; one site's rows; site storage history (hourly, binned to days)
3. libraries for one site
4. findings, by type and site, paged; duplicate groups
5. changes and file events, by window (24 h, 7 d, 30 d)
6. run log, last 7 days
7. names and links from `spmfindings` for a page of findings (Table storage, point reads by partition and row key)

## 4. Next steps

1. ~~Correct the prototype for D2–D10 on real-shaped sample data.~~ **Done 2026-11-06:** read-only by default (`actions` in `config.json`), Archive left out, recycle bins by site quota, optional quota, "at least" totals, short history with sample switches (`?history=`, `?quota=unknown`, `?bins=readable`), system libraries behind a switch, explicit empty states. See the prototype README.
2. ~~Backend with the queries above.~~ **Built 2026-11-06** in [`dashboard/backend`](../dashboard/backend/README.md): Flask, the ten routes above, sign-in and role check on every request, 27 tests, and every route run against a real pilot workspace. **Connected 2026-11-06:** with `"dataSource": "api"` the frontend loads the latest snapshot from the backend (`src/data/live.js`) into the same shape as the sample data, so the views are unchanged. Checked against a real pilot workspace in a browser. **Deployable 2026-11-06:** `infra/modules/dashboard.bicep` (web app, Easy Auth, the identity's two read roles) and `dashboard/package.sh`; steps in [deployment.md, step 8](deployment.md#8-the-dashboard-optional).
3. Sign-in: Easy Auth single tenant, assignment required, `SPM.Reader` checked in code.
4. Bicep and the deployment guide; the organisation's own change record for the new resources.
