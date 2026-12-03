// Lists and figures derived once from the sample data, shared by the views.

import { data } from '../data/index.js';
import { THRESHOLDS, CATEGORIES, GROWTH_MIN_DAYS } from '../data/mock.js';
import { fmtDate, num } from './format.js';

export const DAY = 864e5;
export const PAGE_SIZE = 50;
export const MAX_PER_ACTION = 50;
export const TYPE_TO_CONFIRM = 10;
export const TENANT_NAME = 'contoso';
export const C = { files: 'var(--spm-strata-files)', versions: 'var(--spm-strata-versions)', bin: 'var(--spm-strata-bin)' };
// Only the first stage counts toward storage. The second stage is shown beside it, never inside the storage total.
export const BIN = { first: 'var(--spm-bin-first)', second: 'var(--spm-bin-second)' };

export const { tenant, sites, findings, duplicates, siteById } = data;
export const activeSites = sites.filter((site) => !site.archived);

export const sum = (arr, fn) => arr.reduce((a, d) => a + fn(d), 0);
export const counted = findings.filter((f) => !f.approved); // approved exceptions (check C4) don't count
export const unexpected = counted.filter((f) => f.category !== 'other');
export const largeFiles = counted.filter((f) => f.isLarge);
export const coldFiles = counted.filter((f) => f.isCold);
export const versionHeavy = counted.filter((f) => f.versionHeavy);
export const maxSiteTotal = Math.max(...sites.map((d) => d.total));
// System libraries (Site Assets, Style Library, Form Templates) are left out of every count.
export const userLibs = (site) => site.libraries.filter((l) => !l.system);
export const libraries = activeSites.flatMap((site) => userLibs(site).map((lib) => ({ ...lib, site })));
const isStandard = (v) => v.mode === 'manual' && v.limit === THRESHOLDS.versionStandard;
export const offStandard = libraries.filter((l) => !isStandard(l.versioning));
export const staleSites = activeSites.filter((d) => d.lastActivityDays > THRESHOLDS.staleDays);
export const emptySites = activeSites.filter((d) => d.empty);
export const inactiveChannels = staleSites.filter((d) => !d.empty && d.template === 'Private channel'); // can't be archived
export const archiveCandidates = staleSites.filter((d) => !d.empty && !inactiveChannels.includes(d)).sort((a, b) => b.total - a.total);
export const largeLibraries = libraries.filter((l) => l.items >= THRESHOLDS.largeLibrary);
export const wastedBytes = sum(duplicates, (g) => g.wasted);
export const catTotals = Object.fromEntries(CATEGORIES.map((c) => [c.key, { bytes: 0, count: 0 }]));
for (const f of unexpected) {
  catTotals[f.category].bytes += f.size;
  catTotals[f.category].count += 1;
}

// History: only the days since the first scan exist.
export const HISTORY_DAYS = data.historyDays;
export const hasDays = (days) => HISTORY_DAYS >= days;
export const historySince = () => fmtDate(tenant.dates[0]);
export const historyTitle = (what) => (hasDays(90) ? `${what} over 90 days` : `${what} since ${historySince()}`);
export const anomalyPending = !hasDays(GROWTH_MIN_DAYS);
export const GROWTH_PERIODS = [{ value: 'growth7', label: '7 days', days: 7 }, { value: 'growth30', label: '30 days', days: 30 }].filter((p) => hasDays(p.days));

// Recycle bins: 'ok' sites were read by stage; the others ('quota') have one figure from the site quota.
export const binReadable = (d) => d.recycleStatus === 'ok';
const binLayer = (d, many) => (binReadable(d) ? `Recycle bin${many ? 's' : ''} (first stage)` : `Recycle bin${many ? 's' : ''} (site quota${many ? 's' : ''})`);
export const siteSegments = (site) => [
  { label: 'Current files', value: site.files, color: C.files },
  { label: 'Version history', value: site.versions, color: C.versions },
  { label: binLayer(site, site === tenant), value: site.recycle, color: C.bin },
  // The tenant total covers every site; the layers only the scanned ones.
  ...(site.unscanned > 0 ? [{ label: 'Sites not scanned', value: site.unscanned, color: 'var(--spm-deemph)' }] : []),
];
export const binSegments = (d) => (binReadable(d) ? [
  { label: 'First stage (counts toward storage)', value: d.recycleFirst.bytes, color: BIN.first },
  { label: 'Second stage (not counted)', value: d.recycleSecond.bytes, color: BIN.second },
] : [{ label: 'Site quota (stages unknown)', value: d.recycle, color: BIN.first }]);
export const binTotal = (d) => (binReadable(d) ? d.recycleFirst.bytes + d.recycleSecond.bytes : d.recycle);
export const readableBins = activeSites.filter(binReadable);
export const recycleSites = activeSites.filter((d) => binTotal(d) > 0).sort((a, b) => binTotal(b) - binTotal(a));

// The limit a site gives new libraries. 'tenant' follows the organisation's limit, which only an admin can read.
export const siteLimitOff = (p) => p.mode !== 'tenant' && !isStandard(p);
export function siteLimitCheck(p) {
  if (p.mode === 'tenant') return ['neutral', 'Organisation limit', 'New libraries follow the organisation’s limit.'];
  if (isStandard(p)) return ['success', 'Site version limit', `New libraries keep ${THRESHOLDS.versionStandard} major versions.`];
  return ['warning', 'Site limit off the standard', p.mode === 'automatic' ? 'New libraries get automatic limits.' : `New libraries keep ${num(p.limit)} major versions, not ${THRESHOLDS.versionStandard}.`];
}

// Sort rows by a column's sort function. state: { sort: column key, dir: 1 | -1 }.
export function sortRows(rows, columns, state) {
  const col = columns.find((c) => c.key === state.sort);
  if (!col || !col.sort) return rows;
  return [...rows].sort((a, b) => {
    const va = col.sort(a);
    const vb = col.sort(b);
    return (va < vb ? -1 : va > vb ? 1 : 0) * state.dir;
  });
}

export const pageOf = (rows, page) => rows.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE);
