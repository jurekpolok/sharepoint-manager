#Requires -Version 7.2
#Requires -Modules @{ ModuleName = 'Microsoft.Graph.Authentication'; ModuleVersion = '2.0.0' }
#Requires -Modules @{ ModuleName = 'Microsoft.Graph.Applications'; ModuleVersion = '2.0.0' }

<#
.SYNOPSIS
    Grants the SharePoint Manager scanner identity its two approved read-only application
    permissions, then verifies that nothing else is assigned (four-eyes output).

.DESCRIPTION
    Run by a Privileged Role Administrator (or Global Administrator) with PowerShell 7 and the
    Microsoft Graph PowerShell SDK. A second administrator reviews this script before the run
    and the verification table after it (risk R8).

    Approved application permissions, and nothing else:
      Microsoft Graph                 Sites.Read.All
      Office 365 SharePoint Online    Sites.Read.All
    (GroupMember.Read.All was approved before the scanner stopped counting site owners. If an
    identity still has it, the check below reports it as unapproved: remove that one assignment.)

    For each permission the script looks up the app role by its Value on the resource service
    principal, checks that it is an application permission (AllowedMemberTypes contains
    'Application') and that its id matches the id pinned below, and grants it unless it is
    already assigned. It then lists every app-role assignment of the identity and exits non-zero
    if any role outside the approved list is present, or if an approved role is missing.

    No secrets. Interactive delegated sign-in with AppRoleAssignment.ReadWrite.All and
    Application.Read.All (only Application.Read.All with -WhatIf). The token is kept for this
    process only and the session is disconnected at the end.

.PARAMETER PrincipalId
    Object (principal) id of the user-assigned managed identity id-spm-scanner: the
    'uamiPrincipalId' output of infra/main.bicep. Not the client id.

.PARAMETER ExpectedDisplayName
    Display name the identity must have. Default 'id-spm-scanner'. Pass '' to skip this check.

.PARAMETER TenantId
    Entra tenant id or primary domain to sign in to. Optional.

.EXAMPLE
    ./grant-permissions.ps1 -PrincipalId 00000000-0000-0000-0000-000000000000 -WhatIf
    Preview: shows the role ids and what would be granted. Changes nothing.

.EXAMPLE
    ./grant-permissions.ps1 -PrincipalId 00000000-0000-0000-0000-000000000000 -TenantId contoso.onmicrosoft.com
    Grants, asking for confirmation per permission, then verifies.

.NOTES
    Exit codes: 0 = verified. 1 = verification failed (role outside the approved list present,
    or an approved role missing). 2 = precondition or runtime error (wrong identity, role lookup
    mismatch, sign-in failure).
