// Overview: tenant storage against the quota, what needs attention, the trend since the first scan, activity and
// composition. Handles a deployment with no quota set, an incomplete tenant total and a short history.

import { Card, Disclosure, EmptyState, Link } from '@heroui/react';
import { data } from '../data/index.js';
import { THRESHOLDS, CATEGORIES } from '../data/mock.js';
import {
  DAY, C, tenant, sites, findings, duplicates, sum, unexpected, largeFiles, coldFiles, versionHeavy, staleSites,
  offStandard, wastedBytes, catTotals, siteSegments, binReadable, readableBins, GROWTH_PERIODS, historySince, historyTitle, HISTORY_DAYS,
} from '../lib/derived.js';
import { bytes, signedBytes, num, pct, fmtDate, fmtDay, fmtMonthYear, fmtTime } from '../lib/format.js';
import { go, siteHref } from '../lib/router.js';
import { update, useStore } from '../lib/store.js';
import { AreaChart, BarList, InlineLegend, MiniStrata, Strata, StorageRing } from '../components/charts.jsx';
import { DataTable, FileName, PageHead, Panel, Segmented, StatusTag, Tip, TruncatedNotice } from '../components/ui.jsx';
import { Icon } from '../components/Icon.jsx';

const CHANGE_LABEL = { created: 'New files', modified: 'Changed files', deleted: 'Deleted files' };

const atLeast = tenant.complete ? '' : 'at least ';

// Some sites couldn't be read: the total is a floor. Said once, as a flag, instead of on every figure.
function NotReadTag() {
  if (tenant.complete) return null;
  return (
    <Tip content={`${num(tenant.sitesNotRead)} of ${num(tenant.sitesRead + tenant.sitesNotRead)} sites could not be read, so the real total is higher than shown.`}>
      <StatusTag tone="warning">{num(tenant.sitesNotRead)} sites not read</StatusTag>
    </Tip>
  );
}

// No quota set: the used storage alone, with how to set the quota.
function HeroNoQuota() {
  const segs = siteSegments(tenant);
  return (
    <Card className="spm-panel hero">
      <div className="hero-figure">
        <p className="eyebrow">Tenant storage</p>
        <p className="hero-value">{bytes(tenant.used)}</p>
        <p className="hero-sub">used · no quota set</p>
        <div className="hero-tags"><NotReadTag /></div>
      </div>
      <div className="hero-strata">
        <Strata segments={segs} used={tenant.used} label={`Tenant storage: ${atLeast}${bytes(tenant.used)} used`} />
        <p className="forecast-none">Set <span className="mono">SPM_TENANT_QUOTA_BYTES</span> (the total from the SharePoint admin center) to see the share used, the 80% and 90% lines and when storage runs out.</p>
      </div>
    </Card>
  );
}

// The trend as one tag: the growth a month, with the dates in its popup and on the bar's 80% and 90% flags.
function TrendTag({ full, alert }) {
  if (tenant.dailyRate == null) {
    return <Tip content={`A forecast needs 7 days of history. History since ${historySince()}.`}><StatusTag tone="neutral">Forecast after 7 days</StatusTag></Tip>;
  }
  const perMonth = <span className="num">{signedBytes(tenant.dailyRate * 30)} a month</span>;
  if (!full) return <Tip content="Not growing at the current rate."><StatusTag tone="flat">{perMonth}</StatusTag></Tip>;
  const tip = alert ? `At this rate: 90% around ${fmtDate(alert)}, full around ${fmtDate(full)}.` : `Past the 90% alert. At this rate, full around ${fmtDate(full)}.`;
  return <Tip content={tip}><StatusTag tone="trend">{perMonth}</StatusTag></Tip>;
}

