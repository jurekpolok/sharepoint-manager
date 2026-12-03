// Live data: reads the backend's read-only API (dashboard/backend) and builds the same shape as the sample data in
// mock.js, so the views don't need to know which they show. Column names are the scanner's (schemas/tables.json).

import { THRESHOLDS, GROWTH_MIN_DAYS } from './mock.js';

const DAY = 864e5;
const HOUR = 36e5;

export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

// App Service sometimes answers a burst of reads with a bare 5xx that never reached the app (right after a restart
// or a sign-in redirect). Reads are safe to repeat, so those are tried again twice before the page gives up.
const RETRY_MS = [1000, 3000];

async function get(path) {
  for (let attempt = 0; ; attempt += 1) {
    const response = await fetch(path, { credentials: 'same-origin', headers: { Accept: 'application/json' } });
    let body = null;
    try { body = await response.json(); } catch { /* an HTML error page from the platform */ }
    if (response.ok) return body;
    if (response.status >= 500 && !body?.error && attempt < RETRY_MS.length) {
      await new Promise((r) => setTimeout(r, RETRY_MS[attempt]));
      continue;
    }
    throw new ApiError(response.status, body?.error || `${path}: ${response.status}`);
  }
}

const TEMPLATE = { GROUP: 'Team site', STS: 'Team site', SITEPAGEPUBLISHING: 'Communication site', TEAMCHANNEL: 'Private channel' };
const date = (v) => (v ? new Date(v) : null);
const dayKey = (v) => String(v).slice(0, 10);
const daysSince = (d, now) => (d ? Math.max((now - d) / DAY, 0) : null);
const num = (v) => (v == null || v === '' ? 0 : Number(v));
const orNull = (v) => (v == null || v === '' ? null : Number(v));
// "Library / folder / subfolder" from the file's link: the part after the site and the library, without the file
// name. The link is the one the reader already gets to open the file; without it, the library alone.
const location = (library, webUrl, siteUrl) => {
  if (!webUrl || !siteUrl) return library;
  try {
    const sitePath = decodeURIComponent(new URL(siteUrl).pathname).replace(/\/+$/, '');
    const path = decodeURIComponent(new URL(webUrl).pathname);
    if (!path.startsWith(`${sitePath}/`)) return library;
    const folders = path.slice(sitePath.length + 1).split('/').slice(1, -1); // drop the library's own segment and the file
    return [library, ...folders].join(' / ');
  } catch {
    return library;
  }
};
const slugOf = (url) => (url || '').replace(/\/+$/, '').split('/').pop() || url;
// Links come from SharePoint. One that can't be parsed or decoded is shown as it is: it must not fail the whole page.
export const pathOf = (webUrl) => {
  try { return decodeURIComponent(new URL(webUrl).pathname); } catch { return webUrl; }
};
export const hostOf = (url) => {
  try { return new URL(url).host; } catch { return ''; }
};

