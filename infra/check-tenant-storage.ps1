#Requires -Version 7.2
#Requires -Modules @{ ModuleName = 'PnP.PowerShell'; ModuleVersion = '2.0.0' }

<#
.SYNOPSIS
    Reads SharePoint's own tenant storage figures (used, quota, largest sites) as the admin center
    shows them, and prints the quota values the scanner needs (decision D7). Changes nothing.

.DESCRIPTION
    Run by a SharePoint Administrator with their own account. The scanner can't read these
    figures itself: the tenant admin API needs the SharePoint Administrator role, or app-only
    Sites.FullControl.All, and the scanner only has read permissions. So an admin runs this:

      - before the pilot, to set SPM_TENANT_QUOTA_BYTES and SPM_TENANT_QUOTA_CONFIRMED
      - during the pilot (item 8), to compare the scanner's SPM_Tenant_CL.UsedBytes with
        SharePoint's total. The gap is storage the scanner can't see (architecture C8).
      - whenever the tenant's storage is bought up or down
      - for check C8: with -AdminCenterUsedTB it shows the storage that is in no site, and with
        -ScannerUsedBytes the sites the scanner didn't count
      - to see the organisation's version limit for new libraries (the version standard is 10)

    Read-only cmdlets only: Get-PnPTenantSite and Get-PnPTenant. OneDrive sites aren't included
    (they don't count toward the tenant's SharePoint storage). Prints site URLs and sizes, no
    owners or user names. Nothing is written to disk.

    PnP.PowerShell needs your own Entra app registration for interactive sign-in (-ClientId). Create one
    once with Register-PnPEntraIDAppForInteractiveLogin -ApplicationName "PnP" -Tenant <tenant>.onmicrosoft.com
    (an admin consents; PnP's documentation lists the permissions it asks for), and pass its client id.

.PARAMETER TenantName
    The tenant's SharePoint name: 'contoso' for contoso.sharepoint.com.

.PARAMETER ClientId
    Client id of the app registration you use with PnP.PowerShell.

.PARAMETER Top
    How many of the largest sites to list. Default 10.

.PARAMETER AdminCenterUsedTB
    Optional, check C8: the tenant's used storage as the SharePoint admin center shows it, in TB. The
    difference from the sum of all sites is storage that belongs to no site the admin API lists.

.PARAMETER ScannerUsedBytes
    Optional, check C8: SPM_Tenant_CL.UsedBytes from the scanner's latest daily run. The difference
    from the sum of all sites is the sites the scanner excluded or couldn't read.

.EXAMPLE
    ./check-tenant-storage.ps1 -TenantName contoso -ClientId 00000000-0000-0000-0000-000000000000

.EXAMPLE
    ./check-tenant-storage.ps1 -TenantName contoso -ClientId 00000000-0000-0000-0000-000000000000 -AdminCenterUsedTB 10.3 -ScannerUsedBytes 11063835287552

.NOTES
    Exit codes: 0 = figures printed. 2 = sign-in or read error.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidatePattern('^[a-z0-9][a-z0-9-]*$')]
    [ValidateScript({ $_ -notmatch '-(my|admin)$' }, ErrorMessage = "Give the tenant name only, without '-my' or '-admin'.")]
    [string] $TenantName,

    [Parameter(Mandatory)]
    [ValidatePattern('^[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$')]
    [string] $ClientId,

    [ValidateRange(1, 100)]
    [int] $Top = 10,

    [ValidateRange(0, 100000)]
    [double] $AdminCenterUsedTB = 0,

    [ValidateRange(0, [long]::MaxValue)]
    [long] $ScannerUsedBytes = 0
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Write-Section([string] $Title) {
    Write-Host ''
    Write-Host "== $Title =="
}

# SharePoint reports storage in MB (binary: 1 MB = 1,048,576 bytes), as the admin center does.
function Format-TB([double] $MB) { '{0:N2} TB' -f ($MB / 1MB) }
function Format-GB([double] $Bytes) { '{0:N1} GB' -f ($Bytes / 1GB) }

