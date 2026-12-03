# Deploying the SharePoint Manager scanner

This guide takes an admin from an empty Azure subscription to the first pilot results: the scanner first (steps 1 to 7), then the optional dashboard, with its operator actions and archive sync (step 8).

Run the commands from the root of your copy of this repository unless a step says otherwise. They use the default names: resource group `rg-spm` and, with `namePrefix = 'spm'`, `law-spm`, `id-spm-scanner` and so on. The resource group's name is your choice; if you pick another one, or another `namePrefix`, change the names in the commands to match.

References such as "review H1" or "M3" point to the pre-pilot review's findings, recorded in the [deploy checklist](deploy-checklist.md#permissions-and-azure-setup).

What gets deployed (`infra/main.bicep`, resource group `rg-spm`, in the resource group's region):

- user-assigned managed identity `id-spm-scanner`
- storage account `stspm…` (shared-key access off) with the `deployments` container
- Log Analytics workspace `law-spm` with the ten `SPM_*_CL` tables from `schemas/tables.json`
- Application Insights `appi-spm` (Entra-only ingestion)
- data collection rule `dcr-spm` (kind Direct, one stream per table)
- Flex Consumption plan and Function App `func-spm-scanner-…` (Python 3.12, no HTTP triggers)
- Azure RBAC for the identity, and optionally the "Scanner unhealthy" alert

Microsoft Graph and SharePoint permissions are not granted by Bicep. A Privileged Role Administrator grants them in step 4, with a second admin reviewing.

## Before you start

### Roles

Activate every write role through PIM, for the shortest time you need.

| Step | Role | Scope |
|---|---|---|
| Deploy Bicep (it creates role assignments) | Owner, or Contributor plus User Access Administrator | `rg-spm` |
| Add and remove the delete lock | Owner, or User Access Administrator | `rg-spm` |
| Grant or revoke Graph and SharePoint permissions | Privileged Role Administrator (Global Administrator may be needed in practice) | tenant |
| Entra diagnostic settings (Graph activity logs, managed identity sign-in logs) | Security Administrator | tenant |
| Publish scanner code | Website Contributor or Contributor | the Function App |
| Review the grant (four-eyes) | a second admin, any read role | tenant |

### Tools

- Azure CLI 2.60 or later with Bicep (`az bicep version`)
- PowerShell 7.2 or later, with `Microsoft.Graph.Authentication` and `Microsoft.Graph.Applications` 2.x
- Azure Functions Core Tools 4.x (for `func azure functionapp publish`)
- a bash shell with `python3`, `zip`, `shasum` and `uuidgen` (for `tools/new-deployment.sh` and `dashboard/package.sh`). On Windows, use WSL (Git Bash has no `uuidgen`)
- for the dashboard: Node.js 22 with npm (`package.sh` builds the frontend)
- for the dashboard's archive sync only: the .NET 10 SDK (`package.sh` builds the archive reader)
- for `infra/check-tenant-storage.ps1` only: the `PnP.PowerShell` 2.x module and your own Entra app registration for its interactive sign-in (`-ClientId`)

### Pre-consent conditions

They come from the [risk register template](templates/risk-register.md#pre-consent-conditions-must-be-true-before-the-graphsharepoint-grant). All of them must be true before step 4 (the grant). Record each one in the change.

1. `rg-spm` exists. Standing access is Reader only; write roles are PIM-eligible with approval and a 4-hour maximum. Nobody holds Managed Identity Operator on `id-spm-scanner` (R1).
2. The resource group has a `CanNotDelete` lock (step 3). Bicep doesn't create it, because it would block teardown (R1).
3. Basic-auth publishing (SCM and FTP) is off on the Function App. Bicep sets this; you check it in step 3 (R1).
4. A Security Administrator has enabled Entra diagnostic settings that send `MicrosoftGraphActivityLogs` and `ManagedIdentitySignInLogs` (table `AADManagedIdentitySignInLogs`) to the Sentinel workspace. The four R2 detection rules are on: any non-GET call by the identity, any `/content` download, any `/personal/` (OneDrive) URL, and request volume above 3 times the baseline. Graph activity logs need Entra ID P1 or P2. The queries, and a fifth and sixth rule for SharePoint REST and for takeover, are in [sentinel-rules.md](sentinel-rules.md).
5. The DPO has reviewed the GDPR data inventory (architecture section 6, R4).
6. A second admin has reviewed `infra/grant-permissions.ps1` (R8), and noted its SHA-256 (`shasum -a 256 infra/grant-permissions.ps1`).
7. **Nobody but the deployment can take over the identity** (pre-pilot review H1). Contributor, Owner, Managed Identity Contributor or Managed Identity Operator, held at any scope that covers `id-spm-scanner`, lets someone add a federated credential or attach the identity elsewhere and read every site. So do two less obvious kinds of role: one that can **assign roles** (User Access Administrator, Role Based Access Control Administrator), because its holder can give itself any of the others; and one that can **change the code** the identity runs (Website Contributor, or Storage Blob Data Owner or Contributor on the storage account, which holds the code package).

   **Before step 2**, check the subscription you will deploy to, inherited roles included. Pipelines and automation show up here as service principals, and they count as much as people. Custom roles count too: one with a harmless-sounding name can hold `roleAssignments/*`, so the check reads what each role allows, not its name:

   ```bash
   pwsh infra/check-takeover-paths.ps1 -Scope "/subscriptions/<subscription-id>"
   ```

   It lists every holder whose role can assign or define roles, add a federated credential to a managed identity or attach one, change the Function App, get storage keys, or write the code package. Anyone listed beyond your named admins could take over the scanner's read access. Remove them, narrow their role, or deploy `rg-spm` in a subscription of its own. A role assignment with a condition is marked for review: a condition that only rules out Owner, User Access Administrator and Role Based Access Control Administrator still lets its holder assign Contributor or create a custom role. A `User Access Administrator` at scope `/` means a Global Admin turned on "Access management for Azure resources" and left it on; turn it off when not in use.

   **After step 2**, check the identity itself, and record the output:

   ```bash
   UAMI_ID=$(az identity show -g rg-spm -n id-spm-scanner --query id -o tsv)
   pwsh infra/check-takeover-paths.ps1 -Scope "$UAMI_ID"                            # only your named admins
   az role assignment list --scope "$UAMI_ID" --include-inherited -o table          # only PIM-eligible admins, no standing write roles
   az identity federated-credential list -g rg-spm --identity-name id-spm-scanner -o table   # must be empty
   ```

   Security adds a subscription-scope rule for role assignments and federated credentials (the Bicep alert only sees `rg-spm`). Ideally an Azure Policy denies federated credentials on this identity.
8. **Nobody with a standing read role can query the file names** (review M3). Reader, Monitoring Reader or Log Analytics Reader on a scope that covers `law-spm` can read `SPM_Findings_CL`, `SPM_FileEvents_CL` and `SPM_Actions_CL`. List who holds them (including inherited) for the DPO: `az role assignment list --scope "$(az monitor log-analytics workspace show -g rg-spm -n law-spm --query id -o tsv)" --include-inherited -o table`.
9. Activating Privileged Role Administrator in PIM needs approval by admin B (the technical four-eyes control, review M5).

## 1. Fill in the parameter file

The quickest way is `tools/new-deployment.sh <new-directory> <tenant>`, run from this product: it creates your private deployment repository with `infra/main.bicepparam` already pointing at `infra/main.bicep`, and the other files a deployment needs ([README](../README.md#run-it-for-your-organisation)). By hand: copy `infra/main.example.bicepparam` into your organisation's private deployment repository as `main.bicepparam`, point its `using` line at `infra/main.bicep` in your copy of this product, and fill it in there. Your real values (tenant, sites, mailbox) never go into the product repository.

- `organisation`: your organisation's name for the User-Agent (`NONISV|name|SharePointManager/version`). Letters, digits, spaces and `. & _ -`.
- `location`: optional; defaults to the resource group's region. Flex Consumption must be available there.
- `tenantHost`: your tenant host, `<tenant>.sharepoint.com` (no `https://`, no path).
- `siteAllowlist`: **3 to 5 pilot sites**, comma-separated. Any link inside a site works and means the whole site, subsites included. **Commit the file** in your deployment repository, so a later deployment keeps them.
- `scanAllSites`: keep `false` for the pilot. With `false`, an empty allow-list stops the scanner instead of scanning every site.
- `tenantQuotaBytes` and `tenantQuotaConfirmed`: from `infra/check-tenant-storage.ps1`, run by a SharePoint admin with their own account (read-only; it needs PnP.PowerShell and an app registration of your own for `-ClientId`, see the script's header), or from SharePoint admin center, Storage (decision D7). Leave `'0'` and `''` if unknown.
- `pilotProbes`: keep `true` for the pilot.
- `hourlySchedule` and `dailySchedule`: NCRONTAB in UTC, defaults `0 5 * * * *` and `0 30 2 * * *`. Flex Consumption has no time zone setting, so don't add `WEBSITE_TIME_ZONE` or `TZ`. For the first full baseline you can use catch-up mode: set `hourlySchedule` to `0 */15 * * * *`, redeploy, and set it back once the run log shows no more baseline libraries.
- `alertEmail`: leave empty for now (step 7).
- `exceptionsFile`: names the JSON file of approved exceptions (check C4), relative to the function app root, that you copy into `scanner/` before publishing (step 5). The format is in `schemas/settings.md`. `tools/new-deployment.sh` sets it to `exceptions.json` and creates an empty one, so later exceptions need no redeploy. By hand, leave it empty unless you have exceptions. **When it's set, the file must be in the package:** a missing file stops the daily run.

The other parameters (`namePrefix`, `siteExclude`, `dailyQuotaGb`, `maximumInstanceCount`, `tags` and the dashboard's) are explained in the example file's comments and in each parameter's `@description` in `infra/main.bicep`; the defaults suit a pilot.

Set app settings only through this file. Every deployment rewrites all app settings, so a value changed in the portal is lost on the next deployment. Non-secret tuning knobs from `schemas/settings.md` go in `extraAppSettings`.

## 2. Deploy the infrastructure

```bash
az login
az account set --subscription "<subscription-id>"
PARAMS=<path to your main.bicepparam>

# Once: the resource group, in a region where Flex Consumption is available
az group create --name rg-spm --location <region>

# Preview. Read the output: only rg-spm resources should be created.
az deployment group what-if \
  --resource-group rg-spm \
  --template-file infra/main.bicep \
  --parameters "$PARAMS"

# Deploy
az deployment group create \
  --resource-group rg-spm \
  --name spm-infra \
  --template-file infra/main.bicep \
  --parameters "$PARAMS"

# Outputs you need later
az deployment group show --resource-group rg-spm --name spm-infra \
  --query properties.outputs -o json
```

Keep `functionAppName`, `uamiPrincipalId` and `workspaceCustomerId` from the outputs. None of the outputs are secrets.

## 3. Lock the resource group and check basic auth

```bash
az lock create --name spm-no-delete --lock-type CanNotDelete \
  --resource-group rg-spm --notes "SharePoint Manager: R1. Remove only for teardown."

APP=$(az deployment group show -g rg-spm -n spm-infra --query properties.outputs.functionAppName.value -o tsv)
APP_ID=$(az functionapp show -g rg-spm -n "$APP" --query id -o tsv)
az resource show --ids "$APP_ID/basicPublishingCredentialsPolicies/scm" --query properties.allow   # expect false
az resource show --ids "$APP_ID/basicPublishingCredentialsPolicies/ftp" --query properties.allow   # expect false
```

Two side effects of the lock: role assignments in the group can't be deleted while it's there, and Resource Manager can't prune the deployment history, so deployments fail once the group reaches 800 deployments. Delete old deployment records now and then if you redeploy often.

## 4. Grant the permissions (four-eyes)

The script grants exactly these application permissions and nothing else:

| API | Permission |
|---|---|
| Microsoft Graph | `Sites.Read.All` |
| Office 365 SharePoint Online | `Sites.Read.All` |

Admin A (Privileged Role Administrator, activated in PIM) runs it while admin B watches or reviews the transcript:

```powershell
cd infra
Start-Transcript -Path ./grant-$(Get-Date -Format yyyyMMdd-HHmm).log

# 1. Preview: read-only sign-in, prints the app role ids, changes nothing
./grant-permissions.ps1 -PrincipalId <uamiPrincipalId> -TenantId <tenant>.onmicrosoft.com -WhatIf

# 2. Grant: confirms each permission, then lists every assignment of the identity
./grant-permissions.ps1 -PrincipalId <uamiPrincipalId> -TenantId <tenant>.onmicrosoft.com
$LASTEXITCODE   # must be 0

Stop-Transcript
```

- With another `namePrefix`, add `-ExpectedDisplayName id-<namePrefix>-scanner` to both commands (and to `revoke-permissions.ps1`): the scripts refuse an identity with another name.
- If the sign-in asks for consent for Microsoft Graph Command Line Tools, consent for yourself only. Don't select "Consent on behalf of your organization".
- Exit code 1 means a permission outside the approved list is present, or an approved one is missing. Exit code 2 means the script stopped on an error: usually a check before anything was granted (wrong identity, or an app role id that doesn't match the id pinned in the script), but it can also happen after some grants. The output lists what was granted; run the script again with `-WhatIf` to see the current state. Stop and investigate in every case.
- Admin B checks:
  - the `SHA-256` line in the output equals the hash noted when reviewing the script (pre-consent condition 6);
  - the final table matches architecture section 8.1 (P1 and P3);
  - independently of the transcript, the Entra audit log shows exactly two "Add app role assignment to service principal" entries for the identity;
  - `az role assignment list --assignee <uamiPrincipalId> --all -o table` shows only the four Bicep role assignments, and the federated-credential list (condition 7) is still empty.
- Admin B signs the change record. Attach the transcript to the change. It contains admin A's sign-in name and the identity's ids, but no secrets.
- Afterwards, admin A removes their own consent for Microsoft Graph Command Line Tools (Entra admin center → Enterprise applications → Microsoft Graph Command Line Tools → Permissions), so the `AppRoleAssignment.ReadWrite.All` grant doesn't linger (review L8).

## 5. Publish the scanner code

Check the allowlist first:

```bash
az functionapp config appsettings list -g rg-spm -n "$APP" \
  --query "[?name=='SPM_SITE_ALLOWLIST'].value" -o tsv
```

If `exceptionsFile` is set (the starter sets it), copy that file from your deployment repository into `scanner/` first, at the path `exceptionsFile` names, so it goes into the package. Without it, the daily run stops. Don't commit it to the product repository: add it to the product clone's `.git/info/exclude`.

Then publish from `scanner/`. Both commands below sign in with Entra (basic auth is off) and request a remote build, which Flex Consumption requires for Python:

```bash
cd scanner
func azure functionapp publish "$APP"
```

Or with the Azure CLI and a zip of the project root. The zip doesn't apply `.funcignore`, so leave out everything it lists (`.venv`, `tests`, `local.settings.json`, `.coverage` and the rest):

```bash
az functionapp deployment source config-zip -g rg-spm -n "$APP" \
  --src ../scanner.zip --build-remote true
```

- Never pass `--publish-local-settings`; app settings come from Bicep.
- After the pilot, deploy only from the pipeline (R1). The GitHub Action and the Azure Pipelines task detect Flex Consumption on their own.
- Check that both timers exist: `az functionapp function list -g rg-spm -n "$APP" --query "[].name"`.

## 6. Read the first results

With the default schedules, the hourly run starts at :05 past each hour and the daily run at 02:30 UTC. Open `law-spm`, then Logs, and run these queries.

Run log, last 24 hours:

```kusto
SPM_RunLog_CL
| where TimeGenerated > ago(24h)
| project TimeGenerated, RunType, Status, DurationSec, LibrariesProcessed, LibrariesFailed,
          ItemsProcessed, Requests, Throttled, Errors, Notes
| order by TimeGenerated desc
```

Pilot probes from the latest daily run:

```kusto
SPM_RunLog_CL
| where isnotnull(Probes)
| top 1 by TimeGenerated
| project TimeGenerated, RunId, Probes
```

Changes per site, last 24 hours:

```kusto
SPM_Changes_CL
| where TimeGenerated > ago(24h)
| summarize Created = sum(CreatedCount), Modified = sum(ModifiedCount), Deleted = sum(DeletedCount),
            NetGB = round((sum(CreatedBytes) + sum(ModifiedNetBytes) - sum(DeletedBytes)) / 1e9, 2)
    by SiteId
| order by NetGB desc
```

Findings in the latest snapshot:

```kusto
SPM_Findings_CL
| where SnapshotDate == toscalar(SPM_Findings_CL | summarize max(SnapshotDate))
| summarize Files = count(), GB = round(sum(SizeBytes) / 1e9, 1) by FindingType, Category
| order by GB desc
```

`SPM_Findings_CL` and `SPM_FileEvents_CL` hold file names and URLs, which are personal data. Look at summaries like the one above, and don't export rows outside the workspace.

If nothing arrives, check `Status` and `Notes` in the run log first, then `AppExceptions` in the same workspace.

## 7. Turn on the health alert

After the first `Succeeded` run, set `alertEmail` in your `main.bicepparam` to the shared mailbox and run step 2 again. These alerts come with it:

- "Scanner unhealthy" fires when no run has succeeded in 3 hours and is evaluated every hour. Setting it earlier makes it fire every hour while there is no code.
- Confirmed archived sites are shown under **Archived** and are skipped by the scanner. An hourly run can still report `Succeeded` when all active libraries scan successfully. The run log counts the skips in `Probes.stats.archivedSitesSkipped`.
- "identity change" fires on any federated-credential or role-assignment write in `rg-spm` (review H1). By default it is an activity-log alert: one email per write, so each deployment in step 2 sends several. If the subscription's activity log already goes to a Log Analytics workspace (often the SIEM's), set `activityLogWorkspaceId` to that workspace: the alert then counts the writes every 15 minutes and sends one email per deployment, about 10 to 25 minutes after it. Its own managed identity gets Log Analytics Data Reader on that workspace, limited by a condition to the `AzureActivity` table and this subscription's rows. The deployer needs User Access Administrator or Owner on the workspace's resource group. Once that grant exists, `grantActivityLogReader = false` lets someone without rights there deploy; the grant stays.
  - **Switching an existing deployment to the grouped alert:** an incremental deployment doesn't delete the old `alert-<prefix>-identity-change` rule. Delete it yourself after the new one exists; the delete lock has to come off for that, so put it back straight after.
- "code change" fires on any write or delete in the storage account's `deployments` container, which holds the code package the identity runs (R1). Each deployment in step 5 fires it too: check every alert against the change record. It is checked every 15 minutes, and the storage logs can take a few minutes to arrive.
- Each "identity change" and "code change" email names who made the change, from which IP, what kind of change it was and how many writes, one email per caller. A publish writes the code package as the scanner's own identity, so "code change" names that identity.
- "Unusual site growth" fires once a day for a site that grew far more than it usually does (check C7).

The workspace has a daily cap of 2 GB (`dailyQuotaGb`). When the cap is reached, ingestion stops until the next day, and this alert fires too.

### Keep the archive inventory current

**Needs:** the dashboard (step 8) with its own address (`dashboardHost`, "Your own address" in step 8), and a dashboard package built with `SPM_PACKAGE_ARCHIVE_SYNC=1` (item 3 below). Without either, the dashboard starts with the sync turned off and logs why. Set it up after step 8.

For occasional archiving, use **Archive → Sync archived sites** on the dashboard after archiving or reactivating a site. The button uses the signed-in SharePoint administrator’s delegated access. It lists archived and reactivating sites through the SharePoint admin service and replaces the inventory only after both queries complete. It has no app-only SharePoint grant and needs no Windows runner.

1. Choose the app registration that signs in for the sync. It can be the existing operator app or a separate single-tenant app with assignment required. Reusing the operator app means one app holds both delegated write scopes. Both are delegated, so a user never gets more than their own SharePoint rights, and only the dashboard's federated identities can redeem its sign-ins. The two features can no longer be switched off separately in Entra, though. On that app, add a **Web** redirect URI of `https://<dashboardHost>/api/archive-sync/callback`. Add the `SPM.ArchiveSync` app role to both the dashboard app and the sync app. Assign the named admins who will run the sync, or the SharePoint admin group, to that role on both apps. `SPM.ArchiveSync` alone doesn't open the dashboard, which shows file names: the admins who run the sync also need `SPM.Reader` on the dashboard app. SharePoint checks the administrator's effective rights when they sign in. Activate any required PIM role before syncing.
2. On the sync app, add the **SharePoint** delegated scope `AllSites.FullControl` (and delegated `openid` and `profile` if it doesn't have them). Grant tenant admin consent for that scope only. The dashboard requests it for `https://<tenant>-admin.sharepoint.com`, the admin site the reader calls, and only for the interactive sync. It doesn't ask for a refresh token or get an application permission.

   A separate sync app, from the shell of step 8 (`NAME` is the dashboard's own address, `$A` the `SPM.ArchiveSync` role id of the dashboard app):

   ```bash
   NAME=<the dashboard's own address>
   S=$(uuidgen)
   cat > sync-roles.json <<EOF
   [{"allowedMemberTypes":["User"],"description":"Sync the list of archived sites from the SharePoint Manager dashboard.","displayName":"SPM Archive Sync","id":"$S","isEnabled":true,"value":"SPM.ArchiveSync"}]
   EOF
   SPO=00000003-0000-0ff1-ce00-000000000000                 # Office 365 SharePoint Online
   FULL=$(az ad sp show --id $SPO --query "oauth2PermissionScopes[?value=='AllSites.FullControl'].id" -o tsv)
   cat > sync-rra.json <<EOF
   [{"resourceAppId":"00000003-0000-0000-c000-000000000000","resourceAccess":[{"id":"37f7f235-527c-4136-accd-4a02d197296e","type":"Scope"},{"id":"14dad69e-099b-42c9-810b-d002981feec1","type":"Scope"}]},
    {"resourceAppId":"$SPO","resourceAccess":[{"id":"$FULL","type":"Scope"}]}]
   EOF
   SYNCAPP=$(az ad app create --display-name "SharePoint Manager archive sync" --sign-in-audience AzureADMyOrg \
     --web-redirect-uris "https://$NAME/api/archive-sync/callback" --enable-id-token-issuance false \
     --enable-access-token-issuance false --app-roles @sync-roles.json --required-resource-accesses @sync-rra.json --query appId -o tsv)
   SYNCSP=$(az ad sp create --id $SYNCAPP --query id -o tsv)
   az ad sp update --id $SYNCAPP --set appRoleAssignmentRequired=true
   az ad app permission admin-consent --id $SYNCAPP      # openid, profile and SharePoint AllSites.FullControl (delegated)
   ```

   Assign the admins' group to `SPM.ArchiveSync` on both apps (`appRoleId` `$S` on `$SYNCSP`, and `$A` on the dashboard's `$SP`, as in step 8.2), and to `SPM.Reader` on the dashboard app.
3. Build and publish the dashboard zip with `SPM_PACKAGE_ARCHIVE_SYNC=1 ./package.sh <config.json> <output.zip>` using the .NET 10 SDK. The zip includes a self-contained Linux x64 archive reader, built with invariant globalization so it doesn't depend on ICU in the App Service image. Deploy the infrastructure with `archiveSyncClientId` set to the sync app's client ID. This creates the user-assigned identity `id-<namePrefix>-dashboard-archive-sync`, attaches it to the dashboard, and grants it `Storage Table Data Contributor` on the inventory table only. Add a federated credential to the sync app with the deployment output `dashboardArchiveSyncIdentityPrincipalId` as subject: `az ad app federated-credential create --id $SYNCAPP --parameters "{\"name\":\"dashboard-archive-sync\",\"issuer\":\"https://login.microsoftonline.com/<tenant id>/v2.0\",\"subject\":\"<dashboardArchiveSyncIdentityPrincipalId>\",\"audiences\":[\"api://AzureADTokenExchange\"]}"`. If you reuse the operator app, this is a second credential next to the operator identity's.
   - Deployed archive sync before this change? Earlier templates gave the inventory table's write role to the dashboard's own (system-assigned) identity. A new deployment adds the role for the archive sync identity but doesn't remove the old assignment, so remove it once: on the `spmarchiveinventory` table, delete the `Storage Table Data Contributor` assignment whose principal is the dashboard web app.
   - The Bicep deployment replaces the scanner's whole app-settings list. Any setting added by hand, such as a manual `SPM_SITE_ARCHIVED` exclusion, must be in `extraAppSettings`, or the deployment removes it.
   - When a sync fails, the dashboard logs the reader's exit code and the exception type. For a SharePoint error it also logs the server error type, code and message, with URLs removed. Look for `Archive inventory read failed` in the dashboard's log stream.
4. Leave any manual archive exclusions in place for the pilot. Have an assigned SharePoint admin run the button and check that the inventory includes the known archived sites and has a recent capture time. Enable `SPM_ARCHIVE_INVENTORY=true` for the scanner and verify a run skips the confirmed archives and the dashboard reports the verified timestamp. Clear the manual entries covered by the verified inventory after that run. Leave `SPM_ARCHIVE_INVENTORY_SCHEDULED` disabled for manual sync.
5. Make it a rule: **press Sync after every archive or reactivation**. The scanner trusts the inventory over Graph, so a site reactivated without a sync stays skipped until the next one. Set `SPM_ARCHIVE_INVENTORY_MAX_AGE_DAYS` (for example `7`) in `extraAppSettings` so an old inventory raises the archive inventory warning.

The sync keeps only sites the scanner has reported in scope (the latest site list in `SPM_Sites_CL`), so run it after the scanner's first daily run. If that list can't be read, the sync stops and the last inventory stays. Findings of a site archived for longer than `SPM_ARCHIVED_FINDINGS_DAYS` (90 days by default) are deleted; if the site comes back, its libraries are fully resynced and the flagged files reappear.

The scanner consumes an archive inventory from the `spmarchiveinventory` table in its state storage account. Deploy the Bicep template to create the table. The publisher needs **Storage Table Data Contributor** scoped to this table and access to enumerate archive status in the SharePoint admin service. An administrator can use their existing delegated SharePoint access to publish interactively. For an unattended publisher, use a separate identity. Microsoft documents [SharePoint `Sites.FullControl.All` and tenant admin consent](https://learn.microsoft.com/en-us/sharepoint/dev/sp-add-ins/sharepoint-admin-apis-authentication-and-authorization) for app-only admin API access. This permission allows writes across the tenant and requires explicit approval. The scanner continues to use its existing read-only SharePoint grants.

The dashboard button above is the recommended publisher. The PowerShell publisher below is for unattended or Windows-only setups. Unlike the button, it publishes every archived site in the tenant, including sites outside the scanner's scope, so the inventory holds more site URLs than architecture section 6 lists. Give the signed-in account the table role first:

```bash
ST=$(az storage account list -g rg-spm --query "[?starts_with(name,'stspm')].id" -o tsv)
az role assignment create --role "Storage Table Data Contributor" --assignee <your user or identity object id> \
  --scope "$ST/tableServices/default/tables/spmarchiveinventory"
```

From a Windows host with Azure CLI and the SharePoint Online PowerShell module (import it with `-UseWindowsPowerShell` in PowerShell 7), an authorized SharePoint admin can publish the initial snapshot with:

```powershell
./infra/sync-archive-inventory.ps1 -TenantName contoso -StorageAccount <scanner-storage-account>
```

Sign Azure CLI in with the table writer before the interactive run. When archiving or reactivating via `archive-sites.ps1`, supply `-InventoryStorageAccount` to publish the new state as soon as SharePoint confirms it. For changes made in the admin center, run the publisher after the change or set up unattended reconciliation.

The publisher supports a compatible Azure Windows runner using `-ManagedIdentity` and, for a user-assigned identity, `-ManagedIdentityClientId`. GitHub-hosted Windows runners are also available without provisioning a VM. They would need a separate authentication setup, such as [`Connect-SPOService` with a certificate](https://learn.microsoft.com/en-us/powershell/module/microsoft.online.sharepoint.powershell/connect-sposervice) and Azure federated sign-in for the table. Verify the SharePoint Online PowerShell module and connection on the chosen runner. Schedule reconciliation ahead of the scanner's :05 slot (for example at :55 UTC) and retry transient failures.

Check that the publisher can list **Archived** and **Reactivating** sites and that the first snapshot contains the known archived sites. Set `SPM_ARCHIVE_INVENTORY=true` in the deployment's extra settings after verifying that snapshot, then clear any manual archive entries the inventory now covers. A failed publisher leaves the last verified inventory intact. The scanner reports an unreadable inventory through a separate warning alert. If reconciliation runs on a schedule, also set `SPM_ARCHIVE_INVENTORY_SCHEDULED=true` to warn when the snapshot is over two hours old. With interactive syncs, an older verified snapshot continues to apply without an age warning. The Archive page shows the timestamp of the last verified inventory reported by a scanner run. Its successful-run alert continues to check for `Succeeded` runs.

## 8. The dashboard (optional)

The dashboard is a web app in the same resource group ([ADR-003](adr/ADR-003-dashboard-and-alerting.md), [backend](../dashboard/backend/README.md)). It reads the `SPM_*` tables and, when the scanner keeps file names out of Log Analytics, the `spmfindings` table. By default, it has no SharePoint or Graph permission. The optional archive sync and operator actions use separate Entra apps and delegated access. Cost: App Service B1, about €11 a month.

**Who:** an admin who can create app registrations and grant admin consent (Cloud Application Administrator or higher), and who can assign roles in the resource group (Owner, or User Access Administrator with Contributor).

1. **App registration** (sign-in only). Its web address is `app-<namePrefix>-dashboard-<suffix>.azurewebsites.net`, where the suffix is the same as the Function App's (`func-<namePrefix>-scanner-<suffix>`, the `functionAppName` output of step 2). The third role, `SPM.ArchiveSync`, is only used by the optional archive sync; it does nothing until that is set up.

   ```bash
   APP_NAME=$(az deployment group show -g rg-spm -n spm-infra --query properties.outputs.functionAppName.value -o tsv)
   SUFFIX=${APP_NAME##*-}
   HOST=app-spm-dashboard-$SUFFIX.azurewebsites.net
   R=$(uuidgen); O=$(uuidgen); A=$(uuidgen)
   cat > roles.json <<EOF
   [{"allowedMemberTypes":["User"],"description":"View the SharePoint Manager dashboard. Read-only.","displayName":"SPM Reader","id":"$R","isEnabled":true,"value":"SPM.Reader"},
    {"allowedMemberTypes":["User"],"description":"Act on findings (v0.3; off until enabled).","displayName":"SPM Operator","id":"$O","isEnabled":true,"value":"SPM.Operator"},
    {"allowedMemberTypes":["User"],"description":"Sync the list of archived sites (off until enabled). Needs SPM.Reader too.","displayName":"SPM Archive Sync","id":"$A","isEnabled":true,"value":"SPM.ArchiveSync"}]
   EOF
   cat > rra.json <<'EOF'
   [{"resourceAppId":"00000003-0000-0000-c000-000000000000","resourceAccess":[{"id":"37f7f235-527c-4136-accd-4a02d197296e","type":"Scope"},{"id":"14dad69e-099b-42c9-810b-d002981feec1","type":"Scope"}]}]
   EOF
   DASHAPP=$(az ad app create --display-name "SharePoint Manager dashboard" --sign-in-audience AzureADMyOrg \
     --web-redirect-uris "https://$HOST/.auth/login/aad/callback" --enable-id-token-issuance true \
     --enable-access-token-issuance false --app-roles @roles.json --required-resource-accesses @rra.json --query appId -o tsv)
   SP=$(az ad sp create --id $DASHAPP --query id -o tsv)
   az ad sp update --id $DASHAPP --set appRoleAssignmentRequired=true
   az ad app permission admin-consent --id $DASHAPP      # openid and profile only
   ```

   No client secret and no certificate: Easy Auth then asks for an ID token only, and the app holds no credential.

2. **Give the reader role to one group**, the people who should see the dashboard:

   ```bash
   az rest --method POST --url "https://graph.microsoft.com/v1.0/servicePrincipals/$SP/appRoleAssignedTo" \
     --body "{\"principalId\":\"<group object id>\",\"resourceId\":\"$SP\",\"appRoleId\":\"$R\"}"
   ```

3. **Deploy** (step 2) with `dashboardClientId = '<DASHAPP>'` in the parameter file. What-if first: it adds the plan, the web app, its two basic-auth policies, its sign-in settings and the role assignments of its identity: one (read the `SPM_*` tables), or two when file names stay out of Log Analytics or operator actions are on (read the `spmfindings` table). The identity-change alert sends one email for them.

4. **Publish the code**, from `dashboard/`, with the organisation's `config.json` (at least `{"dataSource": "api"}`; the other keys are in the [frontend README](../dashboard/prototype/README.md#configuration)):

   ```bash
   ./package.sh <path to config.json> /tmp/spm-dashboard.zip
   az webapp deploy -g rg-spm -n app-spm-dashboard-$SUFFIX --src-path /tmp/spm-dashboard.zip --type zip
   ```

   The build installs `requirements.txt` (pinned and hashed) and takes a few minutes; `az` can time out before it finishes. Check it with `az rest --resource https://management.azure.com --url https://app-spm-dashboard-$SUFFIX.scm.azurewebsites.net/api/deployments/latest --query status` (4 is success; basic auth is off, so a plain browser or `curl` gets 401).

5. **Check:**
   - without signing in, `curl https://$HOST/api/sites` answers 401, and a browser is sent to your tenant's sign-in page;
   - a member of the group sees the dashboard; someone outside it gets an Entra error, and a Global Administrator without the role gets the dashboard's own "No access" page;
   - flagged files show names and an **Open** link (when file names stay out of Log Analytics, this proves the table role works).

**Your own address (optional).** To serve the dashboard at a custom domain such as `dashboard.contoso.com`:

1. In your DNS: a CNAME from the name to `app-<namePrefix>-dashboard-<suffix>.azurewebsites.net`, and a TXT record `asuid.<name>` with the web app's `customDomainVerificationId` (`az webapp show … --query customDomainVerificationId`).
2. `az webapp config hostname add -g <rg> --webapp-name <app> --hostname <name>`, then a free managed certificate: `az webapp config ssl create -g <rg> -n <app> --hostname <name>` and, once issued, `az webapp config ssl bind -g <rg> -n <app> --certificate-thumbprint <thumbprint> --ssl-type SNI`. It renews itself while the CNAME stays.
3. Add `https://<name>/.auth/login/aad/callback` to the app registration's web redirect URIs. Keep the old one: a visitor at the old address signs in there first.
4. Set `dashboardHost = '<name>'` in the parameter file and deploy: the backend then redirects every other host name to it (`SPM_CANONICAL_HOST`). The domain and certificate are separate resources a redeploy leaves alone.

**Operator actions (v0.3, optional).** Operators can move flagged files to their site's recycle bin from the dashboard ([architecture section 16](architecture.md#16-dashboard-actions-v03)). They sign in a second time, to a separate app registration that only `SPM.Operator` can use, at the moment of each action; the backend swaps that sign-in for a delegated Graph token (`Files.ReadWrite.All`, no refresh token), moves the files with it and drops it. Readers never get a write token. Needs the custom domain above.

**Before:** the change approval for v0.3, a Conditional Access policy that covers the operator app (MFA, compliant device, short sign-in frequency), and dedicated admin accounts for operators.

1. **Operator app registration.** Web redirect URI on the dashboard's own address; no secret, no certificate:

   ```bash
   NAME=<the dashboard's own address>          # e.g. dashboard.contoso.com
   OPR=$(uuidgen)                              # the operator app's role id ($O is the dashboard app's, step 8.1)
   cat > op-roles.json <<EOF
   [{"allowedMemberTypes":["User"],"description":"Move flagged files to the recycle bin from the SharePoint Manager dashboard.","displayName":"SPM Operator","id":"$OPR","isEnabled":true,"value":"SPM.Operator"}]
   EOF
   cat > op-rra.json <<'EOF'
   [{"resourceAppId":"00000003-0000-0000-c000-000000000000","resourceAccess":[{"id":"37f7f235-527c-4136-accd-4a02d197296e","type":"Scope"},{"id":"14dad69e-099b-42c9-810b-d002981feec1","type":"Scope"},{"id":"863451e7-0667-486c-a5d6-d135439485f0","type":"Scope"}]}]
   EOF
   OPAPP=$(az ad app create --display-name "SharePoint Manager operator" --sign-in-audience AzureADMyOrg \
     --web-redirect-uris "https://$NAME/api/actions/callback" --enable-id-token-issuance false \
     --enable-access-token-issuance false --app-roles @op-roles.json --required-resource-accesses @op-rra.json --query appId -o tsv)
   OPSP=$(az ad sp create --id $OPAPP --query id -o tsv)
   az ad sp update --id $OPAPP --set appRoleAssignmentRequired=true
   az ad app permission admin-consent --id $OPAPP      # openid, profile and Files.ReadWrite.All (delegated); profile puts oid in the ID token
   ```

   `Files.ReadWrite.All` is delegated: a call can never do more than the operator's own SharePoint rights allow.

2. **Give the operator role to the operators' group(s) on both apps**, as for the reader role: `appRoleId` `$OPR` on `$OPSP` (the operator sign-in) and `$O` on the dashboard's `$SP` (the dashboard checks it before it shows or starts an action). Operators need `SPM.Reader` on the dashboard app too, to see it. Global Administrators bypass "assignment required", so the backend also checks the role in both ID tokens.

3. **Deploy** with `operatorClientId = '<OPAPP>'`. It adds the operator identity (`id-<namePrefix>-dashboard-operator`, no Azure roles), a data collection rule for `SPM_Actions_CL` with a write role on it for the dashboard, and the app settings.

4. **Federated credential**: the operator identity is the app's only credential. Its principal id is the deployment output `dashboardOperatorIdentityPrincipalId`:

   ```bash
   az ad app federated-credential create --id $OPAPP --parameters "{\"name\":\"dashboard\",\"issuer\":\"https://login.microsoftonline.com/<tenant id>/v2.0\",\"subject\":\"<dashboardOperatorIdentityPrincipalId>\",\"audiences\":[\"api://AzureADTokenExchange\"]}"
   ```

5. **Turn on the buttons:** `"actions": true` in `config.json`, and publish the code again.

6. **Check:** an operator moves one test file. The file is in the site's recycle bin; `SPM_Actions_CL` has a `Requested` and a `Moved` row with their account; the Entra sign-in log shows the operator app with the Conditional Access result; Purview's audit log has `FileRecycled` under the operator's own account. Someone without the role is stopped at the operator sign-in.

**Turn the actions off:** `"actions": false` in `config.json` and publish; to remove them, set `operatorClientId = ''`, deploy, and delete the operator app registration.

**Remove the dashboard:** remove its identity's role assignments (`az role assignment delete --assignee <dashboardPrincipalId>`; they would otherwise stay behind as "unknown"), delete the web app and its plan (`az webapp delete`, `az appservice plan delete`), and, if they were set up, the identities `id-<namePrefix>-dashboard-operator` and `id-<namePrefix>-dashboard-archive-sync` and the actions data collection rule (`az identity delete`, `az monitor data-collection rule delete`). Delete the app registrations: the dashboard's (`az ad app delete --id $DASHAPP`) and, if any, the operator and archive sync apps, which hold tenant-wide admin consent for delegated write scopes. Remove `dashboardClientId`, `operatorClientId` and `archiveSyncClientId` from the parameter file.

## Rollback and teardown

### Stop the scanner now (incident)

1. Stop the app: `az functionapp stop -g rg-spm -n "$APP"`.
2. Remove the permissions (Privileged Role Administrator):

   ```powershell
   cd infra
   ./revoke-permissions.ps1 -PrincipalId <uamiPrincipalId> -TenantId <tenant>.onmicrosoft.com
   ```

   Add `-RemoveUnapproved` if the grant script reported an unapproved role. Tokens already issued to the identity stay valid until they expire, and managed-identity tokens are cached for up to about 24 hours, which is why step 1 comes first and the app stays stopped.

   If the identity may have been taken over (review H1): delete every federated credential on it (`az identity federated-credential list` / `delete`), find other resources it's attached to (`az resource list --query "[?identity.userAssignedIdentities]"` and look for `id-spm-scanner`), and detach it from them.

3. Tell Security, so they can review the Graph activity logs for the identity.

### Roll back code or infrastructure

- Code: publish the previous release again (step 5). Flex Consumption has no deployment slots.
- Infrastructure: deploy the previous version of `infra/` from git (step 2). Deployments are incremental, so resources removed from the template stay until you delete them.

### Tear down

1. Run `revoke-permissions.ps1` and confirm exit code 0.
2. Remove the lock: `az lock delete --name spm-no-delete --resource-group rg-spm`.
3. Delete the workspace permanently, so that the file names in it don't sit in soft-delete for 14 days: `az monitor log-analytics workspace delete -g rg-spm -n law-spm --force true --yes`.
4. Delete the group: `az group delete --name rg-spm`. Deleting `id-spm-scanner` also deletes its service principal.
5. Delete the app registrations of the dashboard, the operator actions and the archive sync, if you created them (`az ad app delete --id <client id>`). The operator and archive sync apps hold tenant-wide admin consent for delegated write scopes, so don't leave them behind.
6. With `activityLogWorkspaceId` set, remove the alert's reader role on that workspace (`az role assignment list --scope <workspace id> -o table`, then `az role assignment delete`).
7. Ask Security to retire the Sentinel rules for the identity and record the teardown in the change.
