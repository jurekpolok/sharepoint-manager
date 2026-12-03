// Sites: every site with its storage layers, growth, version share, last change and flags.

import { THRESHOLDS } from '../data/mock.js';
import { tenant, sites, maxSiteTotal, siteSegments, siteLimitOff, sortRows, pageOf, GROWTH_PERIODS, historySince } from '../lib/derived.js';
import { bytes, signedBytes, num, pct, relDays } from '../lib/format.js';
import { go, siteHref } from '../lib/router.js';
import { update, useStore } from '../lib/store.js';
import { InlineLegend, MiniStrata, Sparkline } from '../components/charts.jsx';
import { DataTable, FilterTags, PageHead, Pager, Panel, Search, Segmented, SiteFlags, SiteLink, toggleSort } from '../components/ui.jsx';

const SITE_FILTERS = [
  ['all', 'All', () => true],
  ['archived', 'Archived', (d) => d.archived],
  ['growing', 'Fast growth', (d) => !d.archived && d.growth7 >= THRESHOLDS.fastGrowth7d],
  ['stale', 'Stale', (d) => !d.archived && d.lastActivityDays > THRESHOLDS.staleDays],
  ['versions', 'Off version standard', (d) => !d.archived && (d.nonStandardLibraries > 0 || siteLimitOff(d.versionPolicy))],
  ['empty', 'Empty', (d) => !d.archived && d.empty],
];

export default function Sites({ params }) {
  const st = useStore().ui.sites;
  const filter = SITE_FILTERS.find(([k]) => k === params.get('filter')) || SITE_FILTERS[0];
  const q = st.q.trim().toLowerCase();
  // Only periods the history covers; growth is null until there are that many days.
  const period = GROWTH_PERIODS.find((p) => p.value === st.period)?.value ?? GROWTH_PERIODS[0]?.value ?? 'growth7';
  const columns = [
    { key: 'title', label: 'Site', sort: (d) => d.title.toLowerCase(), render: (d) => <SiteLink site={d} sub={`${d.template} · /sites/${d.slug}`} /> },
    {
      key: 'total', label: 'Storage', sort: (d) => d.total, width: '22%',
      render: (d) => d.archived ? '—' : (
        <div className="cell-storage">
          <span className="num">{bytes(d.total)}</span>
          <MiniStrata segments={siteSegments(d)} max={maxSiteTotal} shareOf="the site" label={`${bytes(d.files)} files, ${bytes(d.versions)} versions, ${bytes(d.recycle)} recycle bin`} />
        </div>
      ),
    },
    {
      key: 'growth', label: period === 'growth7' ? '7-day growth' : '30-day growth', sort: (d) => d[period] ?? -Infinity,
      render: (d) => d.archived ? '—' : (
        <div className="cell-growth">
          <Sparkline values={d.series.slice(-31)} label={`Storage trend for ${d.title} since ${historySince()}`} />
          {d[period] == null ? <span className="cell-sub">Needs 7 days</span> : <span className="num">{signedBytes(d[period])}</span>}
        </div>
      ),
    },
    { key: 'versions', label: 'Versions', title: 'Share of the site’s storage used by version history', align: 'r', sort: (d) => d.versions / d.total, render: (d) => d.archived ? '—' : pct(d.versions / d.total) },
    { key: 'activity', label: 'Last change', sort: (d) => -d.lastActivityDays, render: (d) => d.archived ? '—' : relDays(d.lastActivityDays) },
    { key: 'flags', label: 'Flags', render: (d) => <SiteFlags site={d} /> },
  ];
  const rows = sortRows(sites.filter(filter[2]).filter((d) => !q || d.title.toLowerCase().includes(q) || d.slug.includes(q)), columns, st);

  return (
    <>
      <PageHead title="Sites" lede={`${num(sites.length)} sites · ${tenant.complete ? '' : 'at least '}${bytes(tenant.used)} in total${tenant.complete ? '' : ` · ${num(tenant.sitesNotRead)} sites not read`}`} />
      <div className="filters">
        <Search label="Search sites" value={st.q} onChange={(v) => update((s) => { s.ui.sites.q = v; s.ui.sites.page = 0; })} />
        <FilterTags label="Site filters" selected={filter[0]}
          items={SITE_FILTERS.map(([k, label, fn]) => ({ key: k, label, count: sites.filter(fn).length, href: k === 'all' ? '#/sites' : `#/sites?filter=${k}` }))} />
        <div className="filters-end">
          {GROWTH_PERIODS.length > 1 ? (
            <Segmented label="Growth period" options={GROWTH_PERIODS.map(({ value, label }) => ({ value, label }))} value={period}
              onChange={(v) => update((s) => { s.ui.sites.period = v; if (s.ui.sites.sort === 'growth') s.ui.sites.page = 0; })} />
          ) : <span className="cell-sub">History since {historySince()}</span>}
        </div>
      </div>
      <Panel flush>
        <DataTable columns={columns} rows={pageOf(rows, st.page)} sort={{ key: st.sort, dir: st.dir }} caption="Sites"
          onSort={(k) => update((s) => toggleSort(s.ui.sites, k))} onRowAction={(d) => go(siteHref(d))} />
        <Pager page={st.page} total={rows.length} onPage={(p) => update((s) => { s.ui.sites.page = p; })} />
      </Panel>
      <InlineLegend segments={siteSegments(tenant)} className="legend-foot" />
    </>
  );
}
