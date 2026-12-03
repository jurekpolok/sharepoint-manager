# Deploy checklist: scanner pilot

**Release:** product version or commit `________` | **Date:** ________ | **Change record:** ________

A blank checklist: copy it into your change record for each deployment, and keep the filled-in copy in your own records. Use it for the pilot deployment: 3–5 sites, scanner only, no dashboard. The steps are in [deployment.md](deployment.md); this list is the gate around them. Tick each box in the change record, with initials and time.

There is no staging environment. The pilot is the canary: the site allow-list limits what the scanner reads, and the rollback triggers below stop it.

People, by role (fill in names in the change record):

| Role | Does |
|---|---|
| **Deployer** | Bicep deployment, lock, code publish (Owner or Contributor + User Access Administrator on `rg-spm`, through PIM) |
| **Admin A** | grants the Graph and SharePoint permissions (Privileged Role Administrator, through PIM) |
| **Admin B** | reviews the grant script and its output (four-eyes), any read role |
| **Security** | Entra diagnostic settings and the Sentinel detection rules (Security Administrator) |
| **DPO** | GDPR data inventory |
| **Pilot site owners** | the folder-delete test and the recycle-bin comparison on their site |

## 1. Before deploying

### Code

- [ ] The product is at the version or commit recorded above, and the working tree is clean (`git status`).
- [ ] Tests pass on that commit: `cd scanner && ../.venv/bin/python -m pytest` (expected: every test passes; one may be skipped).
- [ ] The infrastructure builds and lints clean: `az bicep build --file infra/main.bicep --stdout > /dev/null` and `az bicep lint --file infra/main.bicep`.
- [ ] The pre-pilot code review is done, and every critical or high finding is fixed or accepted in the change record. See [section 6](#6-code-review-before-the-pilot).
- [ ] The local test run has been done **on this commit** on at least one pilot site with no `ReadOnlyViolation`, and its "Incremental" line shows every library done (`python -m spm local-run`, see `scanner/README.md`). This proves the guard accepts SharePoint's real paging and delta links. Record it with the [local run template](templates/local-run-record.md). Later commits that only change docs keep this valid. **Run it again if the scanner code changes before the deploy.**

### Approvals

- [ ] The change request (from the [template](templates/change-request.md): P1 and P3 plus the optional features you turn on) is approved.
- [ ] The pre-consent conditions in [deployment.md](deployment.md#pre-consent-conditions) are met and recorded, especially:
  - [ ] Graph activity logs and managed-identity sign-in logs go to Sentinel, and the four detection rules are on (any non-GET, any `/content`, any `/personal/`, volume above 3 × baseline).
  - [ ] Standing access to `rg-spm` is Reader only; write roles are PIM-eligible.
  - [ ] Nobody can take over the identity (condition 7): no standing Contributor, Owner or Managed Identity role at any scope covering `id-spm-scanner`, and no federated credentials on it. Security has a subscription-scope rule for role assignments and federated credentials.
  - [ ] Before step 2, the subscription check in condition 7 (`infra/check-takeover-paths.ps1`) lists only your named admins: no other person, pipeline or app that can assign roles (User Access Administrator, Role Based Access Control Administrator, or a custom role with `roleAssignments/write`), add federated credentials or change the code (Website Contributor, Storage Blob Data Owner or Contributor). Any assignment it marks "review" is checked and recorded.
  - [ ] The holders of read roles on `law-spm`, inherited ones included, are listed for the DPO (condition 8).
  - [ ] Activating Privileged Role Administrator needs admin B's approval in PIM (condition 9).
- [ ] The DPO has reviewed the data inventory (architecture section 6), including:
  - [ ] the columns added since the first review: the storage and old-version sizes per library (C3) are numbers only, no names;
  - [ ] **decision G6:** flagged files' names and URLs (with their folder path) in Log Analytics for 90 days, re-sent daily, or ids only (`SPM_FILE_NAMES_IN_LOGS=false`, through `extraAppSettings`). Record the decision.
- [ ] Admin B has read `infra/grant-permissions.ps1` and noted its SHA-256.

### Pilot sites

Choose sites that cover the kinds below. Your local test runs show which kinds you have already seen; delegated access may not read recycle bins or site collection admins.

- [ ] 3–5 site URLs chosen, covering:
  - [ ] a large media site (for example your largest site by storage)
  - [ ] a site with several libraries and versioning settings that differ
  - [ ] a **Teams (group-connected) site**, ideally with a private channel site
  - [ ] a **communication site** with no group (tests the site-collection-admin count; personal access saw none)
  - [ ] a site whose **recycle bin has items in both stages** (check in SharePoint first)
- [ ] The DPO agrees to any site with sensitive content in the pilot (for example finance). Flagged files' names and links land in `SPM_Findings_CL` and `SPM_FileEvents_CL`.
- [ ] Each pilot site owner knows about the pilot and the day-2 tests ([pilot.md](pilot.md) section 3).

## 2. Deploy

Follow [deployment.md](deployment.md) steps 1–5. Gate on each result:

- [ ] **Step 1:** `organisation` is set, `siteAllowlist` holds exactly the pilot URLs, `scanAllSites` is `false`, `pilotProbes` is `true`, `alertEmail` is empty, and the parameter file is committed in your deployment repository. If `exceptionsFile` is set, the file is copied into `scanner/` before step 5.
- [ ] **Step 2:** the `what-if` output only creates resources in `rg-spm`. Outputs saved (`functionAppName`, `uamiPrincipalId`, `workspaceCustomerId`). Then the identity checks (condition 7) are run and recorded.
- [ ] **Step 3:** the `CanNotDelete` lock exists; SCM and FTP basic auth both show `false`.
- [ ] **Step 4:** the grant transcript shows the reviewed SHA-256 and **exactly two** application permissions (Graph `Sites.Read.All`, SharePoint `Sites.Read.All`), with exit code 0. Admin B confirms the two grants in the Entra audit log, checks the identity's Azure role assignments (only the four from Bicep) and signs. Admin A removes their Graph Command Line Tools consent.
- [ ] **Step 5:** before publishing, the app settings show `SPM_SITE_ALLOWLIST` with the pilot URLs and `SPM_SCAN_ALL_SITES=false`. After publishing, both timers (`scan_hourly`, `scan_daily`) are listed.

## 3. Right after the first run

Within about an hour (the hourly run starts at :05):

- [ ] Run log (query A in [pilot.md](pilot.md#4-queries)): `Status` is `Succeeded` or `Partial`, `Throttled` is 0 or close to it, `DurationSec` is under the 600-second budget.
- [ ] Application Insights has no `ReadOnlyViolation`.
- [ ] Graph activity logs (query D): only `GET` and `POST …/$batch` for the scanner's identity.
- [ ] Only the pilot sites appear in `SPM_SiteStorage_CL` and `SPM_Changes_CL`.
- [ ] The timers fire with inbound access denied (the app refuses all inbound traffic since the review).
- [ ] Then turn on the alerts ([deployment.md](deployment.md) step 7): "Scanner unhealthy", "identity change", "code change" and "Unusual site growth".

## 4. During the pilot

Follow [pilot.md](pilot.md) section 3 day by day, and its exit criteria (section 5) before the full baseline. The pilot answers these questions that a delegated local test can't:

- [ ] Can the scanner's own permissions see site collection admins? Delegated access may see none (pilot 7).
- [ ] Can it read both recycle-bin stages? Delegated access may be denied (pilot 11).
- [ ] Can it read the version policy (`$expand=VersionPolicies`) and the library storage figures (pilot 6 and 14)?
- [ ] Do the storage figures match the scan (pilot 14)?

## 5. Rollback triggers

Stop the scanner at once ([deployment.md](deployment.md#stop-the-scanner-now-incident): stop the app, then revoke the permissions) if any of these happen:

- any non-GET call by the scanner in the Graph activity logs, other than `POST …/$batch`
- any file content download (`/content`) or OneDrive (`/personal/`) request
- a `ReadOnlyViolation` in Application Insights
- data from a site outside the allow-list in Log Analytics
- the grant script reports an unapproved permission (exit code 1)
- the "identity change" alert fires for a federated credential or role assignment that isn't in the change record
- the "code change" alert fires outside a deployment in the change record

Pause and investigate (no revoke needed) if:

- `Throttled` is above 1 % of `Requests` for more than two runs, or anyone reports SharePoint slowness that lines up with the runs
- a run exceeds its budget, or the run lock leaves runs `Skipped` for more than three hours
- Log Analytics ingestion nears the 2 GB daily cap

## 6. Code review before the pilot

Independent review of the read-only guard and of the permissions and Azure setup, 2026-10-26. Findings and what was done about each are recorded below.

### Read-only guard and request paths

Every finding below was reproduced against a fake server before it was fixed. The fix is covered by regression tests in `scanner/tests/test_http_guard.py`.

| # | Severity | Finding | Status |
|---|---|---|---|
| G1 | high | Every OneDrive site's URL and owner's name was stored in the `sites` table at discovery | **fixed**: personal sites are skipped before anything is stored, and only counted (`personalSitesSkipped`) |
| G2 | medium | The guard allowed Graph calls for OneDrive site ids (`contoso-my.sharepoint.com,…/drives`) | **fixed**: a Graph site id must be on the tenant's SharePoint host; site, drive, item and group id shapes tightened |
| G3 | medium | Query strings weren't checked: `$select=@microsoft.graph.downloadUrl`, `$expand=permissions`, users' emails or recycle-bin names could be requested | **fixed**: allow-list of query parameters, `$select` fields and `$expand` values; `$select` required on item metadata and site users |
| G4 | medium | `$batch` was checked on a normalised copy but sent as raw JSON (dot segments, `#`, lower-case `get`, extra keys, duplicate ids) | **fixed**: strict raw-structure check |
| G5 | medium | Encoded paths (`%2e%2e`, `%252F`) were checked decoded but sent encoded | **fixed**: encoded `.`, `/`, `\`, `%` and dot segments refused |
| G6 | medium | Flagged files' names and URLs, which include the folder path, go to Log Analytics daily; the GDPR inventory said paths are "never" stored | **open: DPO decision.** Inventory corrected. Options: keep, with DPO sign-off on 90 days; or ids only in Log Analytics, now the setting `SPM_FILE_NAMES_IN_LOGS=false` |
| G7 | low | Non-standard ports and user info in URLs were accepted | **fixed** |
| G8 | low | The HTTP client read proxy and CA settings from the environment | **fixed** (`trust_env=False`) |
| G9 | low | httpx logged every request URL at INFO into Application Insights | **fixed** (httpx logging at WARNING) |
| G10 | low | `SPM_TENANT_HOST` was barely validated (a `-my` host would open OneDrive REST) | **fixed**: must be `<name>.sharepoint.com`, never `-my` |
| G11 | low | Time budget: a throttling wait near the end failed the whole daily run; inner `$batch` 429s didn't slow the limiter; an unreadable `Retry-After` raised; local runs had no budget for site checks | **fixed** |
| G12 | low | Owner checks read `LoginName` in memory to tell people from system accounts | **closed**: owners are no longer read |
| — | note | A OneDrive library can't be recognised by its drive id alone | **accepted**: drive ids are only learned by listing an in-scope site's libraries, which the guard refuses for OneDrive |

### Permissions and Azure setup

The reviewer confirmed that nothing grants write access to Graph or SharePoint, and that the four Azure role assignments match Microsoft's documented minimums. App-role ids checked: Graph `Sites.Read.All` `332a536c-c7ef-4017-ab91-336970924f0d` and `GroupMember.Read.All` `98830695-27a2-44f7-8c18-0c3ebc9698f6` against Microsoft's permissions reference; SharePoint `Sites.Read.All` `d13f72ca-a275-4b96-b789-48ebcc4da984` against two community dumps only, because Microsoft doesn't publish it. The grant script's runtime check against the tenant's own service principal stays the authoritative control. Bicep builds and lints clean; `pip-audit` found no known vulnerabilities; no secrets in the tree or git history.

| # | Severity | Finding | Status |
|---|---|---|---|
| P1 (H1) | high | Contributor, Owner or a Managed Identity role at any inherited scope could add a federated credential to the identity, or attach it elsewhere, and read every site | **mitigated by process**: pre-consent condition 7 (checks recorded), an activity-log alert in Bicep for federated-credential and role-assignment writes in `rg-spm`, a subscription-scope rule by Security, incident steps for takeover |
| P2 (H2) | high | The v0.3 dashboard design gives every signed-in user a `Files.ReadWrite.All` token plus a refresh token | **fixed by the v0.3 design**: readers never hold a write token. An operator signs in to a separate app registration at each action, and the backend uses the delegated token without a refresh token and drops it (architecture section 16) |
| P3 (M1) | medium | Excluded or removed sites' file names were still refreshed and re-sent to Log Analytics daily | **fixed**: findings and duplicate entries of libraries that are gone or out of scope are deleted before the daily snapshot |
| P4 (M2) | medium | URLs and titles of every site (OneDrive included) were stored | **fixed**: OneDrive never stored (G1); other out-of-scope sites keep no URL or title |
| P5 (M3) | medium | Anyone with a standing read role on the workspace can query the tables with file names and operator UPNs | **mitigated by process**: condition 8 lists the holders for the DPO. Table-level protection (preview) is an option for later |
| P6 (M4) | medium | An empty allow-list meant the whole tenant; a deployment from git without the edited parameter file would widen the pilot | **fixed**: new `scanAllSites` / `SPM_SCAN_ALL_SITES`; an empty allow-list without it stops the scanner |
| P7 (M5) | medium | Four-eyes was procedural; nothing tied the executed script to the reviewed one; the doc's exit-code text was wrong | **fixed**: the scripts print their SHA-256; admin B checks it, the Entra audit log and the Azure role assignments; PIM approval by admin B; exit-code text corrected |
| P8 (M6) | medium | No log of writes to the storage account, including the code package the app runs | **fixed**: blob write and delete logs go to `law-spm`. Table writes aren't logged (baseline volume would hit the daily cap) |
| P9 (L1) | low | OneDrive not blocked by the guard on Graph | **fixed** (G2) |
| P10 (L2) | low | Managed-identity tokens can stay valid for up to ~24 hours after revoking | **documented** in the incident steps |
| P11 (L3) | low | The Function App accepted inbound traffic (host admin API) | **fixed**: inbound denied on the app; the SCM site keeps its own rules. ⚠ Check in the pilot that the timers fire (section 3) |
| P12 (L4) | low | Library request URLs could reach Application Insights via INFO logging | **fixed**: httpx and azure-core logging at WARNING |
| P13 (L5) | low | Only top-level packages are pinned; the remote build resolves the rest fresh | **fixed 2026-10-27**: `requirements.txt` pins all 27 runtime packages with hashes for Python 3.12, generated from `requirements.in` (`uv pip compile --universal --generate-hashes`). Locking found that `azure-functions` 2.x needs Python 3.13, so the remote build on 3.12 would have failed: pinned to 1.25.0. Linux 3.12 wheels checked against the hashes |
| P14 (L6) | low | `extraAppSettings` accepted any key | **fixed**: only `SPM_*` keys are applied |
| P15 (L7) | low | `tenantHost` not validated | **fixed** in the scanner (G10): it refuses to start on a bad host |
| P16 (L8) | low | The admin's Graph Command Line Tools consent for `AppRoleAssignment.ReadWrite.All` lingers after the grant | **documented**: admin A removes it after step 4 |
| P17 (L9) | low | Doc and packaging drift (run-log columns, `drives` partition key, lease table, zip route, `.funcignore`) | **fixed** |

Not verified by the reviewer, so checked in the pilot: whether overwriting the package blob alone runs new code (P8), and whether `host.json` log filters reach Python worker logs (P12; look at `AppTraces` on day 1).

## 7. Sign-off

| Who | Signs that | Name and date |
|---|---|---|
| Deployer | sections 2–3 done | |
| Admin A | permissions granted as listed | |
| Admin B | grant reviewed; exactly three permissions | |
| Security | detection rules on; logs show only reads | |
| DPO | data inventory reviewed; pilot sites approved | |