function Hero() {
  if (!tenant.quota) return <HeroNoQuota />;
  const share = tenant.used / tenant.quota;
  const tone = share >= THRESHOLDS.tenantAlert ? 'danger' : share >= THRESHOLDS.tenantWarn ? 'warning' : 'success';
  const toneText = { danger: 'Above the 90% alert threshold', warning: 'Above the 80% warning threshold', success: 'Below the 80% warning threshold' }[tone];
  // When a line is reached at the current rate; null when it is passed or storage isn't growing.
  const reach = (at) => (tenant.dailyRate > 0 && share < at ? new Date(+data.now + ((at * tenant.quota - tenant.used) / tenant.dailyRate) * DAY) : null);
  const when = (at) => (share >= at ? 'passed' : reach(at) ? fmtMonthYear(reach(at)) : 'not at this rate');
  const steps = [['80%', THRESHOLDS.tenantWarn, 'warn'], ['90%', THRESHOLDS.tenantAlert, 'alert'], ['Full', 1, 'full']];
  return (
    <Card className="spm-panel hero">
      <p className="eyebrow">Tenant storage</p>
      <StorageRing segments={siteSegments(tenant)} capacity={tenant.quota} tone={tone}
        ticks={[{ at: THRESHOLDS.tenantWarn, tone: 'warn' }, { at: THRESHOLDS.tenantAlert, tone: 'alert' }]}
        label={`Tenant storage: ${atLeast}${pct(share)} of the quota used, ${bytes(tenant.used)} of ${bytes(tenant.quota)}. ${toneText}.`}>
        <Tip content={`${toneText}. Quota entered ${fmtDate(tenant.quotaConfirmed)}.`}>
          <span className="storage-ring-value num">{pct(share)}</span>
        </Tip>
        <span className="storage-ring-sub num">{bytes(tenant.used)} of {bytes(tenant.quota)}</span>
      </StorageRing>
      {tenant.dailyRate != null ? (
        <dl className="milestones" aria-label="When storage reaches each line at the current rate">
          {steps.map(([name, at, t]) => (
            <div key={name} className={`milestone tone-${t} ${share >= at ? 'passed' : ''}`}>
              <dt>{name}</dt>
              <dd className="num">{when(at)}</dd>
            </div>
          ))}
        </dl>
      ) : null}
      <div className="hero-tags">
        <TrendTag full={reach(1)} alert={reach(THRESHOLDS.tenantAlert)} />
        <NotReadTag />
      </div>
    </Card>
  );
}

function Attention() {
  const rows = [
    { href: '#/files?type=unexpected', icon: 'flag', label: 'Files that likely don’t belong', main: `${num(unexpected.length)} files`, minor: bytes(sum(unexpected, (f) => f.size)) },
    { href: '#/files?type=large', icon: 'hard_drive', label: 'Very large files', main: `${num(largeFiles.length)} files`, minor: bytes(sum(largeFiles, (f) => f.size)) },
    { href: '#/duplicates', icon: 'content_copy', label: 'Likely duplicates', main: `${num(duplicates.length)} groups`, minor: `${bytes(wastedBytes)} in extra copies` },
    { href: '#/files?type=cold', icon: 'hourglass', label: 'Old large files', main: `${num(coldFiles.length)} files`, minor: bytes(sum(coldFiles, (f) => f.size)) },
    { href: '#/files?type=versions', icon: 'layers', label: 'Files with many old versions', main: `${num(versionHeavy.length)} files`, minor: `${bytes(sum(versionHeavy, (f) => f.versionHeavy.bytes))} in old versions` },
    binReadable(tenant)
      ? { href: '#/recycle', icon: 'delete', label: 'Recycle bins', main: `${bytes(tenant.recycleFirst.bytes)} counted`, minor: `+ ${bytes(tenant.recycleSecond.bytes)} in the second stage` }
      : { href: '#/recycle', icon: 'delete', label: 'Recycle bins', main: bytes(tenant.recycle), minor: `site quotas · ${num(readableBins.length)} of ${num(sites.length)} read by stage` },
    { href: '#/governance?tab=stale', icon: 'bedtime', label: 'Stale sites', main: `${num(staleSites.length)} sites`, minor: bytes(sum(staleSites, (d) => d.total)) },
    { href: '#/governance?tab=versions', icon: 'rule', label: 'Libraries off the version standard', main: `${num(offStandard.length)} libraries`, minor: `in ${num(new Set(offStandard.map((l) => l.site.id)).size)} sites` },
  ];
  return (
    <ul className="ledger">
      {rows.map((r) => (
        <li key={r.href}>
          <a className="ledger-row" href={r.href}>
            <span className="ledger-icon"><Icon name={r.icon} /></span>
            <span className="ledger-text"><span className="ledger-label">{r.label}</span></span>
            <span className="ledger-fig"><span className="ledger-main num">{r.main}</span><span className="ledger-minor num">{r.minor}</span></span>
            <Icon name="chevron_right" size="xs" />
          </a>
        </li>
      ))}
    </ul>
  );
}

