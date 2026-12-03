// One site: storage and its trend, libraries with their version limits, file types, flagged files, governance
// checks, duplicates, changes and recycle bins.

import { Breadcrumbs, Button, Link } from '@heroui/react';
import { data } from '../data/index.js';
import { CATEGORIES, FILE_TYPE_LABEL, THRESHOLDS } from '../data/mock.js';
import { anomalyPending, BIN, binReadable, C, duplicates, hasDays, historyTitle, siteById, siteLimitCheck, siteSegments, sum, tenant, userLibs } from '../lib/derived.js';
import { bytes, fmtDate, num, pct, relDays, signedBytes } from '../lib/format.js';
import { go } from '../lib/router.js';
import { isOperator, isRecycled, update, useStore } from '../lib/store.js';
import { planTrim, RecycleButton, ResultMessage } from '../components/actions.jsx';
import { AreaChart, BarList, InlineLegend, MiniStrata, Strata } from '../components/charts.jsx';
import { BinLink, FolderLink, DataTable, FileFlags, PageHead, Panel, Segmented, SiteFlags, Stat, StatusTag, VersionTag } from '../components/ui.jsx';

const CHANGE_WINDOWS = [['d1', '24 hours'], ['d7', '7 days'], ['d30', '30 days']];
const CHANGE_ROWS = [['created', 'New files'], ['modified', 'Changed files'], ['deleted', 'Deleted files']].map(([k, label]) => ({ k, label }));

