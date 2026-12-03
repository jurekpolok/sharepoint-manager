// The commands a SharePoint admin copies from the dashboard and pastes into PowerShell (infra/trim-versions.ps1 and
// infra/archive-sites.ps1). Site URLs and library names come from SharePoint, where a site owner chooses them, so each
// one goes in as a single quoted string: nothing in a name can end the string or start a command of its own.

// PowerShell ends a single-quoted string on ' and on these typographic quotes alike; doubled, each stands for itself.
const QUOTES = /['‘’‚‛]/g;

export const psQuote = (value) => `'${String(value).replace(QUOTES, '$&$&')}'`;

// Without a change record the commands that change something hold a placeholder PowerShell refuses to run.
const record = (change) => change || '<change-record-id>';

export function trimCommands({ tenant, site, lib, keep, standard, change }) {
  const base = `./trim-versions.ps1 -TenantName ${tenant} -SiteUrl ${psQuote(site.url)}${lib ? ` -Library ${psQuote(lib.name)}` : ''}${keep === standard ? '' : ` -MajorVersionLimit ${keep}`}`;
  const report = `${site.url}/Shared Documents/version-report-${(lib?.name || 'site').toLowerCase().replace(/[^a-z0-9]+/g, '-')}.csv`;
  return [
    ['Preview: shows the plan and a -WhatIf run. Changes nothing', base],
    ['Optional: SharePoint’s report of what would be removed, as a CSV in the site', `${base} -Action Report -ReportUrl ${psQuote(report)}`],
    ['Trim, after the change record is approved. Asks you to type the site URL', `${base} -Action Run -ChangeRecord ${record(change)}`],
    ['Follow the job', `${base} -Action Progress`],
  ];
}

export function archiveCommands({ tenant, site, change }) {
  const base = `./archive-sites.ps1 -TenantName ${tenant} -SiteUrl ${psQuote(site.url)}`;
  return [
    ['Preview: the site’s figures and a -WhatIf run. Changes nothing', base],
    ['Archive, after the owners agreed and the change record is approved. Asks you to type the site URL', `${base} -Action Archive -ChangeRecord ${record(change)}`],
    ['Check the state', `${base} -Action Status`],
    ['If someone needs it back', `${base} -Action Reactivate -ChangeRecord ${record(change)}`],
  ];
}