#>
[CmdletBinding(SupportsShouldProcess, ConfirmImpact = 'High')]
param(
    [Parameter(Mandatory)]
    [ValidatePattern('^[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$')]
    [string] $PrincipalId,

    [AllowEmptyString()]
    [string] $ExpectedDisplayName = 'id-spm-scanner',

    [string] $TenantId
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# --- Approved list. Change only through a reviewed change request (R8). ---------------------
# PinnedId: the app role id the reviewer expects. The Microsoft Graph ids are from the Graph
# permissions reference. The script fails if the id found by Value differs from the pinned id.
$ApprovedRoles = @(
    [pscustomobject]@{ ResourceAppId = '00000003-0000-0000-c000-000000000000'; ResourceName = 'Microsoft Graph';              Value = 'Sites.Read.All';       PinnedId = '332a536c-c7ef-4017-ab91-336970924f0d' }
    [pscustomobject]@{ ResourceAppId = '00000003-0000-0ff1-ce00-000000000000'; ResourceName = 'Office 365 SharePoint Online'; Value = 'Sites.Read.All';       PinnedId = 'd13f72ca-a275-4b96-b789-48ebcc4da984' }
)
$DefaultAccessRoleId = '00000000-0000-0000-0000-000000000000'

function Write-Section([string] $Title) {
    Write-Host ''
    Write-Host "== $Title =="
}

function Write-Fail([string] $Message) {
    $Host.UI.WriteErrorLine("FAIL: $Message")
}

function Get-ResourceServicePrincipal([string] $AppId) {
    $found = @(Get-MgServicePrincipal -Filter "appId eq '$AppId'" -Property 'id,appId,displayName,appRoles' -All)
    if ($found.Count -ne 1) {
        throw "Expected exactly one service principal with appId $AppId in this tenant, found $($found.Count)."
    }
    $found[0]
}

function Resolve-ApprovedRoles {
    $spByAppId = @{}
    foreach ($approved in $ApprovedRoles) {
        if (-not $spByAppId.ContainsKey($approved.ResourceAppId)) {
            $spByAppId[$approved.ResourceAppId] = Get-ResourceServicePrincipal $approved.ResourceAppId
        }
        $resourceSp = $spByAppId[$approved.ResourceAppId]
        $roles = @($resourceSp.AppRoles | Where-Object { $_.Value -ceq $approved.Value })
        if ($roles.Count -ne 1) {
            throw "Expected one app role '$($approved.Value)' on $($approved.ResourceName), found $($roles.Count)."
        }
        $role = $roles[0]
        if (@($role.AllowedMemberTypes) -notcontains 'Application') {
            throw "$($approved.ResourceName) / $($approved.Value) is not an application permission (AllowedMemberTypes: $(@($role.AllowedMemberTypes) -join ', '))."
        }
        if (-not $role.IsEnabled) {
            throw "$($approved.ResourceName) / $($approved.Value) is disabled on the resource service principal."
        }
        if ($role.Id -ne $approved.PinnedId) {
            throw "$($approved.ResourceName) / $($approved.Value) has app role id $($role.Id), but the pinned id is $($approved.PinnedId). Stop and have the reviewer confirm the id before changing the script."
        }
        [pscustomobject]@{
            Resource           = $approved.ResourceName
            ResourceAppId      = $approved.ResourceAppId
            ResourceSpId       = $resourceSp.Id
            Permission         = $approved.Value
            AppRoleId          = $role.Id
            AllowedMemberTypes = (@($role.AllowedMemberTypes) -join ',')
        }
    }
}

function Get-AssignmentReport([string] $IdentityId, [object[]] $Resolved) {
    $assignments = @(Get-MgServicePrincipalAppRoleAssignment -ServicePrincipalId $IdentityId -All)
    $spById = @{}
    foreach ($assignment in $assignments) {
        $resourceId = $assignment.ResourceId
        if (-not $spById.ContainsKey($resourceId)) {
            $spById[$resourceId] = Get-MgServicePrincipal -ServicePrincipalId $resourceId -Property 'id,appId,displayName,appRoles'
        }
        $resourceSp = $spById[$resourceId]
        $match = @($resourceSp.AppRoles | Where-Object { $_.Id -eq $assignment.AppRoleId })
        $permission = if ($match.Count -gt 0) { $match[0].Value }
                      elseif ($assignment.AppRoleId -eq $DefaultAccessRoleId) { '(default access)' }
                      else { '(unknown app role)' }
        $isApproved = @($Resolved | Where-Object {
                $_.ResourceSpId -eq $resourceId -and $_.AppRoleId -eq $assignment.AppRoleId
            }).Count -gt 0
        [pscustomobject]@{
            Resource      = $resourceSp.DisplayName
            ResourceAppId = $resourceSp.AppId
            Permission    = $permission
            AppRoleId     = $assignment.AppRoleId
            AssignmentId  = $assignment.Id
            CreatedUtc    = if ($assignment.CreatedDateTime) { ([datetime]$assignment.CreatedDateTime).ToUniversalTime().ToString('yyyy-MM-dd HH:mm') } else { '' }
            Approved      = $isApproved
        }
    }
}

$exitCode = 0
$connected = $false
try {
    # --- Sign in with the minimum scopes ------------------------------------------------------
    $scopes = if ($WhatIfPreference) { @('Application.Read.All') }
              else { @('AppRoleAssignment.ReadWrite.All', 'Application.Read.All') }
    $connectArgs = @{ Scopes = $scopes; NoWelcome = $true; ContextScope = 'Process' }
    if ($TenantId) { $connectArgs.TenantId = $TenantId }
    Connect-MgGraph @connectArgs
    $connected = $true

    $context = Get-MgContext
    foreach ($scope in $scopes) {
        if (@($context.Scopes) -notcontains $scope) {
            throw "The Graph session is missing the scope '$scope'."
        }
    }

    Write-Section 'Run'
    Write-Host ("Mode       : {0}" -f ($(if ($WhatIfPreference) { 'WhatIf (no changes)' } else { 'Grant' })))
    Write-Host ("Tenant     : {0}" -f $context.TenantId)
    Write-Host ("Signed in  : {0}" -f $context.Account)
    Write-Host ("Time (UTC) : {0:yyyy-MM-dd HH:mm:ss}" -f [DateTime]::UtcNow)
    # Four-eyes: the reviewer compares this hash with the reviewed commit (git hash-object is not the same; use Get-FileHash or shasum -a 256).
    Write-Host ("Script     : {0}" -f $PSCommandPath)
    Write-Host ("SHA-256    : {0}" -f (Get-FileHash -Algorithm SHA256 -LiteralPath $PSCommandPath).Hash)

    # --- Check the identity -------------------------------------------------------------------
    $identity = Get-MgServicePrincipal -ServicePrincipalId $PrincipalId -Property 'id,appId,displayName,servicePrincipalType,alternativeNames'
    Write-Section 'Identity'
    Write-Host ("Display name : {0}" -f $identity.DisplayName)
    Write-Host ("Object id    : {0}" -f $identity.Id)
    Write-Host ("Client id    : {0}" -f $identity.AppId)
    Write-Host ("Type         : {0}" -f $identity.ServicePrincipalType)
    foreach ($name in @($identity.AlternativeNames)) { Write-Host ("Alt name     : {0}" -f $name) }

    if ($identity.ServicePrincipalType -ne 'ManagedIdentity') {
        throw "Principal $PrincipalId is a '$($identity.ServicePrincipalType)' service principal, not a managed identity."
    }
    if ($ExpectedDisplayName -and $identity.DisplayName -cne $ExpectedDisplayName) {
        throw "Principal $PrincipalId is named '$($identity.DisplayName)', expected '$ExpectedDisplayName'."
    }

    # --- Resolve the approved app roles -------------------------------------------------------
    $resolved = @(Resolve-ApprovedRoles)
    Write-Section 'Approved application permissions (reviewer: check these ids)'
    $resolved | Format-Table Resource, ResourceAppId, Permission, AppRoleId, AllowedMemberTypes -AutoSize | Out-String -Width 220 | Write-Host

    # --- Grant what is missing ----------------------------------------------------------------
    Write-Section 'Grant'
    $before = @(Get-MgServicePrincipalAppRoleAssignment -ServicePrincipalId $PrincipalId -All)
    foreach ($role in $resolved) {
        $label = "$($role.Resource) / $($role.Permission) [$($role.AppRoleId)]"
        $existing = @($before | Where-Object { $_.ResourceId -eq $role.ResourceSpId -and $_.AppRoleId -eq $role.AppRoleId })
        if ($existing.Count -gt 0) {
            Write-Host "skip     $label (already assigned)"
            continue
        }
        if ($PSCmdlet.ShouldProcess("$($identity.DisplayName) ($PrincipalId)", "Grant application permission $label")) {
            $body = @{
                principalId = $PrincipalId
                resourceId  = $role.ResourceSpId
                appRoleId   = $role.AppRoleId
            }
            $null = New-MgServicePrincipalAppRoleAssignment -ServicePrincipalId $PrincipalId -BodyParameter $body -Confirm:$false
            Write-Host "granted  $label"
        }
        elseif ($WhatIfPreference) {
            Write-Host "would grant $label"
        }
        else {
            Write-Host "declined $label"
        }
    }

    # --- Verify: list everything, compare with the approved list ------------------------------
    $attempts = if ($WhatIfPreference) { 1 } else { 6 }
    for ($i = 1; $i -le $attempts; $i++) {
        $report = @(Get-AssignmentReport -IdentityId $PrincipalId -Resolved $resolved)
        $missing = @($resolved | Where-Object {
                $wanted = $_
                @($report | Where-Object { $_.Approved -and $_.AppRoleId -eq $wanted.AppRoleId -and $_.ResourceAppId -eq $wanted.ResourceAppId }).Count -eq 0
            })
        if ($missing.Count -eq 0 -or $i -eq $attempts) { break }
        Start-Sleep -Seconds 10   # new assignments can take a moment to show up
    }

    Write-Section 'Verification: all app-role assignments of the identity (four-eyes)'
    if ($report.Count -eq 0) {
        Write-Host '(none)'
    }
    else {
        $report | Sort-Object Resource, Permission |
            Format-Table Resource, Permission, AppRoleId, Approved, CreatedUtc, AssignmentId -AutoSize |
            Out-String -Width 220 | Write-Host
    }

    $unapproved = @($report | Where-Object { -not $_.Approved })
    if ($unapproved.Count -gt 0) {
        foreach ($u in $unapproved) {
            Write-Fail "Not approved: $($u.Resource) / $($u.Permission) [$($u.AppRoleId)], assignment $($u.AssignmentId). Investigate and remove it (revoke-permissions.ps1 -RemoveUnapproved)."
        }
        $exitCode = 1
    }
    if ($missing.Count -gt 0) {
        foreach ($m in $missing) {
            if ($WhatIfPreference) { Write-Host "would be granted: $($m.Resource) / $($m.Permission)" }
            else { Write-Fail "Missing approved permission: $($m.Resource) / $($m.Permission) [$($m.AppRoleId)]." }
        }
        if (-not $WhatIfPreference) { $exitCode = 1 }
    }

    Write-Host ''
    if ($exitCode -eq 0 -and -not $WhatIfPreference) {
        Write-Host "VERIFIED: $($identity.DisplayName) has exactly the $($resolved.Count) approved application permissions and no others."
        Write-Host 'Reviewer: compare the table above with docs/architecture.md section 8.1 (P1-P3) and sign the change record.'
    }
    elseif ($exitCode -eq 0) {
        Write-Host 'WhatIf finished. No changes were made.'
    }
}
catch {
    Write-Fail $_.Exception.Message
    $exitCode = 2
}
finally {
    if ($connected) { $null = Disconnect-MgGraph -ErrorAction SilentlyContinue }
}
exit $exitCode