export default function Site({ params }) {
  const { ui } = useStore();
  const site = siteById.get(params.get('id'));
  if (!site) {
    return (
      <>
        <PageHead title="Site not found" lede="It may have been deleted, or the link is out of date." />
        <p><Link href="#/sites">All sites</Link></p>
      </>
    );
  }
  if (site.archived) {
    return (
      <>
        <PageHead title={site.title} lede={site.url} />
        <Panel title={['reactivating', 'inventoryReactivating'].includes(site.archiveStatus) ? 'Reactivating' : 'Archived'}>
          <p>{site.lastScannedAt ? `Last site snapshot ${fmtDate(site.lastScannedAt)}.` : 'No site snapshot recorded.'}</p>
          <Link href="#/sites?filter=archived">Archived sites</Link>
        </Panel>
      </>
    );
  }
  const st = ui.site;
  const own = (data.findingsBySite.get(site.id) || []).slice().sort((a, b) => b.size - a.size);
  const live = own.filter((f) => !isRecycled(f) && !f.approved);
  const segs = siteSegments(site);
  const operator = isOperator();
  const libs = userLibs(site);
  const shownLibs = st.showSystem ? site.libraries : libs;
  const growthNote = (days) => (hasDays(days) ? `${signedBytes(site[`growth${days}`])} in ${days} days` : null);
  const trend = [growthNote(7), growthNote(30)].filter(Boolean).join(', ') || `${signedBytes(site.growth24)} in 24 hours`;

  const stats = [
    ['Storage used', bytes(site.total), growthNote(7) || `${signedBytes(site.growth24)} in 24 hours`],
    ['Files', num(site.fileCount), `${bytes(site.filesListed ?? site.files)} in ${num(libs.length)} ${libs.length === 1 ? 'library' : 'libraries'}`],
    ['Version history', bytes(site.versions), `${pct(site.versions / site.total)} of the site’s storage`],
    ['Flagged files', live.length ? num(live.length) : 'None', live.length ? bytes(sum(live, (f) => f.size)) : 'Nothing flagged'],
    ['Last content change', relDays(site.lastActivityDays), fmtDate(site.lastActivity)],
  ];

  // File types: every file, not only flagged ones. One bar colour; the label names the type.
  const byFiles = st.typesBy === 'files';
  const types = [...site.fileTypes].sort((a, b) => (byFiles ? b.files - a.files : b.bytes - a.bytes));
  const typeItems = types.map((t) => ({
    key: t.key,
    label: FILE_TYPE_LABEL[t.key],
    value: byFiles ? t.files : t.bytes,
    display: byFiles ? `${num(t.files)} files` : bytes(t.bytes),
    sub: byFiles ? `${bytes(t.bytes)} · ${pct(t.bytes / site.files, 1)} of the space` : `${num(t.files)} files · ${pct(t.files / site.fileCount, 1)} of the files`,
    tip: byFiles ? `${bytes(t.bytes)}` : `${num(t.files)} files`,
  }));

  const libMax = Math.max(...shownLibs.map((l) => l.bytes + l.versionBytes), 1);
  const cats = CATEGORIES.filter((c) => site.categoryBytes[c.key]).map((c) => ({ label: c.label, value: site.categoryBytes[c.key], key: c.key, tip: `${own.filter((f) => f.category === c.key).length} files` }));
  const groups = duplicates.filter((g) => g.copies.some((id) => data.findingsById.get(id)?.siteId === site.id));

  const largeLib = libs.find((l) => l.items >= THRESHOLDS.largeLibrary);
  const checks = [
    site.lastActivityDays > THRESHOLDS.staleDays ? ['neutral', 'Stale', `No content changes for ${Math.round(site.lastActivityDays / 30)} months.`] : ['success', 'Active', `Last content change ${relDays(site.lastActivityDays)}.`],
    site.nonStandardLibraries ? ['warning', 'Off the version standard', `${num(site.nonStandardLibraries)} of ${num(libs.length)} libraries don’t keep ${THRESHOLDS.versionStandard} major versions.`] : ['success', 'Version standard', `Every library keeps ${THRESHOLDS.versionStandard} major versions.`],
    siteLimitCheck(site.versionPolicy),
    largeLib ? ['info', 'Very large library', `${largeLib.name} has ${num(largeLib.items)} items. Views and sync slow down above 100 000.`] : null,
    anomalyPending ? ['neutral', 'Unusual growth: not checked yet', 'The check compares a day’s growth with the site’s usual growth and needs 14 days of history.']
      : site.growthAnomaly ? ['warning', 'Unusual growth', `${signedBytes(site.growthAnomaly.growth)} yesterday. This site usually grows ${signedBytes(site.growthAnomaly.usual)} a day.`] : null,
    site.growth7 >= THRESHOLDS.fastGrowth7d ? ['info', 'Fast growth', `${signedBytes(site.growth7)} in 7 days.`] : null,
    site.empty ? ['neutral', 'Empty', 'No files: a candidate for archiving or deletion.'] : null,
  ].filter(Boolean);

  return (
    <>
      <Breadcrumbs className="back-link">
        <Breadcrumbs.Item href="#/sites">Sites</Breadcrumbs.Item>
        <Breadcrumbs.Item>{site.title}</Breadcrumbs.Item>
      </Breadcrumbs>
      <header className="page-head">
        <div>
          <p className="eyebrow">{site.template}{site.groupConnected ? ' · Microsoft 365 group' : ''}</p>
          <h1 className="page-title">{site.title}</h1>
          <p className="page-lede mono">{site.url.replace('https://', '')}</p>
        </div>
        <div className="page-actions"><SiteFlags site={site} /></div>
      </header>
      <ResultMessage />

      <div className="stat-row stat-row-page">
        {stats.map(([label, value, note]) => <Stat key={label} label={label} value={value} sub={note} small />)}
      </div>

      <div className="grid-2">
        <Panel title="What the storage is" sub={`${bytes(site.total)} counted toward the tenant quota`}>
          <Strata segments={segs} size="md" used={site.total}
            label={`${site.title}: ${bytes(site.files)} files, ${bytes(site.versions)} versions, ${bytes(site.recycle)} recycle bin`} />
        </Panel>
        <Panel title={historyTitle('Storage')} sub={trend}>
          <AreaChart dates={tenant.dates} series={[{ label: 'Storage', values: site.series, color: C.files }]} height={200} stacked={false}
            label={`${historyTitle('Storage')}: ${site.title}`} />
        </Panel>
      </div>

      <Panel flush title="Libraries"
        action={(
          <div className="panel-actions">
            <Segmented label="Libraries shown" options={[{ value: 'user', label: 'Libraries' }, { value: 'all', label: 'With system libraries' }]} value={st.showSystem ? 'all' : 'user'}
              onChange={(v) => update((s) => { s.ui.site.showSystem = v === 'all'; })} />
            {operator && site.versions > 0 ? <Button size="sm" variant="tertiary" onPress={() => planTrim(site, null)}>Plan a trim</Button> : null}
          </div>
        )}
        footer={(
          <div className="card-foot-split">
            <InlineLegend segments={segs.slice(0, 2)} />
            <p className="site-limit"><span className="cell-sub">New libraries get</span><VersionTag v={site.versionPolicy} /></p>
          </div>
        )}>
        <DataTable caption="Libraries" rows={[...shownLibs].sort((a, b) => b.bytes + b.versionBytes - (a.bytes + a.versionBytes))} columns={[
          { key: 'name', label: 'Library', render: (l) => <div className="cell-site"><span className="cell-title">{l.name}</span><span className="cell-sub num">{num(l.items)} items{l.system ? ' · system library' : ''}</span></div> },
          { key: 'files', label: 'Files', align: 'r', render: (l) => num(l.fileCount) },
          { key: 'bytes', label: 'Storage', width: '34%', render: (l) => (
            <div className="cell-storage">
              <span className="num">{bytes(l.bytes)} + {bytes(l.versionBytes)} versions</span>
              <MiniStrata max={libMax} shareOf="the library" label={`${l.name}: ${bytes(l.bytes)} current files, ${bytes(l.versionBytes)} old versions`}
                segments={[{ label: 'Current files', value: l.bytes, color: C.files }, { label: 'Version history', value: l.versionBytes, color: C.versions }]} />
            </div>
          ) },
          { key: 'v', label: 'Versions', render: (l) => <VersionTag v={l.versioning} /> },
          ...(operator ? [{ key: 'trim', label: <span className="sr-only">Trim</span>, render: (l) => (l.versionBytes > 0 && !l.system ? <Button size="sm" variant="tertiary" onPress={() => planTrim(site, l)}>Plan a trim</Button> : null) }] : []),
        ]} />
      </Panel>

      <div className="grid-2">
        <Panel title="File types" sub={`${num(site.fileCount)} files, ${num(types.length)} types`}
          action={<Segmented label="Rank file types" options={[{ value: 'bytes', label: 'By size' }, { value: 'files', label: 'By number' }]} value={st.typesBy}
            onChange={(v) => update((s) => { s.ui.site.typesBy = v; })} />}>
          {types.length ? (
            <BarList items={typeItems} label={`Files in ${site.title} by type`} />
          ) : <p className="cell-sub">This site has no files.</p>}
        </Panel>
        <Panel flush title="Largest extensions">
          <DataTable caption="Largest extensions" rows={site.topExtensions.slice(0, 10)} rowKey={(e) => e.ext} empty="No files." columns={[
            { key: 'ext', label: 'Extension', render: (e) => (e.ext === 'other' ? <span className="cell-sub">Other extensions</span> : <span className="mono">.{e.ext}</span>) },
            { key: 'type', label: 'Type', render: (e) => FILE_TYPE_LABEL[e.type] },
            { key: 'files', label: 'Files', align: 'r', render: (e) => num(e.files) },
            { key: 'bytes', label: 'Size', align: 'r', render: (e) => bytes(e.bytes) },
            { key: 'share', label: 'Share', align: 'r', render: (e) => pct(e.bytes / (site.filesListed ?? site.files), 1) },
          ]} />
        </Panel>
      </div>

      {own.length ? (
        <Panel title="Flagged files" sub={`${num(live.length)} files`}
          action={<Link className="card-link" href={`#/files?site=${site.id}`}>All {num(own.length)}</Link>}>
          {cats.length ? <BarList items={cats} label="Flagged files by type" onSelect={(d) => go(`#/files?type=${d.key}&site=${site.id}`)} /> : null}
          <div className="table-boxed">
            <DataTable caption="Largest flagged files" rows={own.slice(0, 8)} rowClass={(f) => (isRecycled(f) ? 'is-recycled' : undefined)} columns={[
              { key: 'name', label: 'File', render: (f) => <div className="cell-file"><span className="file-name">{f.name}</span><span className="cell-sub"><FolderLink f={f} /></span></div> },
              { key: 'size', label: 'Size', align: 'r', render: (f) => bytes(f.size) },
              { key: 'flags', label: 'Flags', render: (f) => <FileFlags f={f} /> },
              { key: 'act', label: <span className="sr-only">Action</span>, render: (f) => (isRecycled(f) ? null : <RecycleButton f={f} />) },
            ]} />
          </div>
        </Panel>
      ) : (
        <Panel title="Flagged files"><p className="cell-sub">Nothing in this site is flagged.</p></Panel>
      )}

      <div className="grid-2">
        <Panel title="Governance">
          <ul className="check-list">
            {checks.map(([tone, label, note]) => (
              <li key={label}><StatusTag tone={tone}>{label}</StatusTag>{note ? <span className="cell-sub">{note}</span> : null}</li>
            ))}
          </ul>
        </Panel>
        <Panel title="Duplicates"
          sub={groups.length ? `${num(groups.length)} ${groups.length === 1 ? 'file has' : 'files have'} copies, here or in other sites` : 'Same content and size in more than one place'}
          action={groups.length ? <Link className="card-link" href="#/duplicates">All duplicates</Link> : null}>
          {groups.length ? (
            <ul className="check-list">
              {groups.slice(0, 5).map((g) => {
                const copies = g.copies.map((id) => data.findingsById.get(id)).filter((f) => f && !isRecycled(f));
                const here = copies.filter((f) => f.siteId === site.id);
                const elsewhere = new Set(copies.filter((f) => f.siteId !== site.id).map((f) => siteById.get(f.siteId).title));
                return (
                  <li key={g.id} className="dup-row">
                    <div className="cell-file">
                      <span className="file-name">{(here[0] || copies[0]).name}</span>
                      <span className="cell-sub">{num(copies.length)} copies: {num(here.length)} here{elsewhere.size ? `, ${num(copies.length - here.length)} in ${[...elsewhere].join(', ')}` : ''}</span>
                    </div>
                    <span className="num">{bytes(g.size)}</span>
                  </li>
                );
              })}
            </ul>
          ) : <p className="cell-sub">No duplicates found for this site.</p>}
        </Panel>
      </div>

      <div className="grid-2">
        <Panel flush title="Changes">
          <DataTable caption="Changes" rows={CHANGE_ROWS} rowKey={(r) => r.k} columns={[
            { key: 'label', label: 'What', render: (r) => r.label },
            ...CHANGE_WINDOWS.map(([w, label]) => ({ key: w, label, align: 'r', render: (r) => {
              const c = site.changes[w][r.k];
              return c.count
                ? <span className="pair"><span className="num">{num(c.count)}</span><span className="cell-sub num">{r.k === 'modified' ? signedBytes(c.bytes) : bytes(c.bytes)}</span></span>
                : <span className="cell-sub num">0</span>;
            } })),
          ]} />
        </Panel>
        <Panel title="Recycle bin" sub={binReadable(site) ? 'Read by stage' : 'Sized from the site quota; the stages can’t be read'}>
          {binReadable(site) ? (
            <div className="stat-pair">
              {[['First stage (counts toward storage)', site.recycleFirst, BIN.first], ['Second stage (not counted)', site.recycleSecond, BIN.second]].map(([label, stage, color]) => (
                <div key={label} className="stat">
                  <p className="stat-label"><span className="swatch" style={{ background: color }} /> {label}</p>
                  <p className="stat-value stat-value-sm">{stage.bytes ? bytes(stage.bytes) : 'Empty'}</p>
                  <p className="stat-sub num">{stage.items ? `${num(stage.items)} items, oldest ${stage.oldestDays} days` : ''}</p>
                </div>
              ))}
            </div>
          ) : (
            <div className="stat">
              <p className="stat-label"><span className="swatch" style={{ background: BIN.first }} /> Recycle bin</p>
              <p className="stat-value stat-value-sm">{site.recycle ? bytes(site.recycle) : 'Empty'}</p>
              <p className="stat-sub">SharePoint’s figure for deleted content in this site. Which stages it covers isn’t documented.</p>
            </div>
          )}
          <BinLink site={site} />
        </Panel>
      </div>
    </>
  );
}
