#Requires -Version 7.2
#Requires -Modules @{ ModuleName = 'Microsoft.Online.SharePoint.PowerShell'; ModuleVersion = '16.0.25221.12000' }

<#
.SYNOPSIS
    Trims old file versions in one SharePoint site or library to a count limit (default: keep 10
    major versions, the scanner's default standard). Run by a SharePoint Administrator with their own account.

.DESCRIPTION
    SharePoint Manager finds the libraries whose old versions take the space (check C3, the site
    page's "Plan a trim"). It can't trim them itself: trimming needs the SharePoint Administrator
    role and runs only in SharePoint Online PowerShell, and the scanner and dashboard have no such
    rights (architecture section 16.6). So an admin runs this script, after a change record is
    approved and a second admin has reviewed the plan (four-eyes).

    ⚠ Trimmed versions are deleted PERMANENTLY. They bypass the recycle bin and can't be restored,
    unless a backup (for example Microsoft 365 Backup) holds them. Current files are never touched.
    Versions under a retention policy, eDiscovery hold or record label are kept: SharePoint gives
    them an expiry date instead.

    Actions:
      Preview   (default) Shows the plan, the site's lock state and the library's version policy,
                and runs the trim cmdlet with -WhatIf. Changes nothing.
      Report    Starts SharePoint's version storage report for the site or library. It writes a
                CSV to -ReportUrl inside the same site collection (a file is created, nothing is
                deleted). Use it to see what the trim would remove before running it.
      ReportProgress  Shows whether the report is ready.
      Run       Queues the trim job. Needs -ChangeRecord and a typed confirmation of the site URL
                (and the library name). The job runs in the background, often for days.
      Progress  Shows the trim job's progress.
      Stop      Stops a queued or running trim job. Versions already deleted stay deleted.

.PARAMETER TenantName
    The tenant's SharePoint name: 'contoso' for contoso.sharepoint.com.

.PARAMETER SiteUrl
    The site collection, e.g. https://contoso.sharepoint.com/sites/media. Never a OneDrive site.

.PARAMETER Library
    The library's display name. Leave out to trim every library in the site.

.PARAMETER MajorVersionLimit
    Major versions to keep per file. Default 10, the version standard the scanner checks by default (SPM_VERSION_STANDARD).

.PARAMETER MajorWithMinorVersionsLimit
    For how many of the newest major versions the minor (draft) versions are kept. Default: the
    same as -MajorVersionLimit. Can't be more than -MajorVersionLimit.

.PARAMETER ReportUrl
    For Report and ReportProgress: where the CSV goes, a file URL in the same site collection,
    e.g. https://contoso.sharepoint.com/sites/media/Shared Documents/version-report.csv.

.PARAMETER ChangeRecord
    For Run: the approved change record's id. Printed in the record block for the change record.

.EXAMPLE
    ./trim-versions.ps1 -TenantName contoso -SiteUrl https://contoso.sharepoint.com/sites/media -Library 'Raw footage'
    Preview: the plan and a -WhatIf run. Changes nothing.

.EXAMPLE
    ./trim-versions.ps1 -TenantName contoso -SiteUrl https://contoso.sharepoint.com/sites/media -Library 'Raw footage' -Action Run -ChangeRecord CHG0012345
    Queues the trim after a typed confirmation.

.NOTES
    Exit codes: 0 = done (or previewed). 1 = refused or not confirmed. 2 = sign-in or runtime error.
    Microsoft documents the SharePoint Online Management Shell for Windows.
    Source: https://learn.microsoft.com/sharepoint/trim-versions (checked 2026-10-27).
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidatePattern('^[a-z0-9][a-z0-9-]*$')]
    [ValidateScript({ $_ -notmatch '-(my|admin)$' }, ErrorMessage = "Give the tenant name only, without '-my' or '-admin'.")]
    [string] $TenantName,

    [Parameter(Mandatory)]
    [string] $SiteUrl,

    [string] $Library,

    [ValidateSet('Preview', 'Report', 'ReportProgress', 'Run', 'Progress', 'Stop')]
    [string] $Action = 'Preview',

    [ValidateRange(1, 50000)]
    [int] $MajorVersionLimit = 10,

    [ValidateRange(0, 50000)]
    [int] $MajorWithMinorVersionsLimit = -1,

    [string] $ReportUrl,

    [ValidatePattern('^[A-Za-z0-9][A-Za-z0-9._/-]{2,63}$')]
    [string] $ChangeRecord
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

# --- Check the input before signing in -----------------------------------------------------------
$tenantHost = "$TenantName.sharepoint.com"
$site = $SiteUrl.Trim().TrimEnd('/')
if ($site -notmatch "^https://$([regex]::Escape($tenantHost))(/(sites|teams)/[^/?#]+)?$") {
    Stop-Refused "SiteUrl must be a site collection on $tenantHost, like https://$tenantHost/sites/<name> (no OneDrive, no page or library link)."
}
if ($MajorWithMinorVersionsLimit -lt 0) { $MajorWithMinorVersionsLimit = $MajorVersionLimit }
if ($MajorWithMinorVersionsLimit -gt $MajorVersionLimit) {
    Stop-Refused '-MajorWithMinorVersionsLimit can''t be more than -MajorVersionLimit.'
}
if ($Action -in 'Report', 'ReportProgress') {
    if (-not $ReportUrl -or -not $ReportUrl.StartsWith("$site/", [StringComparison]::OrdinalIgnoreCase)) {
        Stop-Refused "-ReportUrl must be a file URL inside $site."
    }
}
if ($Action -eq 'Run' -and -not $ChangeRecord) {
    Stop-Refused 'Run needs -ChangeRecord: the id of the approved change record for this trim.'
}
$scope = if ($Library) { "library '$Library' in $site" } else { "every library in $site" }
$rule = "keep $MajorVersionLimit major versions per file, with minor versions for the newest $MajorWithMinorVersionsLimit"

try {
    $adminUrl = "https://$TenantName-admin.sharepoint.com"
    Connect-SPOService -Url $adminUrl

    Write-Section 'Version trim'
    Write-Host ("Action     : {0}" -f $Action)
    Write-Host ("Scope      : {0}" -f $scope)
    Write-Host ("Rule       : {0}" -f $rule)
    Write-Host ("Time (UTC) : {0:yyyy-MM-dd HH:mm:ss}" -f [DateTime]::UtcNow)
    # Four-eyes: the reviewer compares this hash with the reviewed commit (Get-FileHash or shasum -a 256).
    Write-Host ("Script     : {0}" -f $PSCommandPath)
    Write-Host ("SHA-256    : {0}" -f (Get-FileHash -Algorithm SHA256 -LiteralPath $PSCommandPath).Hash)

    $target = if ($Library) { @{ Site = $site; List = $Library } } else { @{ Identity = $site } }
    $limits = @{ MajorVersionLimit = $MajorVersionLimit; MajorWithMinorVersionsLimit = $MajorWithMinorVersionsLimit }

    switch ($Action) {
        'Preview' {
            $info = Get-SPOSite -Identity $site
            Write-Host ("Site lock  : {0}" -f $info.LockState)
            if ($info.LockState -ne 'Unlock') { Write-Warning 'The site is locked or read-only: trimming is suspended there until it is unlocked.' }
            if ($Library) {
                Write-Section "Version policy of '$Library' now"
                Get-SPOListVersionPolicy -Site $site -List $Library | Format-List | Out-String -Width 200 | Write-Host
            }
            Write-Section 'What the trim would do (-WhatIf)'
            if ($Library) { New-SPOListFileVersionBatchDeleteJob @target @limits -WhatIf }
            else { New-SPOSiteFileVersionBatchDeleteJob @target @limits -WhatIf }
            Write-Section 'Next'
            Write-Host 'To see what would be removed per file, start the report:   -Action Report -ReportUrl <file URL in the site>'
            Write-Host 'To trim, after the change record is approved:              -Action Run -ChangeRecord <id>'
        }
        'Report' {
            if ($Library) { New-SPOListFileVersionExpirationReportJob -Site $site -List $Library -ReportUrl $ReportUrl }
            else { New-SPOSiteFileVersionExpirationReportJob -Identity $site -ReportUrl $ReportUrl }
            Write-Host "Report started. It can take hours or days. Check it with -Action ReportProgress -ReportUrl '$ReportUrl'."
        }
        'ReportProgress' {
            if ($Library) { Get-SPOListFileVersionExpirationReportJobProgress -Site $site -List $Library -ReportUrl $ReportUrl | Format-List | Out-String | Write-Host }
            else { Get-SPOSiteFileVersionExpirationReportJobProgress -Identity $site -ReportUrl $ReportUrl | Format-List | Out-String | Write-Host }
        }
        'Run' {
            Write-Host ''
            Write-Warning "This PERMANENTLY deletes old versions in $scope ($rule). They can't be restored from the recycle bin."
            if ((Read-Host 'Type the site URL to confirm').Trim().TrimEnd('/') -ne $site) { Stop-Refused 'The site URL didn''t match. Nothing was queued.' }
            if ($Library -and (Read-Host 'Type the library name to confirm').Trim() -ne $Library) { Stop-Refused 'The library name didn''t match. Nothing was queued.' }
            if ($Library) { New-SPOListFileVersionBatchDeleteJob @target @limits -Confirm:$false }
            else { New-SPOSiteFileVersionBatchDeleteJob @target @limits -Confirm:$false }
            Write-Section 'For the change record'
            Write-Host ("Change     : {0}" -f $ChangeRecord)
            Write-Host ("Queued     : {0:yyyy-MM-dd HH:mm} UTC by the signed-in SharePoint admin" -f [DateTime]::UtcNow)
            Write-Host ("Scope      : {0}" -f $scope)
            Write-Host ("Rule       : {0}" -f $rule)
            Write-Host 'Follow it with -Action Progress. Storage drops as the job deletes versions; large sites take days.'
        }
        'Progress' {
            if ($Library) { Get-SPOListFileVersionBatchDeleteJobProgress @target | Format-List | Out-String | Write-Host }
            else { Get-SPOSiteFileVersionBatchDeleteJobProgress @target | Format-List | Out-String | Write-Host }
        }
        'Stop' {
            if ($Library) { Remove-SPOListFileVersionBatchDeleteJob @target }
            else { Remove-SPOSiteFileVersionBatchDeleteJob @target }
            Write-Host 'Stop requested. Versions already deleted stay deleted.'
        }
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
