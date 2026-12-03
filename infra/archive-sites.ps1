#Requires -Version 7.2
#Requires -Modules @{ ModuleName = 'Microsoft.Online.SharePoint.PowerShell'; ModuleVersion = '16.0.25221.12000' }

<#
.SYNOPSIS
    Archives an inactive SharePoint site with Microsoft 365 Archive, or reactivates it. Run by a SharePoint
    Administrator with their own account, after a change record is approved.

.DESCRIPTION
    SharePoint Manager lists archive candidates: sites without content changes for 6 months, largest first
    (the dashboard's Archive page, architecture section 16.7). It can't archive them itself: archiving needs
    the SharePoint Administrator role, and the scanner and dashboard have no such rights. So an admin runs
    this script, after the site owners agreed and a second admin reviewed the plan (four-eyes).

    What archiving does (Microsoft Learn, checked 2026-10-28):
      - The site moves to a cold tier and stops counting toward the tenant's SharePoint storage quota.
      - Nobody can open it while it is archived. Search, retention, holds and eDiscovery keep working.
      - Microsoft 365 Archive charges only for the part where archived plus active storage exceed the quota.
      - Reactivation within 7 days is instant and free. After that it can take up to 24 hours, and Microsoft's
        pages disagree about a reactivation charge: check the price the admin center shows before you confirm.
      - Channel sites, publishing sites and some older templates can't be archived. OneDrive can't either.

    Prerequisite: Microsoft 365 Archive is turned on for the organisation, with pay-as-you-go billing.

    Actions:
      Preview     (default) Shows the site's size, last change, lock and archive state, and runs the archive
                  cmdlet with -WhatIf. Changes nothing.
      Archive     Archives the site. Needs -ChangeRecord and a typed confirmation of the site URL.
      Reactivate  Makes an archived site active again. Needs -ChangeRecord and a typed confirmation.
      Status      Shows the site's archive state.

.PARAMETER TenantName
    The tenant's SharePoint name: 'contoso' for contoso.sharepoint.com.

.PARAMETER SiteUrl
    The site collection, e.g. https://contoso.sharepoint.com/sites/archive-2019. Never a OneDrive site.

.PARAMETER InventoryStorageAccount
    The scanner storage account. After a confirmed archive or reactivation, publish the refreshed archive inventory.
    Requires an Azure CLI sign-in with access to the inventory table.

.PARAMETER ChangeRecord
    For Archive and Reactivate: the approved change record's id. Printed in the record block.

.EXAMPLE
    ./archive-sites.ps1 -TenantName contoso -SiteUrl https://contoso.sharepoint.com/sites/archive-2019
    Preview: the site's figures and a -WhatIf run. Changes nothing.

.EXAMPLE
    ./archive-sites.ps1 -TenantName contoso -SiteUrl https://contoso.sharepoint.com/sites/archive-2019 -Action Archive -ChangeRecord CHG0012346
    Archives the site after a typed confirmation.

.NOTES
    Exit codes: 0 = done (or previewed). 1 = refused or not confirmed. 2 = sign-in or runtime error.
    Sources: https://learn.microsoft.com/microsoft-365/archive/archive-overview,
    https://learn.microsoft.com/powershell/module/microsoft.online.sharepoint.powershell/set-spositearchivestate
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidatePattern('^[a-z0-9][a-z0-9-]*$')]
    [ValidateScript({ $_ -notmatch '-(my|admin)$' }, ErrorMessage = "Give the tenant name only, without '-my' or '-admin'.")]
    [string] $TenantName,

    [Parameter(Mandatory)]
    [string] $SiteUrl,

    [ValidateSet('Preview', 'Archive', 'Reactivate', 'Status')]
    [string] $Action = 'Preview',

    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._/-]{2,63}$')]
    [string] $ChangeRecord,

    [ValidatePattern('^[a-z0-9]{3,24}$')]
    [string] $InventoryStorageAccount
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Write-Section([string] $Title) {
    Write-Host ''
    Write-Host "== $Title =="
}

function Stop-Refused([string] $Why) {
    $Host.UI.WriteErrorLine("REFUSED: $Why")
    exit 1
}

function Get-Property($Object, [string] $Name) {
    $property = $Object.PSObject.Properties[$Name]
    if ($property) { $property.Value } else { 'not shown by this module version' }
}

# --- Check the input before signing in -----------------------------------------------------------
$tenantHost = "$TenantName.sharepoint.com"
$site = $SiteUrl.Trim().TrimEnd('/')
if ($site -notmatch "^https://$([regex]::Escape($tenantHost))/(sites|teams)/[^/?#]+$") {
    Stop-Refused "SiteUrl must be a site collection on $tenantHost, like https://$tenantHost/sites/<name> (not the root site, no OneDrive, no page or library link)."
}
if ($Action -in 'Archive', 'Reactivate' -and -not $ChangeRecord) {
    Stop-Refused "$Action needs -ChangeRecord: the id of the approved change record."
}

