# Testing Sites.Selected

`Sites.Read.All` lets the scanner's identity read every file in every site and OneDrive (risk R3). `Sites.Selected` would limit it to the sites an admin grants, one by one: OneDrive, and any site left out, would be beyond its reach. [ADR-001](adr/ADR-001-scanner-compute-and-identity.md) rejected it because it can't discover sites. A grant script and a site list could replace discovery, but only if the scanner's other requests work under `Sites.Selected`. Community reports say listing a site's libraries may return nothing, and the scanner can't work without that list.

This test answers that in about an hour, with a test app that can read one site, before anyone changes the scanner. Nothing in it touches the scanner's own identity.

You need: Global Admin (or Application Administrator plus Privileged Role Administrator), the Azure CLI, Microsoft Graph PowerShell, and the scanner's Python environment (`scanner/README.md`). Pick a **test site** without sensitive content, and a **second site** that you won't grant. Tell the other admin, and note the test in your change log: it adds an app registration and a site permission for a few hours.

## 1. A certificate, outside the repository

It stays on your computer and expires in 7 days:

```bash
mkdir -p ~/spm-sites-selected-test && cd ~/spm-sites-selected-test
openssl req -x509 -newkey rsa:2048 -nodes -days 7 -subj "/CN=spm-sites-selected-test" -keyout test.key -out test.crt
cat test.key test.crt > test.pem
```

## 2. The test app

```bash
APP=$(az ad app create --display-name spm-sites-selected-test --query appId -o tsv)
az ad sp create --id "$APP"
az ad app credential reset --id "$APP" --cert @test.crt
echo "$APP"
```

## 3. Sites.Selected on Graph and SharePoint, and read on the test site

```powershell
Connect-MgGraph -TenantId <tenant>.onmicrosoft.com -Scopes AppRoleAssignment.ReadWrite.All, Application.Read.All, Sites.FullControl.All
$app = Get-MgServicePrincipal -Filter "appId eq '<APP>'"

# Graph and SharePoint Online, each with its own Sites.Selected application role
foreach ($resourceAppId in '00000003-0000-0000-c000-000000000000', '00000003-0000-0ff1-ce00-000000000000') {
    $resource = Get-MgServicePrincipal -Filter "appId eq '$resourceAppId'"
    $role = $resource.AppRoles | Where-Object { $_.Value -eq 'Sites.Selected' -and $_.AllowedMemberTypes -contains 'Application' }
    New-MgServicePrincipalAppRoleAssignment -ServicePrincipalId $app.Id -PrincipalId $app.Id -ResourceId $resource.Id -AppRoleId $role.Id
}

# Read on the test site only
$site = Get-MgSite -SiteId '<tenant>.sharepoint.com:/sites/<test-site>'
New-MgSitePermission -SiteId $site.Id -BodyParameter @{
    roles = @('read')
    grantedToIdentities = @(@{ application = @{ id = '<APP>'; displayName = 'spm-sites-selected-test' } })
}
```

## 4. Run the scanner's requests as the test app

Wait 5–10 minutes for the grants to take effect. Then, from `scanner/` in your copy of the product:

```bash
../.venv/bin/python -m spm local-run --app-certificate ~/spm-sites-selected-test/test.pem \
  --client-id <APP> --tenant-id <tenant>.onmicrosoft.com \
  --site https://<tenant>.sharepoint.com/sites/<test-site> \
  --site https://<tenant>.sharepoint.com/sites/<second-site>
```

It is the same engine and read-only guard as the scanner, signed in the way the scanner's identity signs in (app-only, `.default` scopes). Nothing is stored or sent.

## 5. What to read in the report

| Question | Where | `Sites.Selected` is workable if |
|---|---|---|
| Can it list the libraries? | the test site's library count, and "Incremental" | the libraries are listed and read: **if none are, stop here.** The scanner can't work without them |
| Delta, quota and file metadata | the test site's files, storage and findings | the figures look like a run with your own access |
| SharePoint REST checks | p1, p6 (version limits), p7 (site admins), p11 (recycle bins), p5 / p14 (storage) | each says what it can read; "denied" on one check means that check would be lost |
| Is the second site refused? | the second site | **access denied**. That is the point of the test |

Record the report, with names and figures removed if it is going outside your organisation.

## 6. Clean up the same day

```powershell
Get-MgSitePermission -SiteId $site.Id | Format-List Id, Roles, GrantedToIdentitiesV2
Remove-MgSitePermission -SiteId $site.Id -PermissionId <the test app's permission id>
Disconnect-MgGraph
```

```bash
az ad app delete --id "$APP"
rm -r ~/spm-sites-selected-test
```

Then remove your own consent for Microsoft Graph Command Line Tools (Entra admin center, Enterprise applications, Microsoft Graph Command Line Tools, Permissions), so `Sites.FullControl.All` and `AppRoleAssignment.ReadWrite.All` don't linger.

## If it works

Moving the scanner to `Sites.Selected` is then a product change, decided in ADR-001:

- the scanner reads its site list from the grants instead of `getAllSites`, and counts sites it can't see as "not granted";
- an admin script grants read on each site, skips OneDrive and any excluded site, and is run again for new sites;
- the change request swaps permissions P1 and P3 for `Sites.Selected`, and the pilot's tests run again.

New sites stay invisible until the script runs again. For a storage overview that is usually acceptable.
