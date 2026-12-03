// Governance: site and library checks from the daily scan. HeroUI Tabs, one per check; the tab is in the URL.

import { Chip, Link, Tabs } from '@heroui/react';
import { THRESHOLDS } from '../data/mock.js';
import { emptySites, largeLibraries, offStandard, staleSites } from '../lib/derived.js';
import { bytes, fmtDate, num, relDays } from '../lib/format.js';
import { go, siteHref } from '../lib/router.js';
import { DataTable, PageHead, Panel, SiteLink, VersionTag } from '../components/ui.jsx';

const GOV_TABS = [
  { key: 'stale', label: 'Stale sites', rows: staleSites },
  { key: 'versions', label: 'Version standard', rows: offStandard },
  { key: 'empty', label: 'Empty sites', rows: emptySites },
  { key: 'large-libraries', label: 'Very large libraries', rows: largeLibraries },
];

const siteCols = [
  { key: 'site', label: 'Site', render: (d) => <SiteLink site={d} sub={`${d.template} · /sites/${d.slug}`} /> },
  { key: 'storage', label: 'Storage', align: 'r', render: (d) => bytes(d.total) },
  { key: 'activity', label: 'Last content change', render: (d) => `${relDays(d.lastActivityDays)} · ${fmtDate(d.lastActivity)}` },
];

// A library with its site under it, linking to the site page.
const libraryCell = (l) => (
  <div className="cell-site">
    <span className="cell-title">{l.name}</span>
    <Link className="cell-link cell-sub" href={siteHref(l.site)}>{l.site.title}</Link>
  </div>
);

const VIEWS = {
  stale: { note: 'No file changed for 6 months.', columns: siteCols, rows: [...staleSites].sort((a, b) => b.total - a.total) },
  versions: {
    note: `Standard: manual, ${THRESHOLDS.versionStandard} major versions. System libraries (Site Assets, Style Library, Form Templates) aren’t checked.`,
    columns: [
      { key: 'lib', label: 'Library', render: libraryCell },
      { key: 'setting', label: 'Current setting', render: (l) => <VersionTag v={l.versioning} /> },
      { key: 'items', label: 'Items', align: 'r', render: (l) => num(l.items) },
      { key: 'size', label: 'Current files', align: 'r', render: (l) => bytes(l.bytes) },
    ],
    rows: [...offStandard].sort((a, b) => b.bytes - a.bytes),
  },
  empty: { note: 'No files, created over 90 days ago.', columns: [siteCols[0], { key: 'created', label: 'Created', render: (d) => relDays(d.createdDays) }], rows: emptySites },
  'large-libraries': {
    note: `${num(THRESHOLDS.largeLibrary)} items or more: sync and views slow down.`,
    columns: [
      { key: 'lib', label: 'Library', render: libraryCell },
      { key: 'items', label: 'Items', align: 'r', render: (l) => num(l.items) },
      { key: 'size', label: 'Current files', align: 'r', render: (l) => bytes(l.bytes) },
    ],
    rows: largeLibraries,
  },
};

export default function Governance({ params }) {
  const tab = GOV_TABS.find((t) => t.key === params.get('tab')) || GOV_TABS[0];
  return (
    <>
      <PageHead title="Governance" />
      <Tabs variant="secondary" align="start" selectedKey={tab.key} onSelectionChange={(key) => { if (key !== tab.key) go(`#/governance?tab=${key}`); }}>
        <Tabs.ListContainer>
          <Tabs.List aria-label="Governance checks">
            {GOV_TABS.map((t) => (
              <Tabs.Tab key={t.key} id={t.key}>
                {t.label}
                <Chip size="sm" variant="soft" color={t.key === tab.key ? 'accent' : 'default'} className="num">{num(t.rows.length)}</Chip>
                <Tabs.Indicator />
              </Tabs.Tab>
            ))}
          </Tabs.List>
        </Tabs.ListContainer>
        {GOV_TABS.map((t) => (
          <Tabs.Panel key={t.key} id={t.key} className="grid gap-4">
            <p className="tab-note">{VIEWS[t.key].note}</p>
            <Panel flush>
              <DataTable columns={VIEWS[t.key].columns} rows={VIEWS[t.key].rows} empty="Nothing to show. Every site passes this check." caption={t.label} />
            </Panel>
          </Tabs.Panel>
        ))}
      </Tabs>
    </>
  );
}
