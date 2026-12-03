# Scanner settings (app settings on the Function App)

This is the contract between `infra/main.bicep`, which sets these values, and `scanner/spm/config.py`, which reads them. Sizes are in bytes and durations in seconds unless the name says otherwise.

| Setting | Required | Default | Meaning |
|---|---|---|---|
| `AZURE_CLIENT_ID` | yes | | client id of the user-assigned managed identity `id-spm-scanner` |
| `SPM_TENANT_HOST` | yes | | e.g. `contoso.sharepoint.com`. SharePoint REST calls go only to this host |
| `SPM_ORGANISATION` | yes | | your organisation's name, sent as `User-Agent: NONISV|name|SharePointManager/version` as Microsoft asks of apps that read SharePoint unattended. Letters, digits, spaces and `. & _ -`, at most 64 |
| `SPM_STATE_TABLE_ENDPOINT` | yes | | e.g. `https://stspmxxxx.table.core.windows.net` |
| `SPM_DCR_ENDPOINT` | yes | | the DCR's logs ingestion endpoint (`properties.endpoints.logsIngestion`) |
| `SPM_DCR_IMMUTABLE_ID` | yes | | the DCR's immutable id (`dcr-…`) |
| `SPM_SITE_ALLOWLIST` | no | (empty: refused unless `SPM_SCAN_ALL_SITES=true`) | comma-separated links. A link to anything in a site (library, page, file, sharing link) means the whole site collection, subsites included; a link that names no site stops the scanner. **Pilot:** 3–5 sites. The daily tenant total still reads one storage figure from every site, so the quota percentage is right during the pilot too |
| `SPM_SCAN_ALL_SITES` | no | `false` | must be `true` for an empty `SPM_SITE_ALLOWLIST` to mean every site; otherwise the scanner refuses to start (fail closed) |
| `SPM_SITE_EXCLUDE` | no | | comma-separated links to sites never scanned or contacted, not even for the tenant total (`SPM_Tenant_CL.SitesExcluded` counts them); each covers the whole site collection, subsites included |
| `SPM_SITE_ARCHIVED` | no | | comma-separated site links for archives confirmed by a SharePoint admin when Graph does not report archive state; remove a site after reactivation so the scanner can verify it is readable and resume |
| `SPM_ARCHIVE_INVENTORY` | no | `false` | read a SharePoint admin inventory from the `spmarchiveinventory` table before each run; enable after the publisher has written its first verified snapshot |
| `SPM_ARCHIVE_INVENTORY_SCHEDULED` | no | `false` | alert when the archive snapshot is over two hours old; enable for scheduled publishers |
| `SPM_ARCHIVE_INVENTORY_MAX_AGE_DAYS` | no | `0` (off) | with manual sync: alert when the archive snapshot is older than this many days, so a site reactivated without a sync doesn't stay skipped unnoticed. `7` suits a weekly habit. Ignored when `SPM_ARCHIVE_INVENTORY_SCHEDULED` is true |
| `SPM_ARCHIVED_FINDINGS_DAYS` | no | `90` | delete the findings (file names and URLs) of a site that has been archived for longer than this. Its libraries get a full resync if the site comes back |
| `SPM_RUN_BUDGET_SECONDS` | no | `600` | stop fetching new pages after this, save cursors, continue next run |
| `SPM_WORKERS` | no | `4` | libraries scanned in parallel |
| `SPM_RU_PER_MINUTE` | no | `500` | own rate limit (lowest tenant tier is 1 250 RU/min per app) |
| `SPM_LARGE_FILE_BYTES` | no | `2147483648` | very large file (2 GiB) |
| `SPM_DUPLICATE_MIN_BYTES` | no | `52428800` | duplicates are compared from 50 MiB |
| `SPM_COLD_MIN_BYTES` | no | `104857600` | old large file: at least 100 MiB … |
| `SPM_COLD_DAYS` | no | `730` | … and untouched for this many days |
| `SPM_CATEGORY_MIN_BYTES` | no | `0` | media, archive and program files are flagged ("Category") only from this size; `0` flags every one. Raising it also removes the finding, and the stored name, of smaller files flagged before, at the next daily run |
| `SPM_STALE_DAYS` | no | `183` | site without content changes for this many days is stale |
| `SPM_VERSION_STANDARD` | no | `10` | expected major version limit |
| `SPM_VERSION_HEAVY_PERCENT` | no | `50` | a library is flagged when old versions take more than this share of its storage (check C3) |
| `SPM_VERSION_HEAVY_MIN_BYTES` | no | `10737418240` | … and at least this much (10 GiB), so small libraries aren't flagged |
| `SPM_VERSION_HEAVY_FILE_BYTES` | no | `2147483648` | a file is flagged `VersionHeavy` when its old versions take at least this much (2 GiB, check C2) |
| `SPM_VERSION_FILE_CHECKS` | no | `1000` | at most this many large files have their versions read per daily run (check C2) |
| `SPM_LARGE_LIBRARY_ITEMS` | no | `100000` | very large library |
| `SPM_GROWTH_ANOMALY_MIN_BYTES` | no | `5368709120` | growth since yesterday counts as unusual only from this much (5 GiB, check C7) |
| `SPM_TENANT_QUOTA_BYTES` | no | `0` | from `infra/check-tenant-storage.ps1`, run by a SharePoint admin, or SharePoint admin center → Storage (decision D7). `0` = unknown |
| `SPM_TENANT_QUOTA_CONFIRMED` | no | | ISO date the quota value was copied |
| `SPM_RECONCILE_DAYS` | no | `30` | every library gets a full resync once per this many days |
| `SPM_PILOT_PROBES` | no | `false` | run the pilot validation probes in the daily run and log them in `SPM_RunLog_CL.Probes` |
| `SPM_FILE_NAMES_IN_LOGS` | no | `true` | `false` = ids only in Log Analytics: `FileName` and `WebUrl` are left out of `SPM_Findings_CL` and `SPM_FileEvents_CL` (DPO decision G6). The state store's `findings` table keeps the name and link to act on |
| `SPM_EXCEPTIONS_FILE` | no | empty | the approved-exceptions file (check C4), relative to the function app root. Empty = no exceptions; a missing file stops the daily run. See below |
| `SPM_HOURLY_SCHEDULE` | no | `0 5 * * * *` | NCRONTAB, UTC |
| `SPM_DAILY_SCHEDULE` | no | `0 30 2 * * *` | NCRONTAB, UTC |
| `AzureWebJobsStorage__accountName` | yes | | Functions host storage, identity-based |
| `AzureWebJobsStorage__credential` | yes | `managedidentity` | |
| `AzureWebJobsStorage__clientId` | yes | | same as `AZURE_CLIENT_ID` |
| `APPLICATIONINSIGHTS_CONNECTION_STRING` | yes | | workspace-based Application Insights |
| `APPLICATIONINSIGHTS_AUTHENTICATION_STRING` | yes | `Authorization=AAD;ClientId=<uami client id>` | Entra auth for telemetry |

