// Scanner: run health, the SharePoint throttling budget, data freshness, alert rules, thresholds and, when actions
// are on, the dashboard's own action log.

import { EmptyState, Meter } from '@heroui/react';
import { data } from '../data/index.js';
import { THRESHOLDS } from '../data/mock.js';
import { bytes, fmtDay, fmtDuration, fmtTime, num, pct } from '../lib/format.js';
import { useStore } from '../lib/store.js';
import { config } from '../lib/config.js';
import { ColumnChart } from '../components/charts.jsx';
import { DataTable, PageHead, Panel, Stat, StatusTag } from '../components/ui.jsx';

const statusTone = (r) => (r.status === 'Succeeded' ? (r.throttled || r.resyncs ? 'info' : 'success') : r.status === 'Partial' ? 'warning' : 'danger');
const when = (d) => `${fmtDay(d)} ${fmtTime(d)}`;

// The rules the deployment creates (infra/main.bicep). A static list: reading them from Azure would need another role.
const ALERTS = [
  ['Scanner unhealthy', 'No successful run in 3 hours', 'Hourly'],
  ['Unusual site growth', 'A site grew far more in a day than it usually does (needs 14 days of history)', 'Daily'],
  ['Identity change', 'A role assignment or federated credential written where the scanner identity lives', 'Every 15 minutes'],
  ['Code change', 'The scanner’s code package written by anyone', 'Every 15 minutes'],
];

const THRESHOLD_ROWS = [
  ['Very large file', bytes(THRESHOLDS.largeFile)],
  ['Duplicates compared from', bytes(THRESHOLDS.duplicateMin)],
  ['Stale after', '6 months without content changes'],
  ['Old large file', `${bytes(THRESHOLDS.coldMin)}, untouched for 2 years`],
  ['Version standard', `${THRESHOLDS.versionStandard} major versions`],
  ['Very large library', `${num(THRESHOLDS.largeLibrary)} items`],
  ['Sizes', '1 GB = 1 024 MB, as in the SharePoint admin center'],
];

export default function Scanner() {
  const { actions } = useStore();
  const sc = data.scanner;
  const last = data.runs[0];
  const hourly = data.runs.filter((r) => r.type === 'Hourly').slice().reverse();
  const partial = 'var(--warning)';
  const items = hourly.map((r, i) => ({
    value: r.duration,
    color: r.status === 'Partial' ? partial : undefined,
    xLabel: i % 8 === 0 ? fmtTime(r.start) : '',
    tip: {
      title: when(r.start),
      rows: [
        { value: fmtDuration(r.duration), label: r.status, kind: 'rect', color: r.status === 'Partial' ? partial : 'var(--spm-series)' },
        { value: num(r.items), label: 'items changed' },
        { value: num(r.requests), label: 'requests' },
      ].concat(r.note ? [{ value: '', label: r.note }] : []),
    },
  }));

  return (
    <>
      <PageHead title="Scanner" />
      <div className="stat-row stat-row-page">
        <Stat label="Last run" value={fmtTime(last.start)}>
          <div className="stat-sub"><StatusTag tone={statusTone(last)}>{last.status} · {fmtDuration(last.duration)}</StatusTag></div>
        </Stat>
        <Stat label="Next run" value={fmtTime(data.nextRun)} sub="Hourly, with daily checks at 03:30" />
        <Stat label="Libraries tracked" value={num(sc.libraries.total)}
          sub={`${num(sc.libraries.ready)} up to date, ${sc.libraries.resync} resyncing (${pct(sc.libraries.resyncProgress)}), ${sc.libraries.gone} removed`} />
        <Stat label="SharePoint budget used today" value={pct(sc.ruToday / sc.ruBudget, 1)} sub={`${num(sc.ruToday)} of ${num(sc.ruBudget)} resource units`}>
          <Meter aria-label="Resource units used today" value={sc.ruToday} maxValue={sc.ruBudget} size="sm">
            <Meter.Track><Meter.Fill /></Meter.Track>
          </Meter>
        </Stat>
      </div>
      <div className="grid-2">
        <Panel title="Hourly run duration" sub="Last 48 hours">
          <ColumnChart items={items} height={168} label="Duration of the hourly runs in the last 48 hours" tickUnit={60}
            tickFormat={(v) => (v === 0 ? '0' : `${v / 60} min`)} />
        </Panel>
        <Panel title="Data freshness">
          <ul className="source-list">
            {sc.sources.map((src) => (
              <li key={src.label}>
                <span className="source-label">{src.label}</span>
                <span className="source-when num">{src.at ? when(src.at) : 'Not set'}</span>
                <span className="cell-sub">{src.cadence}</span>
              </li>
            ))}
          </ul>
        </Panel>
      </div>
      <div className="grid-2">
        <Panel title="Alert rules">
          <ul className="source-list">
            {ALERTS.map(([name, rule, cadence]) => (
              <li key={name}><span className="source-label">{name}</span><span>{rule}</span><span className="cell-sub">{cadence}</span></li>
            ))}
          </ul>
        </Panel>
        <Panel title="Thresholds">
          <dl className="thresholds">
            {THRESHOLD_ROWS.map(([term, value]) => [<dt key={`t-${term}`}>{term}</dt>, <dd key={`d-${term}`}>{value}</dd>])}
          </dl>
        </Panel>
      </div>
      {config.actions ? (
        <Panel title="Dashboard actions">
        {actions.log.length ? (
          <DataTable
            columns={[
              { key: 'at', label: 'When', render: (a) => when(a.at) },
              { key: 'by', label: 'By', render: (a) => a.by },
              { key: 'what', label: 'Action', render: (a) => (a.kind === 'merge'
                ? `Merge duplicates: replace ${num(a.count)} ${a.count === 1 ? 'copy' : 'copies'} with links`
                : `Move ${num(a.count)} ${a.count === 1 ? 'file' : 'files'} to the recycle bin`) },
              { key: 'res', label: 'Result', render: (a) => (a.kind === 'merge'
                ? `${num(a.moved)} replaced (${bytes(a.bytes)})${a.failed ? `, ${num(a.failed)} kept as they were` : ''}`
                : `${num(a.moved)} moved (${bytes(a.bytes)})${a.failed ? `, ${num(a.failed)} not moved` : ''}`) },
            ]}
            rows={actions.log} rowKey={(a) => `${+a.at}-${a.kind}-${a.count}`} caption="Dashboard actions" />
        ) : <EmptyState className="empty-note">No actions yet.</EmptyState>}
      </Panel>
      ) : null}
      <Panel title="Recent runs" flush>
        <DataTable
          columns={[
            { key: 'start', label: 'Started', render: (r) => when(r.start) },
            { key: 'type', label: 'Run', render: (r) => r.type },
            { key: 'status', label: 'Status', render: (r) => <StatusTag tone={statusTone(r)}>{r.status}</StatusTag> },
            { key: 'duration', label: 'Duration', align: 'r', render: (r) => fmtDuration(r.duration) },
            { key: 'items', label: 'Items', align: 'r', render: (r) => num(r.items) },
            { key: 'requests', label: 'Requests', align: 'r', render: (r) => num(r.requests) },
            { key: 'throttled', label: 'Throttled', align: 'r', render: (r) => num(r.throttled) },
            { key: 'note', label: 'Note', render: (r) => <span className="cell-sub">{r.note}</span> },
          ]}
          rows={data.runs.slice(0, 20)} rowKey={(r) => `${+r.start}-${r.type}`} caption="Recent scanner runs" />
      </Panel>
    </>
  );
}