export async function loadLive() {
  const [me, tenantApi, sitesApi, libsApi, binsApi, historyApi, snapshot, runsApi, ...windows] = await Promise.all([
    get('/api/me'), get('/api/tenant'), get('/api/sites'), get('/api/libraries'), get('/api/recycle-bins'),
    get('/api/storage-history'), get('/api/findings/snapshot'), get('/api/runs'),
    get('/api/changes?window=run'), get('/api/changes?window=d1'), get('/api/changes?window=d7'), get('/api/changes?window=d30'),
  ]);
  const now = new Date();

  // ---------- history: one point a day since the first sample ----------
  const dayKeys = [...new Set(historyApi.map((r) => dayKey(r.Day)))].sort();
  const dates = dayKeys.map((k) => new Date(`${k}T12:00:00Z`));
  const historyDays = Math.max(dates.length - 1, 0);
  const usedOn = new Map(); // site id → Map(day → bytes)
  for (const r of historyApi) {
    if (!usedOn.has(r.SiteId)) usedOn.set(r.SiteId, new Map());
    if (r.StorageUsedBytes != null) usedOn.get(r.SiteId).set(dayKey(r.Day), Number(r.StorageUsedBytes));
  }

  // ---------- sites and libraries ----------
  const binsBySite = new Map(binsApi.map((b) => [b.SiteId, b]));
  const libsBySite = new Map();
  const libraryName = new Map(); // drive id → library name
  const subsiteOf = new Map(); // drive id → its subsite's address, for libraries in subsites
  for (const l of libsApi) {
    libraryName.set(l.DriveId, l.LibraryName);
    if (l.SubsiteUrl) subsiteOf.set(l.DriveId, l.SubsiteUrl);
    if (!libsBySite.has(l.SiteId)) libsBySite.set(l.SiteId, []);
    const mode = l.VersionPolicyMode || (l.VersioningEnabled === false ? 'off' : 'manual');
    libsBySite.get(l.SiteId).push({
      id: l.DriveId,
      name: l.LibraryName + (l.SubsiteUrl ? ` (${slugOf(l.SubsiteUrl)})` : ''),
      system: mode === 'system',
      items: num(l.ItemCount),
      fileCount: num(l.FileCount),
      bytes: num(l.FileBytes),
      versionBytes: num(l.VersionBytes),
      versioning: { enabled: l.VersioningEnabled !== false, mode: l.VersioningEnabled === false && mode !== 'system' ? 'off' : mode, limit: num(l.MajorVersionLimit) },
      findingBytes: 0,
      findingCount: 0,
      scanState: l.ScanState || null,
    });
  }

  const sites = sitesApi.map((s) => {
    const bin = binsBySite.get(s.SiteId);
    const readable = bin?.Status === 'ok';
    const lastActivity = date(s.LastContentActivity);
    // Before a site's first sample its storage is taken as that first sample: a site added to the scope later
    // isn't growth (widening the scope from a few pilot sites to all sites would otherwise read as a day's growth).
    const samples = usedOn.get(s.SiteId);
    const first = dayKeys.map((k) => samples?.get(k)).find((v) => v != null) ?? 0;
    let last = first;
    const series = dayKeys.map((k) => (last = samples?.get(k) ?? last));
    // The layers must add up to what SharePoint counts. The file sizes and storage metrics can add up to more than
    // the site's storage used (on some sites several times more), so they are scaled down to fit.
    const total = num(s.StorageUsedBytes);
    const recycle = Math.min(num(s.RecycleBinBytes), total || Infinity);
    const listed = num(s.FileBytes) + num(s.VersionOverheadBytes);
    const fit = total && listed > total - recycle ? Math.max(total - recycle, 0) / listed : 1;
    const site = {
      id: s.SiteId,
      title: (s.SiteTitle || slugOf(s.SiteUrl)).trim(),
      slug: slugOf(s.SiteUrl),
      url: s.SiteUrl,
      template: TEMPLATE[s.Template] || s.Template || 'Site',
      groupConnected: Boolean(s.IsGroupConnected),
      lastActivity,
      lastActivityDays: daysSince(lastActivity, now) ?? Infinity,
      archived: ['recentlyArchived', 'fullyArchived', 'reactivating', 'configuredArchived', 'inventoryArchived', 'inventoryReactivating'].includes(s.ArchiveStatus),
      archiveStatus: s.ArchiveStatus,
      lastScannedAt: date(s.LastScannedAt),
      stale: Boolean(s.IsStale),
      empty: num(s.FileCount) === 0,
      createdDays: null, // not in the snapshot
      total,
      files: num(s.FileBytes) * fit,
      versions: num(s.VersionOverheadBytes) * fit,
      recycle,
      filesListed: num(s.FileBytes), // before scaling, when it differs
      layersScaled: fit < 1,
      recycleStatus: readable ? 'ok' : 'quota',
      recycleFirst: readable ? { bytes: num(bin.FirstStageBytes), items: num(bin.FirstStageItems), oldestDays: orNull(bin.FirstStageOldestDays) } : null,
      recycleSecond: readable ? { bytes: num(bin.SecondStageBytes), items: num(bin.SecondStageItems), oldestDays: orNull(bin.SecondStageOldestDays) } : null,
      fileCount: num(s.FileCount),
      fileTypes: Object.entries(s.FilesByType || {}).map(([key, t]) => ({ key, files: num(t.files), bytes: num(t.bytes) })).sort((a, b) => b.bytes - a.bytes),
      topExtensions: (s.TopExtensions || []).map((e) => ({ ext: e.ext, type: e.type, files: num(e.files), bytes: num(e.bytes) })),
      libraries: libsBySite.get(s.SiteId) || [],
      nonStandardLibraries: num(s.NonStandardLibraries),
      versionPolicy: { mode: s.SiteVersionPolicyMode || 'tenant', limit: num(s.SiteMajorVersionLimit) },
      growth24: orNull(s.Growth1dBytes) ?? 0,
      growth7: orNull(s.Growth7dBytes),
      growth30: orNull(s.Growth30dBytes),
      growthAnomaly: s.IsGrowthAnomaly === true ? { growth: num(s.Growth1dBytes), usual: num(s.GrowthUsualBytes) } : null,
      checksFailed: s.ChecksFailed || [],
      series,
      changes: {},
      categoryBytes: {},
      findingCount: 0,
    };
    return site;
  }).sort((a, b) => b.total - a.total);
  const siteById = new Map(sites.map((d) => [d.id, d]));

  // ---------- changes per period ----------
  const empty = () => ({ created: { count: 0, bytes: 0 }, modified: { count: 0, bytes: 0 }, deleted: { count: 0, bytes: 0 }, net: 0 });
  const [wRun, wD1, wD7, wD30] = windows;
  for (const [key, w] of [['run', wRun], ['d1', wD1], ['d7', wD7], ['d30', wD30]]) {
    for (const site of sites) site.changes[key] = empty();
    for (const r of w.bySite) {
      const site = siteById.get(r.SiteId);
      if (!site) continue;
      const c = {
        created: { count: num(r.CreatedCount), bytes: num(r.CreatedBytes) },
        modified: { count: num(r.ModifiedCount), bytes: num(r.ModifiedNetBytes) },
        deleted: { count: num(r.DeletedCount), bytes: num(r.DeletedBytes) },
      };
      c.net = c.created.bytes + c.modified.bytes - c.deleted.bytes;
      site.changes[key] = c;
    }
  }

  // ---------- flagged files ----------
  // The snapshot is last night's; a file closed since (deleted, moved, made smaller) has no row in the findings
  // table any more (StillFlagged false) and is left out of every list and count until the next snapshot drops it.
  const findings = snapshot.rows.filter((r) => r.StillFlagged !== false && !siteById.get(r.SiteId)?.archived).map((r) => {
    const types = r.Types || [];
    const modified = date(r.LastModified);
    const site = siteById.get(r.SiteId);
    return {
      id: `${r.DriveId}/${r.ItemId}`,
      driveId: r.DriveId,
      itemId: r.ItemId,
      siteId: r.SiteId,
      libraryId: r.DriveId,
      library: libraryName.get(r.DriveId) || 'Library',
      location: location(libraryName.get(r.DriveId) || 'Library', r.WebUrl, subsiteOf.get(r.DriveId) || site?.url),
      folderUrl: r.WebUrl ? r.WebUrl.slice(0, r.WebUrl.lastIndexOf('/')) : null, // the folder that holds the file
      // Ids only in the logs: the backend reads names from the findings table. No name: that table couldn't be read
      // (namesAvailable false), or the finding closed after the snapshot (StillFlagged false).
      name: r.FileName || (r.StillFlagged === false ? 'No longer flagged' : `Item ${String(r.ItemId).slice(-8)}`),
      nameMissing: !r.FileName,
      stillFlagged: r.StillFlagged ?? null,
      ext: (r.Extension || '').toLowerCase(),
      category: types.includes('Category') && r.Category ? r.Category : 'other',
      size: num(r.SizeBytes),
      modified,
      modifiedDays: daysSince(modified, now) ?? 0,
      firstSeen: date(r.FirstSeen),
      urlAsOf: date(r.UrlAsOf),
      webUrl: r.WebUrl || null,
      path: r.WebUrl ? pathOf(r.WebUrl) : `${site?.slug || ''} · ${r.ItemId}`,
      dupGroup: r.DuplicateGroup || null,
      isLarge: types.includes('LargeFile'),
      isCold: types.includes('ColdLarge'),
      versionHeavy: types.includes('VersionHeavy') ? { count: num(r.VersionCount), bytes: num(r.VersionBytes) } : null,
      approved: r.ApprovedUntil ? { until: date(r.ApprovedUntil), ref: r.ApprovalRef || '', reason: '' } : null,
    };
  });
  const findingsById = new Map(findings.map((f) => [f.id, f]));
  const findingsBySite = new Map();
  for (const f of findings) {
    if (!findingsBySite.has(f.siteId)) findingsBySite.set(f.siteId, []);
    findingsBySite.get(f.siteId).push(f);
    const site = siteById.get(f.siteId);
    if (site) {
      site.findingCount += 1;
      site.categoryBytes[f.category] = (site.categoryBytes[f.category] || 0) + f.size;
      const lib = site.libraries.find((l) => l.id === f.driveId);
      if (lib) { lib.findingBytes += f.size; lib.findingCount += 1; }
    }
  }
  // Large uploads: a "Created" file event at or above the alert size marks its finding.
  for (const e of wD30.events) {
    const f = findingsById.get(`${e.DriveId}/${e.ItemId}`);
    if (f && e.EventType === 'Created' && num(e.SizeBytes) >= THRESHOLDS.alertUpload) {
      f.uploaded = true;
      f.modified = date(e.TimeGenerated);
      f.modifiedDays = daysSince(f.modified, now);
    }
  }

  // ---------- duplicates: same content hash and size, from the findings ----------
  const groups = new Map();
  for (const f of findings) {
    if (!f.dupGroup) continue;
    if (!groups.has(f.dupGroup)) groups.set(f.dupGroup, { id: f.dupGroup, size: f.size, category: f.category, copies: [] });
    groups.get(f.dupGroup).copies.push(f.id);
  }
  const duplicates = [...groups.values()].filter((g) => g.copies.length > 1);
  for (const g of duplicates) g.wasted = g.size * (g.copies.length - 1);
  duplicates.sort((a, b) => b.wasted - a.wasted);

  // ---------- tenant ----------
  const t = tenantApi.current || {};
  const scanned = sites.reduce((a, d) => a + d.total, 0);
  const used = num(t.UsedBytes) || scanned;
  const share = (d, part) => (d.total ? d[part] / d.total : 0);
  const series = { files: [], versions: [], recycle: [] };
  // The layers over time use each site's shares today: the hourly samples hold the total only.
  dayKeys.forEach((_, i) => {
    series.files.push(sites.reduce((a, d) => a + d.series[i] * share(d, 'files'), 0));
    series.versions.push(sites.reduce((a, d) => a + d.series[i] * (1 - share(d, 'files') - share(d, 'recycle')), 0));
    series.recycle.push(sites.reduce((a, d) => a + d.series[i] * share(d, 'recycle'), 0));
  });
  const totals = dayKeys.map((_, i) => sites.reduce((a, d) => a + d.series[i], 0));
  const rateDays = Math.min(historyDays, 30);
  const dailyRate = historyDays >= 7 ? (totals[historyDays] - totals[historyDays - rateDays]) / rateDays : null;
  const quota = orNull(t.QuotaBytes);
  const forecast = (target) => (quota && dailyRate > 0 ? (target - used) / dailyRate : quota && dailyRate != null ? Infinity : null);
  const allReadable = sites.length > 0 && sites.every((d) => d.recycleStatus === 'ok');
  const tenant = {
    quota,
    quotaConfirmed: date(t.QuotaConfirmedDate),
    used,
    unscanned: Math.max(used - scanned, 0), // sites outside the scan scope
    sitesRead: num(t.SitesRead),
    sitesNotRead: num(t.SitesNotRead),
    complete: t.IsComplete !== false,
    recycleStatus: allReadable ? 'ok' : 'quota',
    files: sites.reduce((a, d) => a + d.files, 0),
    versions: sites.reduce((a, d) => a + d.versions, 0),
    recycle: sites.reduce((a, d) => a + d.recycle, 0),
    recycleFirst: allReadable ? { bytes: num(t.RecycleFirstStageBytes), items: sites.reduce((a, d) => a + d.recycleFirst.items, 0) } : null,
    recycleSecond: allReadable ? { bytes: num(t.RecycleSecondStageBytes), items: sites.reduce((a, d) => a + d.recycleSecond.items, 0) } : null,
    dates,
    series,
    dailyRate,
    daysTo90: quota ? forecast(quota * THRESHOLDS.tenantAlert) : null,
    daysToFull: quota ? forecast(quota) : null,
  };

  // ---------- scanner runs ----------
  const runs = runsApi.map((r) => ({
    start: date(r.TimeGenerated),
    type: r.RunType,
    status: r.Status,
    duration: num(r.DurationSec),
    libraries: num(r.LibrariesProcessed),
    items: num(r.ItemsProcessed),
    requests: num(r.Requests),
    ru: num(r.EstimatedRU),
    throttled: num(r.Throttled),
    resyncs: num(r.LibrariesResync),
    note: r.Notes || '',
  }));
  const lastRun = runs[0]?.start ?? now;
  const lastHourly = runs.find((r) => r.type === 'Hourly')?.start ?? null;
  const lastDaily = runs.find((r) => r.type === 'Daily')?.start ?? null;
  const midnight = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate()));
  const allLibs = sites.flatMap((d) => d.libraries);
  const nextRun = new Date(Math.ceil((+lastRun + 1) / HOUR) * HOUR + 5 * 60e3);

  return {
    source: 'live',
    tenantHost: hostOf(sites[0]?.url),
    me,
    // Buttons only for SPM.Operator on the dashboard app. The operator app checks its own SPM.Operator again at sign-in.
    actionsEnabled: me.actions === true && Array.isArray(me.roles) && me.roles.includes('SPM.Operator'),
    // The backend has the operator app: files can be moved, by operators only.
    actionsOn: me.actions === true,
    namesInLogs: me.namesInLogs !== false,
    now,
    archiveInventoryCapturedAt: date(runsApi.find((r) => r.ArchiveInventoryCapturedAt)?.ArchiveInventoryCapturedAt),
    lastRun,
    nextRun: nextRun < now ? new Date(+nextRun + HOUR) : nextRun,
    baseline: dates[0] ?? now,
    historyDays,
    growthMinDays: GROWTH_MIN_DAYS,
    namesAvailable: snapshot.namesAvailable,
    snapshotTruncated: snapshot.truncated ? snapshot.limit : null,
    tenant,
    sites,
    siteById,
    findings,
    findingsById,
    findingsBySite,
    duplicates,
    massEvents: [], // mass deletes are a Sentinel analytics rule, not a scanner table
    runs,
    scanner: {
      ruToday: runs.filter((r) => r.start >= midnight).reduce((a, r) => a + r.ru, 0),
      ruBudget: 1_200_000,
      libraries: {
        total: allLibs.length,
        ready: allLibs.filter((l) => l.scanState === 'ready' || l.system).length,
        resync: runs[0]?.resyncs ?? 0,
        gone: 0,
        resyncProgress: null,
      },
      sources: [
        { label: 'File changes (Graph delta)', at: lastHourly, cadence: 'Every hour' },
        { label: 'Site storage samples', at: lastHourly, cadence: 'Every hour' },
        { label: 'Site settings, version limits, recycle bins', at: lastDaily, cadence: 'Daily' },
        { label: 'Duplicates and findings snapshot', at: lastDaily, cadence: 'Daily' },
        { label: 'Tenant quota (entered manually)', at: tenant.quotaConfirmed, cadence: 'Confirm every 90 days' },
      ],
    },
  };
}
