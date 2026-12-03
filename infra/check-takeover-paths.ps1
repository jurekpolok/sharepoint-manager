#Requires -Version 7.2

<#
.SYNOPSIS
    Lists everyone who could take over the scanner's identity at a scope (pre-consent condition 7).
    Changes nothing.

.DESCRIPTION
    Reads every role assignment at the scope, inherited ones included, and the permissions of each
    assigned role, built-in or custom. A holder is listed when the role grants any of these:

      assign roles        Microsoft.Authorization/roleAssignments/write
      define roles        Microsoft.Authorization/roleDefinitions/write
      federated creds     .../userAssignedIdentities/federatedIdentityCredentials/write
      attach identity     .../userAssignedIdentities/assign/action
      change the app      Microsoft.Web/sites/write or Microsoft.Web/sites/config/write
      storage keys        Microsoft.Storage/storageAccounts/listKeys/action
      write code package  .../storageAccounts/blobServices/containers/blobs/write (data action)

    Matching role names misses custom roles; this reads what each role allows, with wildcards and
    NotActions applied. An assignment with a condition is marked for review: the script can't
    judge a condition, and a condition that only excludes the privileged roles still leaves the
    others open.

    Uses the Azure CLI (az login first). Prints role, holder name and type, scope and powers to the
    terminal; nothing is written to disk. Eligible PIM roles aren't listed, only active ones.

.PARAMETER Scope
    The scope to check. Before step 2, the subscription you will deploy to
    ('/subscriptions/<id>'); after it, also the identity (az identity show ... --query id).

.EXAMPLE
    ./check-takeover-paths.ps1 -Scope "/subscriptions/$(az account show --query id -o tsv)"
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)] [string] $Scope
)

$ErrorActionPreference = 'Stop'

$powers = [ordered]@{
    'assign roles'       = @{ action = 'Microsoft.Authorization/roleAssignments/write' }
    'define roles'       = @{ action = 'Microsoft.Authorization/roleDefinitions/write' }
    'federated creds'    = @{ action = 'Microsoft.ManagedIdentity/userAssignedIdentities/federatedIdentityCredentials/write' }
    'attach identity'    = @{ action = 'Microsoft.ManagedIdentity/userAssignedIdentities/assign/action' }
    'change the app'     = @{ action = 'Microsoft.Web/sites/write', 'Microsoft.Web/sites/config/write' }
    'storage keys'       = @{ action = 'Microsoft.Storage/storageAccounts/listKeys/action' }
    'write code package' = @{ data = 'Microsoft.Storage/storageAccounts/blobServices/containers/blobs/write' }
}

function Invoke-Az {
    $out = az @args --only-show-errors -o json
    if ($LASTEXITCODE) { throw "az $($args -join ' ') failed" }
    $out | ConvertFrom-Json
}

# True when a permission block grants the operation: some pattern matches it and no exclusion does.
# -like is case-insensitive and treats * as a wildcard, as Azure does. Azure also lets '/*/' match a
# single '/': Managed Identity Operator's '.../userAssignedIdentities/*/assign/action' grants
# '.../userAssignedIdentities/assign/action'.
function Test-Match([string] $operation, [string] $pattern) {
    ($operation -like $pattern) -or ($operation -like ($pattern -replace '/\*/', '/'))
}
function Test-Grant($allowed, $excluded, [string] $operation) {
    ($allowed | Where-Object { Test-Match $operation $_ }) -and -not ($excluded | Where-Object { Test-Match $operation $_ })
}

# For apps the CLI gives the app id as the name; their display name is what people recognise.
$names = @{}
function Get-HolderName($a) {
    if ($a.principalType -ne 'ServicePrincipal') { return $a.principalName }
    if (-not $names.ContainsKey($a.principalId)) {
        $shown = az ad sp show --id $a.principalId --query displayName -o tsv --only-show-errors 2>$null
        $names[$a.principalId] = if ($LASTEXITCODE -or -not $shown) { $a.principalName } else { $shown }
    }
    $names[$a.principalId]
}

$assignments = Invoke-Az role assignment list --scope $Scope --include-inherited
$definitions = @{}
$rows = foreach ($a in $assignments) {
    if (-not $definitions.ContainsKey($a.roleDefinitionId)) {
        $definitions[$a.roleDefinitionId] = Invoke-Az rest --method get --url "https://management.azure.com$($a.roleDefinitionId)?api-version=2022-04-01"
    }
    $role = $definitions[$a.roleDefinitionId].properties
    $found = foreach ($name in $powers.Keys) {
        $want = $powers[$name]
        $hit = foreach ($p in $role.permissions) {
            foreach ($op in $want.action) { if ($op -and (Test-Grant $p.actions $p.notActions $op)) { $true } }
            foreach ($op in $want.data) { if ($op -and (Test-Grant $p.dataActions $p.notDataActions $op)) { $true } }
        }
        if ($hit) { $name }
    }
    if ($found) {
        [pscustomobject]@{
            Role      = $role.roleName + $(if ($role.type -eq 'CustomRole') { ' (custom)' })
            Holder    = Get-HolderName $a
            Type      = $a.principalType
            Scope     = $a.scope
            Powers    = $found -join ', '
            Condition = if ($a.condition) { 'yes: review' } else { '' }
        }
    }
}

$rows | Sort-Object Scope, Role, Holder | Format-List
"$(@($rows).Count) of $(@($assignments).Count) role assignments at '$Scope' (inherited included) can take over the identity."
'Anyone listed beyond your named admins: remove them, narrow their role, or deploy rg-spm where they have no role.'