function Trend() {
  const series = [
    { label: 'Current files', values: tenant.series.files, color: C.files },
    { label: 'Version history', values: tenant.series.versions, color: C.versions },
    { label: siteSegments(tenant)[2].label, values: tenant.series.recycle, color: C.bin },
  ];
  const step = HISTORY_DAYS > 30 ? 14 : HISTORY_DAYS > 10 ? 7 : 1;
  const weekly = tenant.dates.map((d, i) => ({ d, i })).filter(({ i }) => (tenant.dates.length - 1 - i) % step === 0);
  return (
    <>
      <AreaChart dates={tenant.dates} series={series} height={268}
        refLines={tenant.quota ? [{ value: tenant.quota, label: `Quota ${bytes(tenant.quota)}` }, { value: tenant.quota * THRESHOLDS.tenantAlert, label: '90% alert', tone: 'alert' }] : []}
        label={`Tenant storage ${historyTitle('').trim()}, by type${tenant.quota ? ', with the quota and the 90% alert line' : ''}`} />
      <InlineLegend segments={siteSegments(tenant).slice(0, 3)} />
      {tenant.unscanned > 0 ? <p className="cell-sub">Scanned sites only, each from the day it was first scanned.</p> : null}
      <div className="table-twin">
        <Disclosure>
          <Disclosure.Heading>
            <Disclosure.Trigger>Show as table<Disclosure.Indicator /></Disclosure.Trigger>
          </Disclosure.Heading>
          <Disclosure.Content>
            <Disclosure.Body>
              <DataTable rows={weekly} rowKey={(r) => r.i} caption={step === 1 ? 'Tenant storage per day' : `Tenant storage every ${step} days`}
                columns={[
                  { key: 'date', label: 'Date', render: (r) => fmtDate(r.d) },
                  { key: 'files', label: 'Current files', align: 'r', render: (r) => bytes(tenant.series.files[r.i]) },
                  { key: 'versions', label: 'Version history', align: 'r', render: (r) => bytes(tenant.series.versions[r.i]) },
                  { key: 'bin', label: 'Recycle bins', align: 'r', render: (r) => bytes(tenant.series.recycle[r.i]) },
                  { key: 'total', label: 'Total', align: 'r', render: (r) => bytes(tenant.series.files[r.i] + tenant.series.versions[r.i] + tenant.series.recycle[r.i]) },
                ]} />
            </Disclosure.Body>
          </Disclosure.Content>
        </Disclosure>
      </div>
    </>
  );
}

