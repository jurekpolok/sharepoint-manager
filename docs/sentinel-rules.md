# Sentinel rules for the scanner identity

The detection rules that pre-consent condition 4 asks for ([deployment.md](deployment.md#pre-consent-conditions)), written out as KQL for Microsoft Sentinel scheduled analytics rules. Create them **after step 2** (the identity exists) and **before step 4** (the grant), so the first call the identity makes is already watched.

Replace the two placeholders in every query with the values from step 2:

- `<principal-id>`: the identity's object id, Bicep output `uamiPrincipalId`
- `<client-id>`: the identity's client (app) id: `az identity show -g rg-spm -n id-spm-scanner --query clientId -o tsv`

## 1. Data the rules need

In the Sentinel workspace, before any rule:

| Table | How it gets there | Needed by |
|---|---|---|
| `MicrosoftGraphActivityLogs` | Entra ID → Diagnostic settings → `MicrosoftGraphActivityLogs` to the Sentinel workspace. Needs Entra ID P1 or P2 | rules 1–3 |
| `AADManagedIdentitySignInLogs` | the same diagnostic setting, category `ManagedIdentitySignInLogs` | investigation |
| `AuditLogs` | the same diagnostic setting, category `AuditLogs` | rule 5 |
| `OfficeActivity` | Sentinel data connector **Microsoft 365** (formerly Office 365), SharePoint enabled | rule 4 |
| `AzureActivity` | Sentinel data connector **Azure Activity**, for the subscription that holds `rg-spm` | rule 6 |

**Keep the Graph activity logs small.** `MicrosoftGraphActivityLogs` holds every Graph call in the tenant (Teams, Outlook, Intune, mobile apps, integrations) and can be several GB a day. If only these rules need it, filter it at ingestion with the workspace's transformation rule (a data collection rule of kind `WorkspaceTransforms`; a workspace has one): stream `Microsoft-Table-MicrosoftGraphActivityLogs`, `transformKql` `source | where ServicePrincipalId == "<principal-id>"`. In a workspace with Microsoft Sentinel, dropped rows aren't charged. The table then only ever holds the scanner's calls, so `MicrosoftGraphActivityLogs | count` stays 0 until the scanner runs: check that Graph logs reach the workspace with the rule's `RowsReceived_Count` metric instead.

**Why rule 4 exists:** the scanner calls SharePoint REST (`/_api/…`) as well as Graph, with its SharePoint `Sites.Read.All`. Those calls are **not** in `MicrosoftGraphActivityLogs`. A stolen SharePoint token could read file contents through REST without any of rules 1–3 seeing it. SharePoint's own audit log (`OfficeActivity`) is the only place file access through REST shows up.

## 2. The rules

For every rule unless it says otherwise: severity **High**, run every **30 minutes**, look back **1 hour**, alert when the result has **more than 0** rows, create an incident, group alerts into one incident per 24 hours. A lookback longer than the run interval gives some duplicate alerts; that is safer than missing a late log row.

### Rule 1: the scanner made a call that isn't a read

```kusto
MicrosoftGraphActivityLogs
| where ServicePrincipalId == "<principal-id>"
| where RequestMethod != "GET" and not(RequestMethod == "POST" and RequestUri has "/$batch")
| project TimeGenerated, RequestMethod, RequestUri, ResponseStatusCode, IPAddress, UserAgent
```

A refused attempt counts too: the scanner's own guard should stop any write before it leaves the app, so a write attempt in the log means the code or the token is not ours.

### Rule 2: file contents or OneDrive

```kusto
MicrosoftGraphActivityLogs
| where ServicePrincipalId == "<principal-id>"
| extend Path = tolower(tostring(split(RequestUri, "?")[0])), Uri = tolower(RequestUri)
| where Path has_any ("/content", "/$value", "/thumbnails", "-my.sharepoint.com", "/personal/", "/me/", "/users/")
     or Uri has "downloadurl"
| project TimeGenerated, RequestMethod, RequestUri, ResponseStatusCode, IPAddress
```

### Rule 3: unusual volume

Run every **1 hour**, look back **8 days**, severity **Medium**. Turn it on after the first baseline (pilot day 2): the first full scan is meant to be much busier than any later hour.

```kusto
let baseline = toscalar(MicrosoftGraphActivityLogs
    | where TimeGenerated between (ago(8d) .. ago(1h)) and ServicePrincipalId == "<principal-id>"
    | summarize Calls = count() by bin(TimeGenerated, 1h)
    | summarize max(Calls));
let recent = toscalar(MicrosoftGraphActivityLogs
    | where TimeGenerated > ago(1h) and ServicePrincipalId == "<principal-id>"
    | count);
print RecentCalls = recent, BusiestHourLastWeek = baseline
| where RecentCalls > 3 * max_of(coalesce(BusiestHourLastWeek, 0), 500)
```

### Rule 4: the scanner touched a file through SharePoint

App-only SharePoint access shows up in `OfficeActivity` with `UserId` `app@sharepoint`, `UserType` `Application`, and the app's client id in `ApplicationId` (and in `AppAccessContext.ClientAppId`). Checked 2026-11-02 on a real tenant's `FileAccessed` events from another app.

⚠ **Check on pilot day 1** which operations the scanner's own metadata reads produce. Run the query as a hunting query after the first scan. If its normal reads show up (for example `FileAccessed` from the delta or version listings), the rule would fire every hour: then keep only the operations that mean content or a change, and record which ones you dropped.

```kusto
OfficeActivity
| where OfficeWorkload in ("SharePoint", "OneDrive")
| where ApplicationId =~ "<client-id>" or tostring(AppAccessContext.ClientAppId) =~ "<client-id>"
| where Operation in~ ("FileAccessed", "FileDownloaded", "FileSyncDownloadedFull", "FilePreviewed",
                       "FileModified", "FileUploaded", "FileDeleted", "FileRenamed", "FileMoved", "FileCopied")
     or OfficeWorkload == "OneDrive"
| project TimeGenerated, Operation, OfficeWorkload, Site_Url, SourceFileName, ClientIP
```

### Rule 5: the identity got a new permission or credential

```kusto
AuditLogs
| where OperationName in ("Add app role assignment to service principal", "Add delegated permission grant",
                          "Add owner to service principal", "Add service principal credentials",
                          "Update service principal")
| where tostring(TargetResources) has "<principal-id>"
| project TimeGenerated, OperationName, InitiatedBy = coalesce(tostring(InitiatedBy.user.userPrincipalName),
          tostring(InitiatedBy.app.displayName)), TargetResources
```

The grant in step 4 fires this rule three times, once per permission. That is expected, and it is admin B's check that exactly three were added.

### Rule 6: someone could take over the identity

Scope: the whole subscription, because a role assignment above `rg-spm` covers the identity too (condition 7).

```kusto
AzureActivity
| where OperationNameValue in~ (
    "MICROSOFT.MANAGEDIDENTITY/USERASSIGNEDIDENTITIES/FEDERATEDIDENTITYCREDENTIALS/WRITE",
    "MICROSOFT.AUTHORIZATION/ROLEASSIGNMENTS/WRITE",
    "MICROSOFT.AUTHORIZATION/ROLEDEFINITIONS/WRITE")
| where ActivityStatusValue in~ ("Success", "Succeeded")
| project TimeGenerated, OperationNameValue, Caller, ResourceGroup, _ResourceId, Properties
```

Severity **Medium** for role assignments, **High** for a federated credential. Every role assignment in the subscription fires it; in a subscription that changes often, narrow it to the scopes above `rg-spm` and to the roles condition 7 lists.

### Rule 7: many files moved by one operator (v0.3)

Only with the operator actions on. From SharePoint's own audit log, so it doesn't depend on the dashboard's `SPM_Actions_CL`. `<operator-app-id>`: the operator app registration's client id.

```kusto
OfficeActivity
| where TimeGenerated > ago(1h)
| where Operation in ("FileRecycled", "FileDeleted")
| where tostring(AppAccessContext.ClientAppId) == "<operator-app-id>" or ApplicationId == "<operator-app-id>"
| summarize Files = count(), Sites = dcount(Site_Url), First = min(TimeGenerated), Last = max(TimeGenerated) by UserId
| where Files > 200
```

Severity **Medium**, run every hour, look back 1 hour. 200 is four full actions of 50 files; set it from what your operators actually do. ⚠ Check with the first test action that the audit event carries the operator app's id.

## 3. Who gets told

Give the rules names that start with the same prefix (for example `SPM – `), so they are easy to pick out.

- **If the workspace already emails selected incidents through a playbook** (an automation rule per analytics rule that runs it): add one automation rule, trigger **When incident is created**, condition **Analytic rule name** is any of the rules, action **Run playbook** with that same playbook. Medium and High rules are then both covered, and nothing else changes.
- **Otherwise:** in the Microsoft Defender portal, **Settings → Microsoft Defender XDR → Email notifications → Incidents**, a rule for source Microsoft Sentinel (detection source *Scheduled detection*) and severity Medium and High. It can't filter on rule names, so it emails every Sentinel incident of that severity. Check how many that is first.

Without one of the two, the rules only create incidents nobody is told about.

## 4. Test before the grant

- Run each query once in **Logs** with the placeholders filled in: it must run without errors (no rows yet is expected).
- After step 4: rule 5 has three alerts, one per permission.
- Pilot day 3: query D in [pilot.md](pilot.md#4-queries) shows only `GET` and `POST …/$batch`, and rules 1 and 2 stayed quiet.
