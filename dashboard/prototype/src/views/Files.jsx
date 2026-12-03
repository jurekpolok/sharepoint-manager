// Flagged files: every file that matches a file check, filterable by check, type and site. Operators can select
// files and move them to the recycle bin; approved exceptions (check C4) are listed only under their own filter.

import { Button, ListBox, Select } from '@heroui/react';
import { data } from '../data/index.js';
import { CATEGORIES } from '../data/mock.js';
import { findings, pageOf, sites, siteById, sortRows, sum } from '../lib/derived.js';
import { bytes, fmtDate, num, relDays } from '../lib/format.js';
import { go } from '../lib/router.js';
import { isOperator, isRecycled, update, useStore } from '../lib/store.js';
import { config } from '../lib/config.js';
import { confirmRecycle, ResultMessage } from '../components/actions.jsx';
import { DataTable, FileFlags, FileLink, FileName, FilterTags, PageHead, Pager, Panel, Search, toggleSort, NamesNotice, TruncatedNotice } from '../components/ui.jsx';

const open = (test) => (f) => !f.approved && test(f);
const FILTERS = [
  ['all', 'All flagged', open(() => true)],
  ['unexpected', 'Likely don’t belong', open((f) => f.category !== 'other')],
  ['large', 'Very large', open((f) => f.isLarge)],
  ['cold', 'Untouched 2 years', open((f) => f.isCold)],
  ['versions', 'Many old versions', open((f) => f.versionHeavy)],
  ...CATEGORIES.map((c) => [c.key, c.label, open((f) => f.category === c.key)]),
  ['approved', 'Approved', (f) => !!f.approved],
];

const siteOptions = [...sites].filter((d) => data.findingsBySite.has(d.id)).sort((a, b) => a.title.localeCompare(b.title));

function SiteSelect({ site, type }) {
  return (
    <Select aria-label="Site" className="spm-site-select" value={site ? site.id : 'all'}
      onChange={(key) => {
        update((s) => { s.ui.files.page = 0; });
        go(`#/files?type=${type}${key && key !== 'all' ? `&site=${key}` : ''}`);
      }}>
      <Select.Trigger>
        <Select.Value />
        <Select.Indicator />
      </Select.Trigger>
      <Select.Popover>
        <ListBox>
          <ListBox.Item id="all" textValue="All sites">All sites</ListBox.Item>
          {siteOptions.map((d) => <ListBox.Item key={d.id} id={d.id} textValue={d.title}>{d.title}</ListBox.Item>)}
        </ListBox>
      </Select.Popover>
    </Select>
  );
}

export default function Files({ params }) {
  const { ui, actions } = useStore();
  const st = ui.files;
  const type = FILTERS.find(([k]) => k === params.get('type')) || FILTERS[0];
  const siteId = params.get('site');
  const site = siteId ? siteById.get(siteId) : null;
  const q = st.q.trim().toLowerCase();
  const base = site ? data.findingsBySite.get(site.id) || [] : findings;
  const columns = [
    { key: 'name', label: 'File', sort: (f) => f.name.toLowerCase(), render: (f) => <FileName f={f} /> },
    { key: 'size', label: 'Size', align: 'r', sort: (f) => f.size, render: (f) => bytes(f.size) },
    { key: 'modified', label: 'Last modified', nowrap: true, sort: (f) => -f.modifiedDays, render: (f) => <span title={fmtDate(f.modified)}>{relDays(f.modifiedDays)}</span> },
    { key: 'seen', label: 'First seen', nowrap: true, sort: (f) => +f.firstSeen, render: (f) => fmtDate(f.firstSeen) },
    { key: 'flags', label: 'Flags', render: (f) => <FileFlags f={f} /> },
    { key: 'link', label: <span className="sr-only">Link</span>, render: (f) => <FileLink f={f} /> },
  ];
  const rows = sortRows(base.filter(type[2]).filter((f) => !q || f.name.toLowerCase().includes(q)), columns, st);
  const pageRows = pageOf(rows, st.page);
  const hrefFor = (k) => `#/files?type=${k}${site ? `&site=${site.id}` : ''}`;

  const operator = isOperator();
  // The table sees only this page; selections on other pages stay, and recycled files can't be selected.
  const pageIds = new Set(pageRows.map((f) => f.id));
  const recycledIds = pageRows.filter(isRecycled).map((f) => f.id);
  const selection = operator ? {
    keys: new Set([...actions.selection].filter((id) => pageIds.has(id))),
    disabledKeys: recycledIds,
    label: (f) => `Select ${f.name}`,
    onChange: (keys) => update((s) => {
      for (const id of pageIds) s.actions.selection.delete(id);
      for (const id of keys) if (pageIds.has(id) && !recycledIds.includes(id)) s.actions.selection.add(id);
    }),
  } : null;
  const selected = findings.filter((f) => actions.selection.has(f.id));

  return (
    <>
      <PageHead title="Flagged files" lede={site ? `In ${site.title}` : undefined} />
      <NamesNotice />
      <TruncatedNotice />
      <ResultMessage />
      <div className="filters">
        <Search label="Search file names" value={st.q} onChange={(v) => update((s) => { s.ui.files.q = v; s.ui.files.page = 0; })} />
        <SiteSelect site={site} type={type[0]} />
        <FilterTags label="Checks and types" selected={type[0]}
          items={FILTERS.map(([k, label, fn]) => ({ key: k, label, count: base.filter(fn).length, href: hrefFor(k) }))} />
      </div>
      <p className="result-line num">
        {`${num(rows.length)} files, ${bytes(sum(rows, (f) => f.size))}${type[0] === 'versions' ? `, ${bytes(sum(rows, (f) => f.versionHeavy.bytes))} in old versions` : ''}`}
        {operator ? null : config.actions ? '. Read-only view. Moving files needs the SPM.Operator role.' : '. Read-only.'}
      </p>
      {operator && selected.length ? (
        <div className="selection-bar" role="region" aria-label="Selected files">
          <span className="selection-count num">{num(selected.length)} selected · {bytes(sum(selected, (f) => f.size))}</span>
          <Button size="sm" variant="tertiary" onPress={() => update((s) => { s.actions.selection.clear(); })}>Clear selection</Button>
          <Button size="sm" variant="danger" onPress={() => confirmRecycle(selected)}>Move to recycle bin</Button>
        </div>
      ) : null}
      <Panel flush>
        <DataTable columns={columns} rows={pageRows} sort={{ key: st.sort, dir: st.dir }} selection={selection}
          onSort={(k) => update((s) => toggleSort(s.ui.files, k))}
          rowClass={(f) => (isRecycled(f) ? 'is-recycled' : undefined)} caption="Flagged files" />
        <Pager page={st.page} total={rows.length} onPage={(p) => update((s) => { s.ui.files.page = p; })} />
      </Panel>
    </>
  );
}