function Activity({ period: wanted }) {
  // Only the periods the history covers; with less than 7 days, the activity of the days there are.
  const period = GROWTH_PERIODS.find((p) => p.value === wanted)?.value ?? GROWTH_PERIODS[0]?.value ?? null;
  const windowKey = period === 'growth30' ? 'd30' : 'd7';
  const windowDays = period === 'growth30' ? 30 : 7;
  const growers = period ? [...sites].sort((a, b) => b[period] - a[period]).slice(0, 8) : [];
  const changes = ['created', 'modified', 'deleted'].map((k) => ({ k, count: sum(sites, (d) => d.changes[windowKey][k].count), bytes: sum(sites, (d) => d.changes[windowKey][k].bytes) }));
  const uploads = findings.filter((f) => f.uploaded && f.modifiedDays <= windowDays).sort((a, b) => a.modifiedDays - b.modifiedDays);
  return (
    <section className="section">
      <header className="section-head">
        <h2 className="section-title">Activity</h2>
        {GROWTH_PERIODS.length > 1 ? (
          <Segmented label="Activity period" options={GROWTH_PERIODS.map((p) => ({ value: p.value, label: `Last ${p.label}` }))}
            value={period} onChange={(v) => update((s) => { s.ui.overviewPeriod = v; })} />
        ) : <span className="cell-sub">{GROWTH_PERIODS.length ? 'Last 7 days' : `Since ${historySince()}`}{HISTORY_DAYS < 30 ? ` · 30-day figures from ${num(30 - HISTORY_DAYS)} more days of history` : ''}</span>}
      </header>
      <div className="grid-2">
        <Panel title="Fastest-growing sites">
          {period ? (
            <BarList label="Fastest-growing sites" onSelect={(d) => go(siteHref(d.site))}
              items={growers.map((d) => ({ key: d.id, label: d.title, sub: d.template, value: Math.max(d[period], 0), display: signedBytes(d[period]), tip: `${pct(d[period] / Math.max(d.total - d[period], 1), 1)} growth`, site: d }))} />
          ) : <EmptyState className="empty-note">Growth needs 7 days of history. History since {historySince()}.</EmptyState>}
        </Panel>
        <Panel title="Changes"
          action={<Link className="card-link" href="#/changes">All changes</Link>}>
          <div className="stat-row">
            {changes.map((c) => (
              <div className="stat" key={c.k}>
                <p className="stat-label">{CHANGE_LABEL[c.k]}</p>
                <p className="stat-value">{num(c.count)}</p>
                <p className="stat-sub num">{c.k === 'modified' ? `${signedBytes(c.bytes)} net` : bytes(c.bytes)}</p>
              </div>
            ))}
          </div>
          <h3 className="subhead">Uploads of {bytes(THRESHOLDS.alertUpload)} or more</h3>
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
          ) : <EmptyState className="empty-note">No large uploads.</EmptyState>}
        </Panel>
      </div>
    </section>
  );
}

function Composition() {
  const categoryRows = CATEGORIES.map((c) => ({ key: c.key, label: c.label, sub: `${num(catTotals[c.key].count)} files · ${c.exts}`, value: catTotals[c.key].bytes, tip: `${num(catTotals[c.key].count)} files` }))
    .sort((a, b) => b.value - a.value);
  const biggest = [...sites].sort((a, b) => b.total - a.total).slice(0, 8);
  return (
    <section className="section">
      <header className="section-head"><h2 className="section-title">Composition</h2></header>
      <div className="grid-2">
        <Panel title="Files that likely don’t belong, by type">
          <BarList items={categoryRows} label="Flagged files by type" onSelect={(d) => go(`#/files?type=${d.key}`)} />
        </Panel>
        <Panel title="Largest sites" action={<Link className="card-link" href="#/sites">All sites</Link>}>
          <ol className="size-list">
            {biggest.map((d) => (
              <li key={d.id}>
                <button type="button" className="size-row" onClick={() => go(siteHref(d))}>
                  <span className="size-name">{d.title}</span>
                  <MiniStrata segments={siteSegments(d)} max={biggest[0].total} shareOf="the site" label={`${d.title}: ${bytes(d.files)} files, ${bytes(d.versions)} versions, ${bytes(d.recycle)} ${siteSegments(d)[2].label.toLowerCase()}`} />
                  <span className="num size-val">{bytes(d.total)}</span>
                </button>
              </li>
            ))}
          </ol>
        </Panel>
      </div>
    </section>
  );
}

export default function Overview() {
  const { ui } = useStore();
  return (
    <>
      <PageHead title="Overview" lede={`${num(sites.length)} SharePoint sites · scanned ${fmtTime(data.lastRun)} today`} />
      <TruncatedNotice />
      <div className="grid-top">
        <Hero />
        <Panel title="Needs attention"><Attention /></Panel>
        <Panel title={historyTitle('Storage')} className="top-trend"><Trend /></Panel>
      </div>
      <Activity period={ui.overviewPeriod} />
      <Composition />
    </>
  );
}
