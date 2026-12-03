// Example parameters for infra/main.bicep, with placeholder values only. Copy it to your organisation's private
// deployment repository as main.bicepparam, point `using` at main.bicep in your copy of this product, and fill it in
// there. Never commit your real values to the product repository. No secrets belong in either file.
using './main.bicep'

// Optional: defaults to the resource group's region.
// param location = 'westeurope'
param namePrefix = 'spm'

// Your organisation's name for the User-Agent (NONISV|name|SharePointManager/version).
param organisation = 'Contoso'

// Host only, no https:// and no path.
param tenantHost = 'contoso.sharepoint.com'

// PILOT: list 3-5 sites here, comma-separated (any link inside a site works and means the whole site), BEFORE you publish the scanner code, and commit the file
// in your deployment repository, so a later deployment can't drop them. With scanAllSites = false an empty value stops the scanner.
// Example (placeholders):
//   'https://contoso.sharepoint.com/sites/pilot-a,https://contoso.sharepoint.com/sites/pilot-b,https://contoso.sharepoint.com/sites/pilot-c'
// Set it here and redeploy rather than in the portal: every deployment rewrites all app settings.
param siteAllowlist = ''

// true = scan EVERY site in the tenant. Only after the pilot's exit criteria (docs/pilot.md section 6).
param scanAllSites = false

param siteExclude = ''

// From SharePoint admin center > Storage (decision D7). '0' = unknown.
param tenantQuotaBytes = '0'
// ISO date the quota was copied, e.g. '2026-10-26'.
param tenantQuotaConfirmed = ''

// Pilot validation probes in the daily run. Set to false after the pilot.
param pilotProbes = true

// Approved exceptions (check C4): the JSON file your build copies into the package, relative to its root,
// e.g. 'exceptions.json'. Empty = no exceptions.
param exceptionsFile = ''

// Timer schedules, NCRONTAB in UTC (Flex has no time zone setting).
// Catch-up mode for the first full baseline: hourlySchedule = '0 */15 * * * *'. Set it back afterwards.
param hourlySchedule = '0 5 * * * *'
param dailySchedule = '0 30 2 * * *'

// Optional non-secret tuning from schemas/settings.md, e.g. { SPM_RU_PER_MINUTE: '300' }.
param extraAppSettings = {}

param dailyQuotaGb = 2

// Shared mailbox for the "Scanner unhealthy" alert. Leave empty until the first scan has
// succeeded, or the alert fires every hour while no code is deployed.
param alertEmail = ''

// Optional: the workspace that receives this subscription's activity log (AzureActivity), for one "identity change"
// email per deployment instead of one per write. See docs/deployment.md step 7.
param activityLogWorkspaceId = ''
// true grants the alert's read access there (needs rights in that resource group); false once granted.
param grantActivityLogReader = true

param maximumInstanceCount = 1

// The read-only dashboard: the client id of its app registration (docs/deployment.md, step 8). Empty: no dashboard.
param dashboardClientId = ''

// Optional, with the dashboard (docs/deployment.md, step 8):
// The dashboard's own address, e.g. 'dashboard.contoso.com'. Needed by operator actions and archive sync.
// param dashboardHost = ''
// Client id of the operator app registration: turns on moving flagged files to the recycle bin. Needs dashboardHost.
// param operatorClientId = ''
// Client id of the archive sync app registration. Needs dashboardHost and a package built with SPM_PACKAGE_ARCHIVE_SYNC=1.
// param archiveSyncClientId = ''

// Optional: tags on every resource. Replaces the template's defaults.
// param tags = { system: 'SharePoint Manager' }
