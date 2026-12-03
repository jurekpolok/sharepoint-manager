#Requires -Version 7.2
#Requires -Modules @{ ModuleName = 'Microsoft.Graph.Authentication'; ModuleVersion = '2.0.0' }
#Requires -Modules @{ ModuleName = 'Microsoft.Graph.Applications'; ModuleVersion = '2.0.0' }

<#
.SYNOPSIS
    Removes the SharePoint Manager scanner identity's application permissions and verifies that
    none remain.

.DESCRIPTION
    Counterpart of grant-permissions.ps1. Run by a Privileged Role Administrator (or Global
    Administrator) for rollback, teardown, or an incident.

    Removes the assignments of the approved app roles:
      Microsoft Graph                 Sites.Read.All, GroupMember.Read.All (granted only to
                                      identities set up before owners were dropped)
      Office 365 SharePoint Online    Sites.Read.All
    With -RemoveUnapproved it also removes every other app-role assignment of the identity
    (use this when grant-permissions.ps1 reported an unapproved role).

    Afterwards it lists every app-role assignment of the identity and exits non-zero if any
    remain. Removing a permission doesn't revoke tokens already issued to the identity, so in an
    incident also stop the Function App (see docs/deployment.md).

    No secrets. Interactive delegated sign-in with AppRoleAssignment.ReadWrite.All and
    Application.Read.All (only Application.Read.All with -WhatIf).

.PARAMETER PrincipalId
    Object (principal) id of the user-assigned managed identity id-spm-scanner: the
    'uamiPrincipalId' output of infra/main.bicep.

.PARAMETER ExpectedDisplayName
    Display name the identity must have. Default 'id-spm-scanner'. Pass '' to skip this check.

.PARAMETER TenantId
    Entra tenant id or primary domain to sign in to. Optional.

.PARAMETER RemoveUnapproved
    Also remove app-role assignments that are not on the approved list.

.EXAMPLE
    ./revoke-permissions.ps1 -PrincipalId 00000000-0000-0000-0000-000000000000 -WhatIf

.EXAMPLE
    ./revoke-permissions.ps1 -PrincipalId 00000000-0000-0000-0000-000000000000 -RemoveUnapproved

.NOTES
    Exit codes: 0 = no app-role assignments remain (or WhatIf preview). 1 = assignments remain.
    2 = precondition or runtime error.
#>
[CmdletBinding(SupportsShouldProcess, ConfirmImpact = 'High')]
param(
    [Parameter(Mandatory)]
    [ValidatePattern('^[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$')]
    [string] $PrincipalId,

    [AllowEmptyString()]
    [string] $ExpectedDisplayName = 'id-spm-scanner',

    [string] $TenantId,

    [switch] $RemoveUnapproved
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# --- Approved list: keep identical to grant-permissions.ps1. --------------------------------
$ApprovedRoles = @(
    [pscustomobject]@{ ResourceAppId = '00000003-0000-0000-c000-000000000000'; ResourceName = 'Microsoft Graph';              Value = 'Sites.Read.All';       PinnedId = '332a536c-c7ef-4017-ab91-336970924f0d' }
    [pscustomobject]@{ ResourceAppId = '00000003-0000-0000-c000-000000000000'; ResourceName = 'Microsoft Graph';              Value = 'GroupMember.Read.All'; PinnedId = '98830695-27a2-44f7-8c18-0c3ebc9698f6' }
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

# Removal is the safe direction: resolve by Value and only warn if the id differs from the pin.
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
        if ($role.Id -ne $approved.PinnedId) {
            Write-Warning "$($approved.ResourceName) / $($approved.Value) has app role id $($role.Id), pinned id is $($approved.PinnedId)."
        }
        [pscustomobject]@{
            Resource      = $approved.ResourceName
            ResourceAppId = $approved.ResourceAppId
            ResourceSpId  = $resourceSp.Id
            Permission    = $approved.Value
            AppRoleId     = $role.Id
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

function Write-Report([object[]] $Rows) {
    if ($Rows.Count -eq 0) {
        Write-Host '(none)'
        return
    }
    $Rows | Sort-Object Resource, Permission |
        Format-Table Resource, Permission, AppRoleId, Approved, CreatedUtc, AssignmentId -AutoSize |
        Out-String -Width 220 | Write-Host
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
    Write-Host ("Mode       : {0}" -f ($(if ($WhatIfPreference) { 'WhatIf (no changes)' } else { 'Revoke' })))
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
    Write-Host ("Type         : {0}" -f $identity.ServicePrincipalType)
    foreach ($name in @($identity.AlternativeNames)) { Write-Host ("Alt name     : {0}" -f $name) }

    if ($identity.ServicePrincipalType -ne 'ManagedIdentity') {
        throw "Principal $PrincipalId is a '$($identity.ServicePrincipalType)' service principal, not a managed identity."
    }
    if ($ExpectedDisplayName -and $identity.DisplayName -cne $ExpectedDisplayName) {
        throw "Principal $PrincipalId is named '$($identity.DisplayName)', expected '$ExpectedDisplayName'."
    }

    # --- Current state --------------------------------------------------------------------------
    $resolved = @(Resolve-ApprovedRoles)
    $report = @(Get-AssignmentReport -IdentityId $PrincipalId -Resolved $resolved)
    Write-Section 'Current app-role assignments'
    Write-Report $report

    # --- Remove ---------------------------------------------------------------------------------
    Write-Section 'Revoke'
    $targets = @($report | Where-Object { $_.Approved -or $RemoveUnapproved })
    if ($targets.Count -eq 0) { Write-Host 'Nothing to remove.' }
    foreach ($t in $targets) {
        $label = "$($t.Resource) / $($t.Permission) [$($t.AppRoleId)], assignment $($t.AssignmentId)"
        if ($PSCmdlet.ShouldProcess("$($identity.DisplayName) ($PrincipalId)", "Remove application permission $label")) {
            Remove-MgServicePrincipalAppRoleAssignment -ServicePrincipalId $PrincipalId -AppRoleAssignmentId $t.AssignmentId -Confirm:$false
            Write-Host "removed  $label"
        }
        elseif ($WhatIfPreference) {
            Write-Host "would remove $label"
        }
        else {
            Write-Host "declined $label"
        }
    }

    if ($WhatIfPreference) {
        Write-Host ''
        Write-Host 'WhatIf finished. No changes were made.'
    }
    else {
        # --- Verify: nothing may remain --------------------------------------------------------
        for ($i = 1; $i -le 6; $i++) {
            $remaining = @(Get-AssignmentReport -IdentityId $PrincipalId -Resolved $resolved)
            if ($remaining.Count -eq 0 -or $i -eq 6) { break }
            Start-Sleep -Seconds 10   # removals can take a moment to show up
        }
        Write-Section 'Verification: app-role assignments remaining (four-eyes)'
        Write-Report $remaining
        if ($remaining.Count -gt 0) {
            foreach ($r in $remaining) {
                $hint = if ($r.Approved) { 'removal did not take effect, run again' } else { 'not on the approved list, rerun with -RemoveUnapproved after investigating' }
                Write-Fail "Still assigned: $($r.Resource) / $($r.Permission) [$($r.AppRoleId)] ($hint)."
            }
            $exitCode = 1
        }
        else {
            Write-Host ''
            Write-Host "VERIFIED: $($identity.DisplayName) has no app-role assignments."
            Write-Host 'Tokens already issued stay valid until they expire. In an incident, also stop the Function App.'
        }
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
