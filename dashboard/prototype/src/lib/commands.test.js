// Run with `npm test` (Node's own test runner, no extra packages).

import assert from 'node:assert/strict';
import { test } from 'node:test';
import { archiveCommands, psQuote, trimCommands } from './commands.js';

const SITE = { url: 'https://contoso.sharepoint.com/sites/finance' };
const second = (commands) => commands.map(([, command]) => command);

test('a value is one PowerShell string, whatever it holds', () => {
  assert.equal(psQuote('Documents'), "'Documents'");
  assert.equal(psQuote("Jane's files"), "'Jane''s files'");
  // PowerShell closes a single-quoted string on these four quotes too, so each is doubled like the plain one.
  assert.equal(psQuote('Docs’; Remove-Item x; ‘'), "'Docs’’; Remove-Item x; ‘‘'");
  assert.equal(psQuote('a‚b‛c'), "'a‚‚b‛‛c'");
  assert.equal(psQuote('$(whoami); `n & x'), "'$(whoami); `n & x'");
});

test('the site URL is quoted in every trim command', () => {
  const site = { url: 'https://contoso.sharepoint.com/sites/a;Write-Host x' };
  const commands = second(trimCommands({ tenant: 'contoso', site, lib: null, keep: 10, standard: 10, change: '' }));
  assert.equal(commands[0], "./trim-versions.ps1 -TenantName contoso -SiteUrl 'https://contoso.sharepoint.com/sites/a;Write-Host x'");
  for (const command of commands) assert.ok(command.includes(" -SiteUrl 'https://contoso.sharepoint.com/sites/a;Write-Host x'"));
});

test('the report link is one quoted string, with the site URL inside it', () => {
  const site = { url: "https://contoso.sharepoint.com/sites/o'brien" };
  const [, report] = second(trimCommands({ tenant: 'contoso', site, lib: { name: 'Shared Documents' }, keep: 10, standard: 10, change: '' }));
  assert.ok(report.endsWith(" -Action Report -ReportUrl 'https://contoso.sharepoint.com/sites/o''brien/Shared Documents/version-report-shared-documents.csv'"));
});

test('a trim names the library and a limit other than the standard', () => {
  const commands = second(trimCommands({ tenant: 'contoso', site: SITE, lib: { name: 'Board’s papers' }, keep: 25, standard: 10, change: 'CHG0012345' }));
  assert.equal(commands[0],
    "./trim-versions.ps1 -TenantName contoso -SiteUrl 'https://contoso.sharepoint.com/sites/finance' -Library 'Board’’s papers' -MajorVersionLimit 25");
  assert.ok(commands[2].endsWith(' -Action Run -ChangeRecord CHG0012345'));
  assert.ok(commands[3].endsWith(' -Action Progress'));
});

test('without a change record the commands that change something cannot run as they are', () => {
  const trim = second(trimCommands({ tenant: 'contoso', site: SITE, lib: null, keep: 10, standard: 10, change: '' }));
  assert.ok(trim[2].endsWith(' -Action Run -ChangeRecord <change-record-id>'));
  const archive = second(archiveCommands({ tenant: 'contoso', site: SITE, change: '' }));
  assert.ok(archive[1].endsWith(' -Action Archive -ChangeRecord <change-record-id>'));
});

test('the site URL is quoted in every archive command', () => {
  const site = { url: 'https://contoso.sharepoint.com/sites/a$(whoami)' };
  const commands = second(archiveCommands({ tenant: 'contoso', site, change: 'CHG0012345' }));
  assert.deepEqual(commands, [
    "./archive-sites.ps1 -TenantName contoso -SiteUrl 'https://contoso.sharepoint.com/sites/a$(whoami)'",
    "./archive-sites.ps1 -TenantName contoso -SiteUrl 'https://contoso.sharepoint.com/sites/a$(whoami)' -Action Archive -ChangeRecord CHG0012345",
    "./archive-sites.ps1 -TenantName contoso -SiteUrl 'https://contoso.sharepoint.com/sites/a$(whoami)' -Action Status",
    "./archive-sites.ps1 -TenantName contoso -SiteUrl 'https://contoso.sharepoint.com/sites/a$(whoami)' -Action Reactivate -ChangeRecord CHG0012345",
  ]);
});