try {
    $adminUrl = "https://$TenantName-admin.sharepoint.com"
    $connection = Connect-PnPOnline -Url $adminUrl -ClientId $ClientId -Interactive -ReturnConnection

    $sites = @(Get-PnPTenantSite -Connection $connection)
    $usedMB = [double](($sites | Measure-Object -Property StorageUsageCurrent -Sum).Sum)

    # Get-PnPTenant doesn't return the tenant quota in every module version: then it comes from the admin center.
    $quotaMB = 0
    $tenant = $null
    try {
        $tenant = Get-PnPTenant -Connection $connection
        $property = $tenant.PSObject.Properties['StorageQuota']
        if ($property -and $property.Value) { $quotaMB = [double]$property.Value }
    }
    catch {
        Write-Verbose "Get-PnPTenant failed: $($_.Exception.Message)"
    }

    Write-Section 'Tenant storage (SharePoint, read-only)'
    Write-Host ("Admin site    : {0}" -f $adminUrl)
    Write-Host ("Time (UTC)    : {0:yyyy-MM-dd HH:mm}" -f [DateTime]::UtcNow)
    Write-Host ("Sites         : {0} (OneDrive not included)" -f $sites.Count)
    Write-Host ("Used          : {0}   ({1:F0} bytes)" -f (Format-TB $usedMB), ($usedMB * 1MB))
    if ($quotaMB -gt 0) {
        Write-Host ("Quota         : {0}" -f (Format-TB $quotaMB))
        Write-Host ("Used of quota : {0:N1} %" -f ($usedMB / $quotaMB * 100))
    }
    else {
        Write-Host 'Quota         : not returned by PnP. Read it in SharePoint admin center > Storage.'
    }

    Write-Section "Largest $Top sites"
    $sites | Sort-Object StorageUsageCurrent -Descending | Select-Object -First $Top Url,
        @{ Name = 'GB'; Expression = { [math]::Round($_.StorageUsageCurrent / 1024, 1) } } |
        Format-Table -AutoSize | Out-String -Width 200 | Write-Host

    Write-Section 'Scanner settings (decision D7)'
    if ($quotaMB -gt 0) {
        Write-Host ("SPM_TENANT_QUOTA_BYTES={0:F0}" -f ($quotaMB * 1MB))
        Write-Host ("SPM_TENANT_QUOTA_CONFIRMED={0:yyyy-MM-dd}" -f [DateTime]::UtcNow)
        Write-Host '(Bicep: tenantQuotaBytes and tenantQuotaConfirmed in infra/main.bicepparam)'
    }
    else {
        Write-Host 'Set SPM_TENANT_QUOTA_BYTES from the admin center (TB x 1099511627776) and SPM_TENANT_QUOTA_CONFIRMED to today.'
    }

    Write-Section 'Version limit for new libraries (organisation)'
    $versionNames = 'EnableAutoExpirationVersionTrim', 'MajorVersionLimit', 'ExpireVersionsAfterDays'
    $versionProps = if ($tenant) { @($versionNames | ForEach-Object { $tenant.PSObject.Properties[$_] } | Where-Object { $_ }) } else { @() }
    if ($versionProps.Count -eq $versionNames.Count) {
        $versionProps | ForEach-Object { Write-Host ("{0,-31} : {1}" -f $_.Name, $_.Value) }
        Write-Host 'The scanner checks against manual, 10 major versions, no time limit (SPM_VERSION_STANDARD). It applies to new libraries only.'
    }
    else {
        Write-Host 'Not returned by PnP. With SharePoint Online PowerShell: Get-SPOTenant | Select-Object EnableAutoExpirationVersionTrim, MajorVersionLimit, ExpireVersionsAfterDays'
    }

    $sitesBytes = $usedMB * 1MB
    if ($AdminCenterUsedTB -gt 0 -or $ScannerUsedBytes -gt 0) {
        Write-Section "Storage the scanner can't see (check C8)"
        Write-Host ("All sites (this script)   : {0}" -f (Format-GB $sitesBytes))
        if ($AdminCenterUsedTB -gt 0) {
            $adminBytes = $AdminCenterUsedTB * 1TB
            Write-Host ("Admin center, used        : {0}" -f (Format-GB $adminBytes))
            Write-Host ("In no listed site         : {0}   (for example Loop workspaces and other SharePoint Embedded containers)" -f (Format-GB ($adminBytes - $sitesBytes)))
        }
        if ($ScannerUsedBytes -gt 0) {
            Write-Host ("Scanner (SPM_Tenant_CL)   : {0}" -f (Format-GB $ScannerUsedBytes))
            Write-Host ("Sites the scanner missed  : {0}   (excluded sites, and sites it couldn't read: SitesNotRead)" -f (Format-GB ($sitesBytes - $ScannerUsedBytes)))
        }
        Write-Host 'The admin center rounds to 0.01 TB (about 10 GB), so differences below that mean nothing.'
    }

    Write-Section 'Compare with the scanner (pilot item 8)'
    Write-Host 'In Log Analytics, after the next daily run:'
    Write-Host '  SPM_Tenant_CL | top 1 by TimeGenerated | project UsedBytes, SitesRead, SitesNotRead, SitesExcluded, IsComplete'
    Write-Host ("UsedBytes should be close to {0:F0} when IsComplete is true. The difference is storage the scanner" -f ($usedMB * 1MB))
    Write-Host "can't see (architecture C8): sites missing from getAllSites, and excluded sites."
    exit 0
}
catch {
    $Host.UI.WriteErrorLine("FAIL: $($_.Exception.Message)")
    exit 2
}