try {
    Connect-SPOService -Url "https://$TenantName-admin.sharepoint.com"

    Write-Section 'Site archive'
    Write-Host ("Action     : {0}" -f $Action)
    Write-Host ("Site       : {0}" -f $site)
    Write-Host ("Time (UTC) : {0:yyyy-MM-dd HH:mm:ss}" -f [DateTime]::UtcNow)
    # Four-eyes: the reviewer compares this hash with the reviewed commit (Get-FileHash or shasum -a 256).
    Write-Host ("Script     : {0}" -f $PSCommandPath)
    Write-Host ("SHA-256    : {0}" -f (Get-FileHash -Algorithm SHA256 -LiteralPath $PSCommandPath).Hash)

    $info = Get-SPOSite -Identity $site
    Write-Host ("Template   : {0}" -f $info.Template)
    Write-Host ("Storage    : {0:N1} GB" -f ($info.StorageUsageCurrent / 1024))
    Write-Host ("Last change: {0:yyyy-MM-dd}" -f $info.LastContentModifiedDate)
    Write-Host ("Lock state : {0}" -f $info.LockState)
    Write-Host ("Archive    : {0}" -f (Get-Property $info 'ArchiveStatus'))

    switch ($Action) {
        'Preview' {
            if ($info.Template -match '^(TEAMCHANNEL|BLANKINTERNET|ENTERWIKI)') {
                Write-Warning "This template ($($info.Template)) is one Microsoft 365 Archive can't archive."
            }
            Write-Section 'What archiving would do (-WhatIf)'
            Set-SPOSiteArchiveState -Identity $site -ArchiveState Archived -WhatIf
            Write-Section 'Next'
            Write-Host 'Tell the site owners first: nobody can open the site while it is archived.'
            Write-Host 'To archive, after the change record is approved:   -Action Archive -ChangeRecord <id>'
        }
        'Archive' {
            Write-Host ''
            Write-Warning "Archiving makes $site unavailable to everyone until an admin reactivates it. Within 7 days that is instant and free; later it can take up to 24 hours."
            if ((Read-Host 'Type the site URL to confirm').Trim().TrimEnd('/') -ne $site) { Stop-Refused 'The site URL didn''t match. Nothing was archived.' }
            Set-SPOSiteArchiveState -Identity $site -ArchiveState Archived -NoWait -Force
            Write-Section 'For the change record'
            Write-Host ("Change     : {0}" -f $ChangeRecord)
            Write-Host ("Archived   : {0:yyyy-MM-dd HH:mm} UTC by the signed-in SharePoint admin" -f [DateTime]::UtcNow)
            Write-Host ("Site       : {0} ({1:N1} GB)" -f $site, ($info.StorageUsageCurrent / 1024))
            Write-Host 'Follow it with -Action Status. The tenant storage figure drops once the site is archived.'
            if ($InventoryStorageAccount) {
                & "$PSScriptRoot/sync-archive-inventory.ps1" -TenantName $TenantName -StorageAccount $InventoryStorageAccount `
                    -UseExistingConnection -ExpectedSite $site -ExpectedState Archived
            }
        }
        'Reactivate' {
            Write-Host ''
            Write-Warning 'After the first 7 days a reactivation can take up to 24 hours and may be charged: check the price the admin center shows.'
            if ((Read-Host 'Type the site URL to confirm').Trim().TrimEnd('/') -ne $site) { Stop-Refused 'The site URL didn''t match. Nothing was reactivated.' }
            Set-SPOSiteArchiveState -Identity $site -ArchiveState Active -NoWait -Force
            Write-Section 'For the change record'
            Write-Host ("Change     : {0}" -f $ChangeRecord)
            Write-Host ("Reactivate : {0:yyyy-MM-dd HH:mm} UTC by the signed-in SharePoint admin" -f [DateTime]::UtcNow)
            Write-Host 'Follow it with -Action Status. A reactivated site can''t be archived again for about four months.'
            if ($InventoryStorageAccount) {
                & "$PSScriptRoot/sync-archive-inventory.ps1" -TenantName $TenantName -StorageAccount $InventoryStorageAccount `
                    -UseExistingConnection -ExpectedSite $site -ExpectedState Active
            }
        }
        'Status' { }
    }
    exit 0
}
catch {
    $Host.UI.WriteErrorLine("FAIL: $($_.Exception.Message)")
    exit 2
}
finally {
    try { Disconnect-SPOService } catch { Write-Verbose 'Not connected.' }
}
