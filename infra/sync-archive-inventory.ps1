#Requires -Version 7.2
#Requires -Modules @{ ModuleName = 'Microsoft.Online.SharePoint.PowerShell'; ModuleVersion = '16.0.25221.12000' }

[CmdletBinding()]
param(
    [Parameter(Mandatory)]
    [ValidatePattern('^[a-z0-9][a-z0-9-]*$')]
    [string] $TenantName,

    [Parameter(Mandatory)]
    [ValidatePattern('^[a-z0-9]{3,24}$')]
    [string] $StorageAccount,

    [switch] $UseExistingConnection,
    [switch] $ManagedIdentity,
    [string] $ManagedIdentityClientId,
    [string] $ExpectedSite,
    [ValidateSet('Archived', 'Active')]
    [string] $ExpectedState
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

if ([bool]$ExpectedSite -ne [bool]$ExpectedState) {
    throw 'ExpectedSite and ExpectedState must be supplied together.'
}
if ($UseExistingConnection -and $ManagedIdentity) {
    throw 'UseExistingConnection and ManagedIdentity are mutually exclusive.'
}
if ($ManagedIdentityClientId -and -not $ManagedIdentity) {
    throw 'ManagedIdentityClientId requires ManagedIdentity.'
}

function Invoke-Storage([string[]] $Arguments) {
    $result = & az @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw 'Azure Table Storage operation failed. The scanner will keep the last verified inventory.'
    }
    $result
}

try {
    if (-not $UseExistingConnection) {
        $connection = @{ Url = "https://$TenantName-admin.sharepoint.com" }
        if ($ManagedIdentity) {
            $connection.ManagedIdentity = $true
            $login = @('login', '--identity', '--allow-no-subscriptions', '--output', 'none')
            if ($ManagedIdentityClientId) {
                $connection.ManagedIdentityType = 'UserAssigned'
                $connection.ManagedIdentityClientId = $ManagedIdentityClientId
                $login += @('--client-id', $ManagedIdentityClientId)
            }
            Invoke-Storage $login
        }
        Connect-SPOService @connection
    }

    $expectedUrl = ([string]$ExpectedSite).Trim().TrimEnd('/').ToLowerInvariant()
    $tenantHost = [regex]::Escape("$TenantName.sharepoint.com")
    $endpoint = "https://$StorageAccount.table.core.windows.net/spmarchiveinventory"
    $token = Invoke-Storage @('account', 'get-access-token', '--resource', 'https://storage.azure.com/', '--query', 'accessToken', '-o', 'tsv')
    $headers = @{
        Authorization = "Bearer $token"
        'x-ms-version' = '2020-12-06'
        'x-ms-date' = [DateTime]::UtcNow.ToString('R')
        Accept = 'application/json;odata=minimalmetadata'
    }
    $row = "$endpoint(PartitionKey='archive',RowKey='current')"

    for ($attempt = 0; $attempt -lt 12; $attempt++) {
        $captured = [DateTimeOffset]::UtcNow
        $sites = @{}
        foreach ($status in 'Archived', 'Reactivating') {
            foreach ($site in Get-SPOSite -Limit All -ArchiveStatus $status) {
                $url = $site.Url.Trim().TrimEnd('/').ToLowerInvariant()
                if ($url -notmatch "^https://${tenantHost}(?:/(?:sites|teams)/[^/?#]+)?$") {
                    throw 'The archive inventory contains a site outside the configured SharePoint host.'
                }
                $sites[$url] = "inventory$status"
            }
        }
        $confirmed = switch ($ExpectedState) {
            'Archived' { $sites[$expectedUrl] -eq 'inventoryArchived' }
            'Active' {
                -not $sites.ContainsKey($expectedUrl) -and
                    (Get-SPOSite -Identity $ExpectedSite).ArchiveStatus -eq 'NotArchived'
            }
            default { $true }
        }
        if (-not $confirmed) {
            Start-Sleep -Seconds 5
            continue
        }
        $json = ConvertTo-Json -InputObject $sites -Compress
        if ($json.Length -gt 32000) {
            throw 'The archive inventory exceeds the Azure Table property size limit.'
        }
        $body = @{
            PartitionKey = 'archive'; RowKey = 'current'
            capturedAt = $captured.ToString('o'); sitesJson = $json
        } | ConvertTo-Json -Compress
        $current = Invoke-WebRequest -Uri $row -Headers $headers -SkipHttpErrorCheck
        if ($current.StatusCode -eq 200) {
            $previous = ($current.Content | ConvertFrom-Json).capturedAt
            if ([DateTimeOffset]::Parse($previous) -gt $captured) {
                if (-not $ExpectedState) { return }
                continue
            }
            $headers['If-Match'] = [string]($current.Headers.ETag | Select-Object -First 1)
            $result = Invoke-WebRequest -Method Put -Uri $row -Headers $headers -ContentType 'application/json' -Body $body -SkipHttpErrorCheck
            $headers.Remove('If-Match')
        } elseif ($current.StatusCode -eq 404) {
            $result = Invoke-WebRequest -Method Post -Uri $endpoint -Headers $headers -ContentType 'application/json' -Body $body -SkipHttpErrorCheck
        } else {
            throw "Reading the previous archive inventory failed with HTTP $($current.StatusCode)."
        }
        if ($result.StatusCode -in 201, 204) {
            Write-Host "Published the SharePoint archive inventory ($($sites.Count) sites)."
            return
        }
        if ($result.StatusCode -notin 409, 412) {
            throw "Publishing the archive inventory failed with HTTP $($result.StatusCode)."
        }
    }
    throw 'The expected archive state could not be published. The scheduled inventory sync will retry.'
}
finally {
    if (-not $UseExistingConnection) {
        try { Disconnect-SPOService } catch { Write-Verbose 'Not connected.' }
    }
}