## State tables (Azure Table Storage, created by the scanner on first run)

| Table | PartitionKey | RowKey |
|---|---|---|
| `spmsites` | `site` | site id (key-safe) |
| `spmdrives` | `drive` | drive id (key-safe) |
| `spmitems` | drive id | item id |
| `spmfindings` | drive id | item id |
| `spmhashes` | hex(quickXorHash) + `_` + size | drive id + `_` + item id |
| `spmversions` | `version` | drive id + `_` + item id (the last version check of a large file, check C2) |
| `spmlease` | `lease` | `scanner` |

## Approved exceptions (`SPM_EXCEPTIONS_FILE`, check C4)

Each organisation keeps its own list in its private deployment repository, changes it only by a reviewed pull request (decision D21), and has its build copy it into the scanner package. The product ships no list. The daily run stops if an entry is invalid.

```json
{
  "exceptions": [
    {
      "site": "https://contoso.sharepoint.com/sites/media",
      "library": "Raw footage",
      "findings": ["Category"],
      "categories": ["video"],
      "reason": "Camera masters, kept until the season is edited",
      "change": "CHG0012345",
      "expires": "2027-06-30"
    }
  ]
}
```

| Key | Required | Meaning |
|---|---|---|
| `site` | yes | a link to anything in the site; it means the site collection |
| `library` | no | the library's name; left out, the whole site |
| `findings` | yes | one or more of `Category`, `LargeFile`, `ColdLarge`, `Duplicate`, `VersionHeavy` |
| `categories` | no | with `Category` only: `video`, `audio`, `diskimage`, `archive`, `mailbox`, `executable`; left out, every category |
| `reason` | yes | why the files may stay |
| `change` | yes | the approved change record's id. No names: the change record says who approved |
| `expires` | yes | `YYYY-MM-DD`, at most two years ahead. After it, the findings count again and the run log says so |
