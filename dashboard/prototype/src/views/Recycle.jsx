// Recycle bins, one figure per site. With read-only permissions most bins can't be read, so the scanner sizes them
// from the site quota (Status 'quota'): one figure, stages unknown. Sites read by stage (Status 'ok') also show the
// first stage, which counts toward storage, and the second, which doesn't.

import { BIN, binReadable, binSegments, binTotal, pageOf, readableBins, sites, tenant } from '../lib/derived.js';
import { bytes, num, pct } from '../lib/format.js';
import { go, siteHref } from '../lib/router.js';
import { update, useStore } from '../lib/store.js';
import { InlineLegend, MiniStrata } from '../components/charts.jsx';
import { BinLink, DataTable, PageHead, Pager, Panel, SiteLink, Stat } from '../components/ui.jsx';

const Swatch = ({ color }) => <span className="swatch" style={{ background: color }} />;

const stage = (d, key) => {
  if (!binReadable(d)) return <span className="cell-sub">Not readable</span>;
  const s = d[key];
  return (
    <span className="pair">
      <span className="num">{bytes(s.bytes)}</span>
      <span className="cell-sub num">{s.items ? `${num(s.items)} items, oldest ${s.oldestDays} days` : 'Empty'}</span>
    </span>
  );
};

const bins = sites.filter((d) => binTotal(d) > 0).sort((a, b) => binTotal(b) - binTotal(a));

function TenantStats() {
  if (binReadable(tenant)) {
    const first = tenant.recycleFirst;
    const second = tenant.recycleSecond;
    const oldest = Math.max(...sites.map((d) => Math.max(d.recycleFirst.oldestDays ?? 0, d.recycleSecond.oldestDays ?? 0)));
    return (
      <div className="stat-row stat-row-page">
        <Stat label={<><Swatch color={BIN.first} /> First stage (counts toward storage)</>} value={bytes(first.bytes)}
          sub={`${num(first.items)} items · ${pct(first.bytes / tenant.used, 1)} of tenant storage`} />
        <Stat label={<><Swatch color={BIN.second} /> Second stage (not counted)</>} value={bytes(second.bytes)}
          sub={`${num(second.items)} items in site collection recycle bins`} />
        <Stat label="Oldest item" value={`${oldest} days`} sub="Deleted for good after 93 days" />
      </div>
    );
  }
  const oldest = readableBins.length ? Math.max(...readableBins.map((d) => Math.max(d.recycleFirst.oldestDays ?? 0, d.recycleSecond.oldestDays ?? 0))) : null;
  return (
    <div className="stat-row stat-row-page">
      <Stat label={<><Swatch color={BIN.first} /> Recycle bins (site quotas)</>} value={bytes(tenant.recycle)}
        sub={`${pct(tenant.recycle / tenant.used, 1)} of tenant storage`} />
      <Stat label="Read by stage" value={`${num(readableBins.length)} of ${num(sites.length)} sites`}
        sub="The others are sized from the site quota: the bin itself can’t be read with read-only permissions" />
      {oldest != null ? <Stat label="Oldest item" value={`${oldest} days`} sub="In the bins read by stage. Deleted for good after 93 days" /> : null}
    </div>
  );
}

export default function Recycle() {
  const { ui } = useStore();
  const st = ui.recycle;
  const top = bins.slice(0, 10);
  const stages = readableBins.length > 0;
  return (
    <>
      <PageHead title="Recycle bins" />
      <TenantStats />
      <div className="grid-2">
        <Panel title="Largest recycle bins">
          <ol className="size-list">
            {top.map((d) => (
              <li key={d.id}>
                <button type="button" className="size-row" onClick={() => go(siteHref(d))}>
                  <span className="size-name">{d.title}</span>
                  <MiniStrata segments={binSegments(d)} max={binTotal(top[0])} shareOf="the bin"
                    label={binReadable(d) ? `${d.title}: first stage ${bytes(d.recycleFirst.bytes)}, second stage ${bytes(d.recycleSecond.bytes)}` : `${d.title}: ${bytes(d.recycle)} by the site quota`} />
                  <span className="num size-val">{bytes(binTotal(d))}</span>
                </button>
              </li>
            ))}
          </ol>
          <InlineLegend segments={stages ? [...binSegments(readableBins[0]), ...(readableBins.length < sites.length ? binSegments(bins.find((d) => !binReadable(d)) || sites[0]).filter(() => !binReadable(tenant)) : [])] : binSegments(tenant)} />
        </Panel>
        <Panel title="Emptying">
          <p>Emptying the first stage frees storage; files stay restorable from the second until day 93. Site owners empty bins in SharePoint.</p>
          {binReadable(tenant) ? null : (
            <p className="cell-sub">Where a bin can’t be read, its figure is SharePoint’s site quota for deleted items. SharePoint doesn’t say which stages that covers, so it can be larger than what emptying the first stage frees.</p>
          )}
        </Panel>
      </div>
      <Panel flush>
        <DataTable
          columns={[
            { key: 'site', label: 'Site', render: (d) => <SiteLink site={d} sub={d.template} /> },
            { key: 'bin', label: 'Recycle bin', render: (d) => (
              <span className="pair"><span className="num">{bytes(binTotal(d))}</span><span className="cell-sub">{binReadable(d) ? 'both stages, read' : 'site quota'}</span></span>
            ) },
            ...(stages ? [
              { key: 'first', label: 'First stage (counted)', render: (d) => stage(d, 'recycleFirst') },
              { key: 'second', label: 'Second stage (not counted)', render: (d) => stage(d, 'recycleSecond') },
            ] : []),
            { key: 'share', label: 'Share of site', align: 'r', render: (d) => pct(d.recycle / d.total) },
            { key: 'link', label: <span className="sr-only">Link</span>, render: (d) => <BinLink label="Open" site={d} /> },
          ]}
          rows={pageOf(bins, st.page)} onRowAction={(d) => go(siteHref(d))} caption="Recycle bins per site" />
        <Pager page={st.page} total={bins.length} onPage={(p) => update((s) => { s.ui.recycle.page = p; })} />
      </Panel>
    </>
  );
}
