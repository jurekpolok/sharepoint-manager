// Changes: what the scanner saw in the Graph delta queries, per period. Counts only.

import { data } from '../data/index.js';
import { THRESHOLDS } from '../data/mock.js';
import { DAY, findings, hasDays, historySince, sites, siteById, sum } from '../lib/derived.js';
import { bytes, signedBytes, num, fmtDay, fmtTime } from '../lib/format.js';
import { go, siteHref } from '../lib/router.js';
import { update, useStore } from '../lib/store.js';
import { BarList } from '../components/charts.jsx';
import { EmptyState } from '@heroui/react';
import { DataTable, FileName, Message, PageHead, Panel, Segmented, SiteLink, Stat } from '../components/ui.jsx';

const WINDOWS = [
  { value: 'run', label: `Since last run (${fmtTime(data.lastRun)})`, key: 'run', days: 1 / 24 },
  { value: 'd1', label: '24 hours', key: 'd1', days: 1 },
  { value: 'd7', label: '7 days', key: 'd7', days: 7 },
  { value: 'd30', label: '30 days', key: 'd30', days: 30 },
].filter((w) => w.days < 1 || hasDays(w.days));

const CHANGE_LABEL = { created: 'New files', modified: 'Changed files', deleted: 'Deleted files' };

const CountBytes = ({ c, signed }) => (
  <span className="pair"><span className="num">{num(c.count)}</span><span className="cell-sub num">{signed ? signedBytes(c.bytes) : bytes(c.bytes)}</span></span>
);

export default function Changes() {
  const { ui } = useStore();
  const w = WINDOWS.find((x) => x.value === ui.changes);
  const totals = ['created', 'modified', 'deleted'].map((k) => ({ k, count: sum(sites, (d) => d.changes[w.key][k].count), bytes: sum(sites, (d) => d.changes[w.key][k].bytes) }));
  const net = sum(sites, (d) => d.changes[w.key].net);
  const uploads = findings.filter((f) => f.uploaded && f.modifiedDays <= w.days + 1e-9).sort((a, b) => a.modifiedDays - b.modifiedDays);
  const events = data.massEvents.filter((e) => (data.now - e.at) / DAY <= w.days);
  const active = sites.filter((d) => d.changes[w.key].net !== 0).sort((a, b) => Math.abs(b.changes[w.key].net) - Math.abs(a.changes[w.key].net)).slice(0, 25);

  return (
    <>
      <PageHead title="Changes" lede={hasDays(30) ? undefined : `History since ${historySince()}: longer periods appear as the days come in.`} />
      <div className="filters">
        <Segmented label="Period" options={WINDOWS} value={ui.changes} onChange={(v) => update((s) => { s.ui.changes = v; })} />
      </div>
      <div className="stat-row stat-row-page">
        {totals.map((c) => (
          <Stat key={c.k} label={CHANGE_LABEL[c.k]} value={num(c.count)} sub={c.k === 'modified' ? `${signedBytes(c.bytes)} net` : bytes(c.bytes)} />
        ))}
        <Stat label="Net change in file storage" value={signedBytes(net)} sub="Excludes version history" />
      </div>
      {events.map((e) => (
        <Message key={`${e.siteId}-${+e.at}`} severity="danger" title={`${num(e.deletes)} files deleted in one run in ${siteById.get(e.siteId).title} / ${e.library}`}>
          {fmtDay(e.at)} {fmtTime(e.at)} · {bytes(e.bytes)}. {e.note}
        </Message>
      ))}
      <div className="grid-2">
        <Panel title={`Uploads of ${bytes(THRESHOLDS.alertUpload)} or more`}>
          {uploads.length ? (
            <ul className="upload-list">
              {uploads.map((f) => (
                <li key={f.id}>
                  <FileName f={f} />
                  <span className="num upload-size">{bytes(f.size)}</span>
                  <span className="upload-when">{fmtDay(f.modified)} {fmtTime(f.modified)}</span>
                </li>
              ))}
            </ul>
          ) : <EmptyState className="empty-note">No uploads of {bytes(THRESHOLDS.alertUpload)} or more, and no mass deletes, in this period.</EmptyState>}
        </Panel>
        <Panel title="Sites with the most change">
          <BarList label="Sites with the most change" onSelect={(d) => go(siteHref(d.site))}
            items={active.slice(0, 8).map((d) => ({
              key: d.id, label: d.title, value: Math.abs(d.changes[w.key].net), display: signedBytes(d.changes[w.key].net),
              color: d.changes[w.key].net < 0 ? 'var(--spm-deemph)' : undefined, tip: d.changes[w.key].net < 0 ? 'Net decrease' : 'Net increase', site: d,
            }))} />
        </Panel>
      </div>
      <Panel flush>
        <DataTable rows={active} caption="Changes per site" empty="No changes in this period." onRowAction={(d) => go(siteHref(d))}
          columns={[
            { key: 'site', label: 'Site', render: (d) => <SiteLink site={d} sub={d.template} /> },
            { key: 'created', label: 'New', render: (d) => <CountBytes c={d.changes[w.key].created} /> },
            { key: 'modified', label: 'Changed', render: (d) => <CountBytes c={d.changes[w.key].modified} signed /> },
            { key: 'deleted', label: 'Deleted', render: (d) => <CountBytes c={d.changes[w.key].deleted} /> },
            { key: 'net', label: 'Net change', align: 'r', render: (d) => signedBytes(d.changes[w.key].net) },
          ]} />
      </Panel>
    </>
  );
}
