// Sample data for the dashboard prototype.
// A fictional tenant (contoso): no real sites, files or people. Deterministic, so every load shows the same numbers.
// The shapes follow what the real API will serve from the SPM_* tables (docs/architecture.md §5).

import { MB, GB, TB } from '../lib/format.js';

export const LAST_RUN = new Date('2026-10-26T13:05:00Z');
export const NOW = new Date('2026-10-26T13:07:00Z');
const DAY = 864e5;
const HOUR = 36e5;
const DAYS = 90; // history generated for trend charts; SAMPLE.historyDays of it is shown

// Sample switches in the query string (before the #), to see the states a real deployment goes through:
//   ?history=90     days of daily snapshots (default 9, a new deployment; growth checks need 7, 14 and 30)
//   ?quota=unknown  no tenant quota set yet (SPM_TENANT_QUOTA_BYTES empty)
//   ?bins=readable  every recycle bin readable by stage (default: most sized from the site quota only)
const SWITCHES = new URLSearchParams(typeof location === 'undefined' ? '' : location.search);
export const SAMPLE = {
  historyDays: Math.min(DAYS, Math.max(2, Math.round(Number(SWITCHES.get('history')) || 9))),
  quotaKnown: SWITCHES.get('quota') !== 'unknown',
  binsReadable: SWITCHES.get('bins') === 'readable',
};
// The first full scan: the oldest snapshot there is.
const BASELINE = new Date(Date.UTC(2026, 9, 26, 21, 5) - (SAMPLE.historyDays + 1) * DAY);
export const GROWTH_MIN_DAYS = 14; // check C7 needs this many daily runs (scanner GROWTH_MIN_DAYS)

export const THRESHOLDS = {
  largeFile: 2 * GB,
  alertUpload: 5 * GB,
  siteGrowth24h: 20 * GB,
  fastGrowth7d: 10 * GB,
  staleDays: 183,
  duplicateMin: 50 * MB,
  coldDays: 730,
  coldMin: 100 * MB,
  tenantWarn: 0.8,
  tenantAlert: 0.9,
  versionStandard: 10,
  versionHeavyFile: 2 * GB,
  largeLibrary: 100_000,
  massDelete: 500,
};

// Microsoft's US list prices per GB a month (Learn, 2026-10-28): storage beyond the quota on pay-as-you-go (in
// preview), and Microsoft 365 Archive. Your agreement may differ: check before using them in a decision.
export const PRICES = { checked: new Date('2026-10-28T12:00:00Z'), extraStorage: 0.2, archive: 0.05 };

export const CATEGORIES = [
  { key: 'video', label: 'Video', exts: 'mp4, mov, mxf, avi, mkv, m4v, wmv' },
  { key: 'audio', label: 'Raw audio', exts: 'wav, aif, aiff' },
  { key: 'diskimage', label: 'Disk image', exts: 'iso, dmg, vhd, vhdx, vmdk' },
  { key: 'archive', label: 'Archive', exts: 'zip, 7z, rar, tar, gz' },
  { key: 'mailbox', label: 'Mailbox', exts: 'pst, ost' },
  { key: 'executable', label: 'Executable', exts: 'exe, msi, dll, bat, ps1, pkg' },
];
export const CATEGORY_LABEL = Object.fromEntries([...CATEGORIES.map((c) => [c.key, c.label]), ['other', 'Other']]);

// What every file is, as the scanner counts it per library (spm/classify.py FILE_TYPES). Unlike CATEGORIES these flag
// nothing. Extensions outside the lists count as "other".
export const FILE_TYPES = [
  { key: 'documents', label: 'Documents', exts: ['docx', 'doc', 'txt', 'rtf', 'odt', 'md'] },
  { key: 'spreadsheets', label: 'Spreadsheets', exts: ['xlsx', 'xls', 'csv', 'xlsm', 'ods'] },
  { key: 'presentations', label: 'Presentations', exts: ['pptx', 'ppt', 'ppsx', 'key'] },
  { key: 'pdf', label: 'PDF', exts: ['pdf'] },
  { key: 'images', label: 'Images', exts: ['jpg', 'jpeg', 'png', 'heic', 'tif', 'tiff', 'gif', 'cr2', 'nef', 'dng'] },
  { key: 'design', label: 'Design and project files', exts: ['psd', 'psb', 'ai', 'indd', 'eps', 'prproj', 'aep'] },
  { key: 'video', label: 'Video', exts: ['mp4', 'mov', 'mxf', 'avi', 'mkv', 'm4v', 'wmv', 'webm'] },
  { key: 'audio', label: 'Audio', exts: ['wav', 'aif', 'aiff', 'mp3', 'm4a', 'flac'] },
  { key: 'archives', label: 'Archives', exts: ['zip', '7z', 'rar', 'tar', 'gz', 'tgz'] },
  { key: 'diskimages', label: 'Disk images', exts: ['iso', 'dmg', 'vhd', 'vhdx', 'vmdk'] },
  { key: 'email', label: 'Email and mailboxes', exts: ['pst', 'ost', 'msg', 'eml'] },
  { key: 'executables', label: 'Executables', exts: ['exe', 'msi', 'dll', 'bat', 'cmd', 'ps1', 'pkg'] },
  { key: 'code', label: 'Web and code', exts: ['json', 'html', 'js', 'xml', 'css', 'py', 'sql'] },
  { key: 'onenote', label: 'OneNote', exts: ['one', 'onetoc2'] },
  { key: 'other', label: 'Other', exts: [] },
];
export const FILE_TYPE_LABEL = Object.fromEntries(FILE_TYPES.map((t) => [t.key, t.label]));
const TYPE_OF_EXT = new Map(FILE_TYPES.flatMap((t) => t.exts.map((e) => [e, t.key])));
export const typeOfExt = (ext) => TYPE_OF_EXT.get(ext) ?? 'other';

// ---------- deterministic randomness ----------
function mulberry32(seed) {
  return () => {
    seed |= 0;
    seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
const rnd = mulberry32(20261026);
const between = (a, b) => a + rnd() * (b - a);
const int = (a, b) => Math.floor(between(a, b + 1));
const pick = (arr) => arr[Math.floor(rnd() * arr.length)];
const chance = (p) => rnd() < p;
function gauss() {
  let u = 0;
  let v = 0;
  while (!u) u = rnd();
  while (!v) v = rnd();
  return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v);
}
const logn = (median, sigma) => median * Math.exp(sigma * gauss());
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const pad2 = (n) => String(n).padStart(2, '0');
const slugify = (t) => t.toLowerCase().normalize('NFKD').replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
const ago = (days) => new Date(NOW.getTime() - days * DAY);

// A second stream for the file-type mix, so adding it left every other sample number unchanged.
const typeRnd = mulberry32(20261027);
const typeBetween = (a, b) => a + typeRnd() * (b - a);

// ---------- site profiles ----------
const PROFILES = {
  media: { weight: 240, versions: [0.06, 0.16], growth: [0.008, 0.03], libs: ['Documents', 'Raw footage', 'Exports', 'Photos'], docAvg: 4 * MB, newAvg: 180 * MB, mix: { video: [0.35, 0.55], archive: [0.02, 0.06], audio: [0.01, 0.03] } },
  audio: { weight: 110, versions: [0.05, 0.12], growth: [0.004, 0.02], libs: ['Documents', 'Recordings', 'Masters'], docAvg: 4 * MB, newAvg: 60 * MB, mix: { audio: [0.35, 0.55], video: [0.04, 0.12], archive: [0.03, 0.07] } },
  archive: { weight: 220, versions: [0.03, 0.08], growth: [0, 0.002], libs: ['Documents', 'Archive'], docAvg: 3 * MB, newAvg: 30 * MB, mix: { archive: [0.25, 0.4], video: [0.08, 0.16], mailbox: [0.02, 0.05] } },
  it: { weight: 60, versions: [0.12, 0.28], growth: [0.003, 0.015], libs: ['Documents', 'Installers', 'Images'], docAvg: 2 * MB, newAvg: 40 * MB, mix: { diskimage: [0.2, 0.35], executable: [0.02, 0.06], archive: [0.08, 0.16] } },
  design: { weight: 110, versions: [0.28, 0.42], growth: [0.005, 0.02], libs: ['Documents', 'Assets', 'Exports'], docAvg: 9 * MB, newAvg: 25 * MB, mix: { video: [0.06, 0.15], archive: [0.04, 0.1] } },
  office: { weight: 22, versions: [0.32, 0.58], growth: [0.002, 0.012], libs: ['Documents'], docAvg: 1.6 * MB, newAvg: 2.5 * MB, mix: { video: [0, 0.05], archive: [0, 0.03], mailbox: [0, 0.012], executable: [0, 0.003] } },
};
// Ordinary files (everything not flagged) by type and profile: share of bytes, average size, and the extension split.
const DOC_MIX = {
  media: { images: 0.46, design: 0.14, documents: 0.1, pdf: 0.09, presentations: 0.08, audio: 0.05, other: 0.08 },
  audio: { audio: 0.34, documents: 0.2, pdf: 0.16, images: 0.16, spreadsheets: 0.05, other: 0.09 },
  archive: { documents: 0.3, pdf: 0.24, spreadsheets: 0.14, images: 0.18, email: 0.04, other: 0.1 },
  it: { code: 0.24, documents: 0.2, pdf: 0.15, spreadsheets: 0.1, images: 0.1, other: 0.21 },
  design: { design: 0.44, images: 0.3, pdf: 0.1, documents: 0.05, presentations: 0.05, other: 0.06 },
  office: { documents: 0.22, pdf: 0.2, presentations: 0.18, images: 0.14, spreadsheets: 0.12, onenote: 0.03, email: 0.03, other: 0.08 },
};
const TYPE_AVG = { documents: 0.7 * MB, spreadsheets: 1.1 * MB, presentations: 6 * MB, pdf: 2.4 * MB, images: 3.2 * MB, design: 85 * MB, audio: 9 * MB, email: 0.4 * MB, code: 0.04 * MB, onenote: 1.5 * MB, other: 1.8 * MB };
const EXT_SPLIT = {
  documents: [['docx', 0.82], ['doc', 0.12], ['txt', 0.03], ['rtf', 0.03]],
  spreadsheets: [['xlsx', 0.85], ['csv', 0.08], ['xls', 0.07]],
  presentations: [['pptx', 0.91], ['ppt', 0.09]],
  pdf: [['pdf', 1]],
  images: [['jpg', 0.68], ['png', 0.2], ['heic', 0.07], ['tif', 0.05]],
  design: [['psd', 0.48], ['ai', 0.2], ['indd', 0.2], ['prproj', 0.12]],
  audio: [['mp3', 0.8], ['m4a', 0.2]],
  email: [['msg', 0.9], ['eml', 0.1]],
  code: [['json', 0.3], ['html', 0.22], ['js', 0.2], ['xml', 0.16], ['py', 0.12]],
  onenote: [['one', 1]],
  other: [['other', 1]],
};
const MEDIA_LIBS = new Set(['Raw footage', 'Exports', 'Photos', 'Recordings', 'Masters', 'Archive', 'Installers', 'Images', 'Assets']);

const SYSTEM_LIBS = ['Site Assets', 'Style Library', 'Form Templates'];
const TEMPLATE = { team: 'Team site', comm: 'Communication site', channel: 'Private channel' };

// [title, profile, template, overrides]
const NAMED = [
  ['Media Production', 'media', 'team', { weight: 3.2, spike7: 140 * GB }],
  ['Webinars', 'media', 'team', { weight: 2.4, spike24: 34 * GB }],
  ['Video Archive 2015-2022', 'media', 'comm', { weight: 2.8, stale: true }],
  ['Photo Library', 'design', 'comm', { weight: 1.6 }],
  ['Audio Production', 'audio', 'team', { weight: 1.8 }],
  ['Marketing Media', 'media', 'team', { weight: 1.3 }],
  ['Product Demos', 'media', 'team', { weight: 0.6 }],
  ['Social Club', 'media', 'team', { weight: 0.4 }],
  ['Training', 'media', 'comm', { weight: 0.5 }],
  ['Communications', 'office', 'comm', { weight: 6 }],
  ['Intranet', 'office', 'comm', { weight: 4 }],
  ['Event Planning', 'office', 'team', { weight: 5 }],
  ['Finance', 'office', 'team', { weight: 7, bigLibrary: true }],
  ['IT Operations', 'it', 'team', { weight: 1.5 }],
  ['Web Team', 'it', 'team', { weight: 0.6 }],
  ['Facilities', 'office', 'team', { weight: 3 }],
  ['Procurement', 'office', 'team', { weight: 2 }],
  ['Localisation', 'office', 'team', { weight: 4 }],
  ['Design Studio', 'design', 'team', { weight: 1.2 }],
  ['Archive 2008-2019', 'archive', 'comm', { weight: 2.2, stale: true }],
  ['Legal and Compliance', 'office', 'team', { weight: 2 }],
  ['Field Operations', 'office', 'team', { weight: 2.5 }],
  ['Partner Management', 'office', 'team', { weight: 1.5 }],
  ['Catering', 'office', 'team', {}],
  ['Transport', 'office', 'team', {}],
  ['Old File Server Migration', 'archive', 'comm', { weight: 1.6, owners: 0, stale: true, recycleFrac: 0.22, bigSecondStage: true }],
  ['Software Library', 'it', 'comm', { weight: 1.1, owners: 0 }],
  ['Projects Hub', 'office', 'comm', {}],
  ['Print Shop', 'design', 'team', {}],
  ['Podcast', 'audio', 'team', { weight: 0.8 }],
  ['Region West - Team', 'office', 'team', { weight: 2, massDelete: true }],
  ['Media Production - Edit Suite', 'media', 'channel', { weight: 0.9 }],
  ['Webinars - Studio B', 'media', 'channel', { weight: 0.5 }],
  ['Finance - Budgets', 'office', 'channel', {}],
  ['Event Planning - Venues', 'office', 'channel', {}],
];

const CODENAMES = ['Atlas', 'Birch', 'Cedar', 'Delta', 'Ember', 'Fjord', 'Glacier', 'Harbor', 'Iris', 'Juniper', 'Kestrel', 'Linden', 'Meadow', 'Nova', 'Orchid', 'Pine', 'Quartz', 'Ridge', 'Spruce', 'Tundra', 'Umbra', 'Vale', 'Willow', 'Yarrow', 'Zephyr'];
const REGIONS = ['North', 'South', 'East', 'Central', 'Coast', 'Inland', 'Valley'];
const REGION_UNITS = [['Team', 'office'], ['Events', 'office'], ['Media', 'media'], ['Admin', 'office']];
const TEAMS = ['Logistics', 'Support', 'Sound', 'Lighting', 'Stage', 'Sales', 'Video', 'Studio', 'Parking', 'First Aid', 'Reception', 'Travel', 'Registration', 'Cleaning', 'Hospitality', 'Library', 'Workshop', 'Garden', 'Maintenance', 'Shop', 'Animation', 'Research', 'Photography', 'Newsletter'];

function siteList() {
  const list = NAMED.map(([title, profile, template, o]) => ({ title, profile, template, o }));
  for (const c of CODENAMES) list.push({ title: `Project ${c}`, profile: chance(0.15) ? 'design' : 'office', template: 'team', o: {} });
  for (const r of REGIONS) for (const [unit, profile] of REGION_UNITS) list.push({ title: `Region ${r} - ${unit}`, profile, template: 'team', o: {} });
  for (const t of TEAMS) list.push({ title: `Team ${t}`, profile: ['Sound', 'Photography', 'Video', 'Studio', 'Animation'].includes(t) ? pick(['media', 'audio']) : 'office', template: 'team', o: {} });
  let i = 0;
  while (list.length < 180) {
    const base = list[i % 60];
    const suffix = ['Planning', 'Archive', 'Shared', 'Board', 'Working Group', 'Committee'][Math.floor(i / 60) % 6];
    list.push({ title: `${base.title.split(' - ')[0]} - ${suffix}`, profile: base.profile === 'media' && chance(0.5) ? 'media' : 'office', template: 'channel', o: { weight: 0.3 } });
    i += 1;
  }
  return list.slice(0, 180);
}

function pickVersioning() {
  const r = rnd();
  if (r < 0.56) return { enabled: true, mode: 'manual', limit: 10 };
  if (r < 0.84) return { enabled: true, mode: 'manual', limit: 500 };
  if (r < 0.9) return { enabled: true, mode: 'automatic', limit: null };
  if (r < 0.94) return { enabled: true, mode: 'manual', limit: 100 };
  if (r < 0.97) return { enabled: false, mode: 'off', limit: null };
  return { enabled: true, mode: 'manual', limit: 50 };
}

// The limit a site gives new libraries (SiteVersionPolicyMode in SPM_Sites_CL). 'tenant': the organisation's.
// Its own generator, so adding it left the rest of the sample data unchanged.
const policyRnd = mulberry32(20261028);
function pickSitePolicy() {
  const r = policyRnd();
  if (r < 0.5) return { mode: 'tenant', limit: null };
  if (r < 0.75) return { mode: 'manual', limit: 10 };
  if (r < 0.92) return { mode: 'manual', limit: 500 };
  return { mode: 'automatic', limit: null };
}

// ---------- file names ----------
const FILEGEN = {
  video: { median: 520 * MB, sigma: 1.05, min: 12 * MB, max: 46 * GB, names: [
    (y, n) => `Conference_${y}_day${(n % 4) + 1}_cam-${'ABC'[n % 3]}_master.mxf`,
    (y, n) => `Webinar_${y}-${pad2((n % 12) + 1)}-${pad2((n % 27) + 1)}_full.mp4`,
    (y, n) => `Interview_raw_${String(n).padStart(3, '0')}.mov`,
    (y, n) => `Drone_footage_${y}_${n}.mp4`,
    (y, n) => `Keynote_${y}_multicam_${'ABCD'[n % 4]}.mov`,
    (y, n) => `Screen_recording_${y}-${pad2((n % 12) + 1)}-${pad2((n % 28) + 1)}.mkv`,
    (y, n) => `Promo_${y}_v${(n % 9) + 1}_4K.mp4`,
    (y, n) => `Event_highlights_${y}_${n}.mp4`,
    (y, n) => `Old_DV_transfer_${n}.avi`,
  ] },
  audio: { median: 160 * MB, sigma: 0.9, min: 4 * MB, max: 9 * GB, names: [
    (y, n) => `Studio_session_${y}-${pad2((n % 12) + 1)}-${pad2((n % 28) + 1)}_track${(n % 24) + 1}.wav`,
    (y, n) => `Recording_session_${n}.aif`,
    (y, n) => `Voiceover_take_${(n % 40) + 1}_${y}.wav`,
    (y, n) => `Podcast_ep${n}_raw.wav`,
  ] },
  diskimage: { median: 4.2 * GB, sigma: 0.6, min: 300 * MB, max: 64 * GB, names: [
    () => 'Windows11_24H2_x64.iso',
    () => 'Windows_Server_2022.iso',
    (y, n) => `VM_backup_${y}_${n}.vhdx`,
    (y) => `Kiosk_image_${y}.iso`,
    () => 'macOS_installer.dmg',
    (y, n) => `Lab_machine_${n}.vmdk`,
  ] },
  archive: { median: 280 * MB, sigma: 1.3, min: 2 * MB, max: 40 * GB, names: [
    (y, n) => `Backup_${y}-${pad2((n % 12) + 1)}-${pad2((n % 28) + 1)}.zip`,
    (y, n) => `Project_export_${n}.7z`,
    (y) => `Photos_${y}_all.zip`,
    () => 'Old_shared_drive.rar',
    (y) => `Website_backup_${y}.tar.gz`,
    (y) => `Event_material_${y}.zip`,
  ] },
  mailbox: { median: 2.6 * GB, sigma: 0.8, min: 50 * MB, max: 48 * GB, names: [
    (y) => `Outlook_archive_${y}.pst`,
    (y, n) => `Mailbox_export_${n}.pst`,
    (y) => `Shared_mailbox_${y}.pst`,
    (y, n) => `Offline_cache_${n}.ost`,
  ] },
  executable: { median: 55 * MB, sigma: 1.0, min: 0.2 * MB, max: 3 * GB, names: [
    (y, n) => `Setup_${n}.exe`,
    (y) => `Installer_${y}.msi`,
    (y, n) => `Driver_pack_${n}.exe`,
    (y, n) => `Sync_tool_${n}.exe`,
    () => 'install.ps1',
    (y, n) => `Printer_driver_${n}.pkg`,
  ] },
  other: { names: [
    (y) => `Database_backup_${y}.bak`,
    (y, n) => `Photoshop_master_print_${n}.psb`,
    (y) => `Survey_export_full_${y}.csv`,
    (y, n) => `Render_cache_${n}.dat`,
    (y) => `Edit_project_backup_${y}.prproj`,
  ] },
};

// ---------- build ----------
let seq = 0;
const findings = [];

function makeFinding(site, category, size, { name, modifiedDays, library } = {}) {
  seq += 1;
  const old = site.lastActivityDays > 365;
  const year = old ? clamp(2026 - Math.round(site.lastActivityDays / 365) - int(0, 4), 2009, 2025) : clamp(2026 - Math.floor(Math.abs(gauss()) * 2.6), 2012, 2026);
  const mDays = modifiedDays ?? (year === 2026 ? int(1, 290) : (2026 - year) * 365 + int(-150, 150));
  const libs = site.libraries;
  const mediaLibs = libs.filter((l) => MEDIA_LIBS.has(l.name));
  const lib = library ?? (category !== 'other' && category !== 'executable' && mediaLibs.length ? pick(mediaLibs) : libs[0]);
  const fileName = name ?? pick(FILEGEN[category].names)(year, seq % 997);
  const f = {
    id: `f${seq}`,
    siteId: site.id,
    libraryId: lib.id,
    library: lib.name,
    name: fileName,
    ext: fileName.split('.').pop().toLowerCase(),
    category,
    size,
    modified: ago(Math.max(mDays, 0.1)),
    modifiedDays: Math.max(mDays, 0.1),
    firstSeen: mDays > SAMPLE.historyDays ? BASELINE : ago(Math.max(mDays, 0.05)),
    urlAsOf: new Date('2026-10-25T03:00:00Z'),
    path: `/sites/${site.slug}/${lib.name}/${fileName}`,
    dupGroup: null,
  };
  lib.findingBytes += size;
  lib.findingCount += 1;
  findings.push(f);
  return f;
}

function generateCategory(site, category, budget) {
  const g = FILEGEN[category];
  let used = 0;
  let guard = 0;
  while (used < budget && guard < 5000) {
    guard += 1;
    let size = clamp(logn(g.median, g.sigma), g.min, g.max);
    if (used + size > budget) {
      size = budget - used;
      if (size < g.min) break;
    }
    used += size;
    makeFinding(site, category, Math.round(size));
  }
  return used;
}

const sites = siteList().map((d, i) => {
  const p = PROFILES[d.profile];
  const stale = d.o.stale ?? chance(0.1);
  const empty = !stale && chance(0.025);
  const site = {
    id: `s${String(i + 1).padStart(3, '0')}`,
    title: d.title,
    slug: slugify(d.title),
    profile: d.profile,
    template: TEMPLATE[d.template],
    groupConnected: d.template !== 'comm',
    owners: d.o.owners ?? (d.template === 'channel' ? int(1, 3) : chance(0.02) ? 0 : chance(0.14) ? 1 : int(2, 6)),
    createdDays: int(empty ? 120 : 200, 3600),
    lastActivityDays: empty ? int(95, 400) : stale ? int(200, 1100) : chance(0.85) ? int(0, 21) : int(22, 170),
    stale,
    empty,
    weight: empty ? 0.00002 : p.weight * (d.o.weight ?? logn(1, 0.9)),
    versionsFrac: between(...p.versions),
    recycleFrac: d.o.recycleFrac ?? between(0.01, 0.07),
    growth: stale || empty ? 0 : between(...p.growth),
    o: d.o,
  };
  site.url = `https://contoso.sharepoint.com/sites/${site.slug}`;
  const libNames = [...p.libs];
  if (d.profile === 'office' && chance(0.35)) libNames.push(pick(['Contracts', 'Presentations', 'Templates', 'Meeting notes', 'Forms']));
  if (chance(0.15)) libNames.push('Site Assets');
  site.libraries = [...new Set(libNames)].map((name, j) => ({ id: `${site.id}-l${j}`, name, versioning: pickVersioning(), findingBytes: 0, findingCount: 0, bytes: 0, items: 0 }));
  return site;
});

// Scale every site so the tenant holds ~3 TB.
const TARGET_USED = 3.0 * TB;
const totalWeight = sites.reduce((a, d) => a + d.weight, 0);
for (const site of sites) {
  const total = (site.weight / totalWeight) * TARGET_USED;
  site.versions = total * site.versionsFrac;
  site.recycle = total * site.recycleFrac;
  site.files = total - site.versions - site.recycle;
  site.docBytes = site.files;
}

// Files that likely don't belong, per site and category.
for (const site of sites) {
  if (site.empty) continue;
  const p = PROFILES[site.profile];
  for (const [category, range] of Object.entries(p.mix)) {
    if (site.profile === 'office' && chance(0.5)) continue;
    const budget = site.files * between(...range);
    site.docBytes -= generateCategory(site, category, budget);
  }
  if (['media', 'design', 'it'].includes(site.profile) && chance(0.55)) {
    for (let k = int(1, 3); k > 0; k -= 1) {
      const size = Math.round(between(2.1, 9) * GB);
      if (site.docBytes < size * 3) break;
      makeFinding(site, 'other', size);
      site.docBytes -= size;
    }
  }
}

// Likely duplicates: same content hash and size in another place.
const dupCandidates = findings.filter((f) => f.size >= 60 * MB && ['video', 'archive', 'diskimage', 'audio', 'mailbox'].includes(f.category));
const duplicates = [];
const siteById = new Map(sites.map((d) => [d.id, d]));
const mediaSites = sites.filter((d) => !d.empty && d.profile !== 'office');
for (let g = 0; g < 118 && dupCandidates.length; g += 1) {
  const original = dupCandidates.splice(Math.floor(rnd() * dupCandidates.length), 1)[0];
  const group = { id: `d${g + 1}`, size: original.size, category: original.category, copies: [original.id] };
  original.dupGroup = group.id;
  const extra = 1 + (chance(0.3) ? int(1, 3) : 0);
  for (let c = 0; c < extra; c += 1) {
    const home = siteById.get(original.siteId);
    const target = chance(0.4) && home.libraries.length > 1 ? home : pick(chance(0.6) ? mediaSites : sites.filter((d) => !d.empty));
    const variant = rnd();
    const dot = original.name.lastIndexOf('.');
    const name = variant < 0.6 ? original.name : variant < 0.8 ? `Copy of ${original.name}` : `${original.name.slice(0, dot)} (1)${original.name.slice(dot)}`;
    const copy = makeFinding(target, original.category, original.size, { name, modifiedDays: Math.max(1, original.modifiedDays - int(0, 300)) });
    copy.dupGroup = group.id;
    target.files += copy.size;
    group.copies.push(copy.id);
  }
  group.wasted = group.size * (group.copies.length - 1);
  duplicates.push(group);
}

// Large uploads in the last week (≥ 5 GB), newest first.
const uploadSlots = [0.4 / 24, 9 / 24, 20 / 24, 2.5, 3.4, 5.1, 6.2];
const uploadPool = findings
  .filter((f) => f.size >= 5 * GB && ['video', 'diskimage'].includes(f.category) && !f.dupGroup && !siteById.get(f.siteId).stale)
  .sort((a, b) => b.size - a.size);
uploadSlots.forEach((days, k) => {
  const f = uploadPool[k * 2];
  if (!f) return;
  const day = ago(days);
  const stamp = `2026-10-${pad2(Number(day.toISOString().slice(8, 10)))}`;
  f.name = f.category === 'video' ? [`Webinar_${stamp}_full.mxf`, `Conference_${stamp}_cam-A_master.mxf`, `Keynote_${stamp}_multicam_B.mov`][k % 3] : `VM_backup_${stamp}.vhdx`;
  f.ext = f.name.split('.').pop();
  f.path = `/sites/${siteById.get(f.siteId).slug}/${f.library}/${f.name}`;
  f.modified = day;
  f.modifiedDays = days;
  f.firstSeen = ago(days);
  f.uploaded = true;
});

const findingsById = new Map(findings.map((f) => [f.id, f]));
const findingsBySite = new Map();
for (const f of findings) {
  f.isLarge = f.size >= THRESHOLDS.largeFile;
  f.isCold = f.size >= THRESHOLDS.coldMin && f.modifiedDays > THRESHOLDS.coldDays;
  if (!findingsBySite.has(f.siteId)) findingsBySite.set(f.siteId, []);
  findingsBySite.get(f.siteId).push(f);
}

// Checks C2 (files with many old versions), C4 (approved exceptions) and C7 (unusual growth). Their own generator,
// so adding them left the rest of the sample data unchanged.
const checkRnd = mulberry32(20261029);
for (const f of findings) {
  const count = 3 + Math.floor(checkRnd() * 10);
  const old = (count - 1) * f.size * (0.3 + checkRnd() * 0.5); // decks and project files saved often, not raw video
  if (f.size >= 50 * MB && f.size < 2 * GB && checkRnd() < 0.1 && old >= THRESHOLDS.versionHeavyFile) f.versionHeavy = { count, bytes: old };
}
const media = sites.find((d) => d.title === 'Media Production');
for (const f of findingsBySite.get(media.id) || []) {
  if (f.library === 'Raw footage' && f.category === 'video') {
    f.approved = { until: new Date('2027-06-30T12:00:00Z'), ref: 'CHG0012345', reason: 'Camera masters, kept until the season is edited' };
  }
}
for (const site of sites.filter((d) => d.profile === 'office' && !d.stale && !d.empty && d.lastActivityDays < 7).slice(3, 5)) {
  const anomaly = { growth: (6 + checkRnd() * 10) * GB, usual: (0.05 + checkRnd() * 0.3) * GB };
  if (SAMPLE.historyDays >= GROWTH_MIN_DAYS) site.growthAnomaly = anomaly; // before that the scanner writes no verdict
}

// Recycle bins: with read-only permissions the bin itself is usually denied, and the scanner sizes it from the site
// quota (Status 'quota'): one figure, stages unknown. A few sites are readable by stage (Status 'ok').
const binRnd = mulberry32(20261030);
for (const site of sites) site.recycleStatus = binRnd() < 0.08 || SAMPLE.binsReadable ? 'ok' : 'quota';

// Per-site totals, libraries, history and changes.
for (const site of sites) {
  const p = PROFILES[site.profile];
  site.total = site.files + site.versions + site.recycle;

  // Recycle bins. The first stage (site recycle bin) counts toward the site's storage, so it is site.recycle.
  // The second stage (site collection recycle bin) does not count toward storage and holds up to 200% of the site quota.
  const stage = (b, oldestMin) => ({ bytes: b, items: b > 0 ? Math.max(1, Math.round(b / (p.newAvg * 0.6))) : 0, oldestDays: b > 0 ? int(oldestMin, 92) : null });
  site.recycleFirst = stage(site.recycle, 3);
  site.recycleSecond = stage(site.recycle * (site.o.bigSecondStage ? 3.5 : between(0.2, 1.1)), 20);
  if (site.recycleStatus !== 'ok') { // site.recycle is then SharePoint's quota.deleted; which stages it covers is unknown
    site.recycleFirst = null;
    site.recycleSecond = null;
  }

  const own = findingsBySite.get(site.id) || [];
  site.findingCount = own.length;
  site.categoryBytes = {};
  for (const f of own) site.categoryBytes[f.category] = (site.categoryBytes[f.category] || 0) + f.size;
  site.unexpectedBytes = Object.entries(site.categoryBytes).filter(([k]) => k !== 'other').reduce((a, [, v]) => a + v, 0);

  const weights = site.libraries.map((l) => (l.name === 'Documents' ? 1 : l.name === 'Site Assets' ? 0.02 : between(0.2, 0.7)));
  const wsum = weights.reduce((a, b) => a + b, 0);
  site.libraries.forEach((lib, k) => {
    const docs = Math.max(site.docBytes, 0) * (weights[k] / wsum);
    lib.bytes = docs + lib.findingBytes;
    lib.items = Math.round(lib.findingCount + docs / p.docAvg);
  });

  // Every file by type and extension (FilesByType, TopExtensions in SPM_Sites_CL), and files per library (FileCount).
  const byType = new Map();
  const byExt = new Map();
  const add = (map, key, files, b) => {
    const t = map.get(key) || { files: 0, bytes: 0 };
    t.files += files;
    t.bytes += b;
    map.set(key, t);
  };
  for (const f of own) {
    add(byType, typeOfExt(f.ext), 1, f.size);
    add(byExt, TYPE_OF_EXT.has(f.ext) ? f.ext : 'other', 1, f.size);
  }
  const rest = site.empty ? 0 : Math.max(site.docBytes, 0);
  const mix = Object.entries(DOC_MIX[site.profile]).map(([type, share]) => [type, share * typeBetween(0.6, 1.4)]);
  const mixSum = mix.reduce((a, [, w]) => a + w, 0);
  let ordinaryFiles = 0;
  for (const [type, w] of mix) {
    const b = rest * (w / mixSum);
    if (b < 1) continue;
    const files = Math.max(1, Math.round(b / (TYPE_AVG[type] * typeBetween(0.7, 1.3))));
    ordinaryFiles += files;
    add(byType, type, files, b);
    for (const [ext, share] of EXT_SPLIT[type]) add(byExt, ext, Math.max(1, Math.round(files * share)), b * share);
  }
  site.fileTypes = [...byType].map(([key, t]) => ({ key, ...t })).sort((a, b) => b.bytes - a.bytes);
  site.topExtensions = [...byExt].map(([ext, t]) => ({ ext, type: ext === 'other' ? 'other' : typeOfExt(ext), ...t })).sort((a, b) => b.bytes - a.bytes).slice(0, 20);
  site.fileCount = own.length + ordinaryFiles;
  const libBytes = site.libraries.reduce((a, l) => a + l.bytes, 0) || 1;
  site.libraries.forEach((lib, k) => {
    lib.fileCount = lib.findingCount + Math.round(ordinaryFiles * (weights[k] / wsum));
    lib.items = lib.fileCount + Math.round(lib.fileCount * typeBetween(0.03, 0.1)); // files plus folders
    lib.versionBytes = site.versions * (lib.bytes / libBytes);
  });
  if (site.o.bigLibrary) site.libraries[0].items = Math.max(site.libraries[0].items, 148_000);
  // System libraries come with every site. The scanner reports them with VersionPolicyMode 'system' and no
  // compliance value; the dashboard leaves them out of the counts by default.
  for (const name of SYSTEM_LIBS) {
    let lib = site.libraries.find((l) => l.name === name);
    if (!lib) {
      lib = { id: `${site.id}-${slugify(name)}`, name, findingBytes: 0, findingCount: 0, bytes: 2 * MB, items: 12, fileCount: 10, versionBytes: 0 };
      site.libraries.push(lib);
    }
    lib.system = true;
    lib.versioning = name === 'Form Templates' ? { enabled: false, mode: 'system', limit: 0 } : { enabled: true, mode: 'system', limit: 10 };
  }
  site.nonStandardLibraries = site.libraries.filter((l) => !l.system && !(l.versioning.mode === 'manual' && l.versioning.limit === THRESHOLDS.versionStandard)).length;
  site.versionPolicy = pickSitePolicy();

  // Daily storage history, newest last.
  const series = new Array(DAYS + 1);
  series[DAYS] = site.total;
  const daily = (site.total * site.growth) / 30;
  for (let d = DAYS; d > 0; d -= 1) {
    let inc = daily * between(0.2, 1.8);
    if (site.growth > 0 && chance(0.015)) inc += daily * between(6, 14);
    if (site.growth > 0 && chance(0.01)) inc -= site.total * between(0.003, 0.01);
    if (site.o.spike24 && d === DAYS) inc = site.o.spike24;
    if (site.o.spike7 && d === DAYS - 3) inc += site.o.spike7;
    series[d - 1] = Math.max(series[d] - inc, site.total * 0.2);
  }
  // Only the days since the first scan exist. Growth over a period needs that many days; before that it is null.
  const H = SAMPLE.historyDays;
  site.series = series.slice(DAYS - H);
  site.growth24 = series[DAYS] - series[DAYS - 1];
  site.growth7 = H >= 7 ? series[DAYS] - series[DAYS - 7] : null;
  site.growth30 = H >= 30 ? series[DAYS] - series[DAYS - 30] : null;

  const changeWindow = (net) => {
    if (net === 0) return { created: { count: 0, bytes: 0 }, modified: { count: 0, bytes: 0 }, deleted: { count: 0, bytes: 0 }, net: 0 };
    const modifiedNet = net * between(0.04, 0.15);
    const deletedBytes = Math.max(0, -(net - modifiedNet)) + Math.abs(net) * between(0.05, 0.35);
    const createdBytes = net - modifiedNet + deletedBytes;
    const atLeastOne = (bytesMoved, n) => (bytesMoved > 0 ? Math.max(1, n) : 0);
    const createdCount = atLeastOne(createdBytes, Math.round(createdBytes / p.newAvg));
    return {
      created: { count: createdCount, bytes: createdBytes },
      modified: { count: atLeastOne(Math.abs(modifiedNet), Math.round(createdCount * between(1.5, 4))), bytes: modifiedNet },
      deleted: { count: atLeastOne(deletedBytes, Math.round((deletedBytes / p.newAvg) * between(0.6, 1.4))), bytes: deletedBytes },
      net,
    };
  };
  site.changes = {
    run: changeWindow(site.growth24 * between(0.01, 0.09)),
    d1: changeWindow(site.growth24),
    d7: changeWindow(series[DAYS] - series[DAYS - 7]),
    d30: changeWindow(series[DAYS] - series[DAYS - 30]),
  };
  site.lastActivity = ago(site.lastActivityDays);
}

// One mass-delete event (security rule).
const massSite = sites.find((d) => d.o.massDelete);
const massEvents = [{
  siteId: massSite.id,
  library: 'Documents',
  deletes: 1412,
  bytes: 3.1 * GB,
  at: new Date('2026-10-24T08:05:00Z'),
  note: 'Sentinel incident opened. Check the site’s recycle bin and sync clients.',
}];
for (const key of ['d7', 'd30']) {
  massSite.changes[key].deleted.count += 1412;
  massSite.changes[key].deleted.bytes += 3.1 * GB;
}
// Deleting moves bytes from files into the recycle bin: total storage does not change until the bin is emptied.
massSite.files -= 3.1 * GB;
massSite.recycle += 3.1 * GB;
if (massSite.recycleFirst) {
  massSite.recycleFirst.bytes += 3.1 * GB;
  massSite.recycleFirst.items += 1412;
  massSite.recycleFirst.oldestDays = Math.max(massSite.recycleFirst.oldestDays ?? 0, 2);
}

// ---------- tenant ----------
const sum = (fn) => sites.reduce((a, d) => a + fn(d), 0);
const tenantSeries = { files: [], versions: [], recycle: [] };
const H = SAMPLE.historyDays;
for (let i = 0; i <= H; i += 1) {
  tenantSeries.files.push(sum((d) => d.series[i] * (d.files / d.total || 0)));
  tenantSeries.versions.push(sum((d) => d.series[i] * (d.versions / d.total || 0)));
  tenantSeries.recycle.push(sum((d) => d.series[i] * (d.recycle / d.total || 0)));
}
// 1 TB + 10 GB × licences, from the admin center. Null until SPM_TENANT_QUOTA_BYTES is set.
const tenantQuota = SAMPLE.quotaKnown ? (1024 + 250 * 10) * GB : null;
const used = sum((d) => d.total);
// The rate over up to 30 days; with less than 7 days of history there's no forecast.
const rateDays = Math.min(H, 30);
const dailyRate = H >= 7 ? (sum((d) => d.series[H]) - sum((d) => d.series[H - rateDays])) / rateDays : null;
const dates = Array.from({ length: H + 1 }, (_, i) => ago(H - i));
const binsReadable = sites.every((d) => d.recycleStatus === 'ok');
const forecast = (target) => (tenantQuota && dailyRate > 0 ? (target - used) / dailyRate : tenantQuota && dailyRate != null ? Infinity : null);

const tenant = {
  quota: tenantQuota,
  quotaConfirmed: tenantQuota ? new Date('2026-10-01T09:00:00Z') : null,
  used,
  // Some sites can't be read (a path the scanner doesn't read, or no access): the total is then at least this much.
  sitesRead: sites.length,
  sitesNotRead: 4,
  complete: false,
  recycleStatus: binsReadable ? 'ok' : 'quota',
  files: sum((d) => d.files),
  versions: sum((d) => d.versions),
  recycle: sum((d) => d.recycle),
  // Stage totals only when every bin was read by stage; otherwise SPM_Tenant_CL leaves them empty.
  recycleFirst: binsReadable ? { bytes: sum((d) => d.recycleFirst.bytes), items: sum((d) => d.recycleFirst.items) } : null,
  recycleSecond: binsReadable ? { bytes: sum((d) => d.recycleSecond.bytes), items: sum((d) => d.recycleSecond.items) } : null,
  dates,
  series: tenantSeries,
  dailyRate,
  daysTo90: forecast(tenantQuota * THRESHOLDS.tenantAlert),
  daysToFull: forecast(tenantQuota),
};

// ---------- scanner runs ----------
const runs = [];
for (let hr = 0; hr < 48; hr += 1) {
  const start = new Date(LAST_RUN.getTime() - hr * HOUR);
  const daytime = ((start.getUTCHours() + 1) % 24) >= 7 && ((start.getUTCHours() + 1) % 24) <= 21;
  const items = daytime ? int(1800, 7200) : int(300, 1600);
  const requests = 905 + Math.round(items / 180) + int(0, 40);
  const run = { start, type: 'Hourly', status: 'Succeeded', duration: daytime ? int(85, 175) : int(55, 95), libraries: 410, items, requests, ru: Math.round(requests * 1.06), throttled: 0, resyncs: 0, note: '' };
  if (hr === 17) Object.assign(run, { duration: 291, throttled: 6, note: '6 requests throttled (429). Retried after the Retry-After delay.' });
  if (hr === 30) Object.assign(run, { status: 'Partial', duration: 236, throttled: 14, note: '2 libraries failed with 503 and were retried in the next run.' });
  if (hr === 6) Object.assign(run, { resyncs: 1, note: 'Raw footage (Media Production): delta token expired (410). Full resync started.' });
  runs.push(run);
}
for (const [when, duration] of [['2026-10-26T02:30:00Z', 512], ['2026-10-25T02:30:00Z', 486]]) {
  runs.push({ start: new Date(when), type: 'Daily', status: 'Succeeded', duration, libraries: 410, items: int(9000, 12000), requests: int(2900, 3300), ru: int(4100, 4700), throttled: 0, resyncs: 0, note: 'Site settings, version limits, recycle bins, duplicates and findings snapshot.' });
}
runs.sort((a, b) => b.start - a.start);
const midnight = new Date('2026-10-25T23:00:00Z');
const ruToday = runs.filter((r) => r.start >= midnight).reduce((a, r) => a + r.ru, 0);
const libraryCount = sites.reduce((a, d) => a + d.libraries.length, 0);

export const data = {
  now: NOW,
  lastRun: LAST_RUN,
  nextRun: new Date(LAST_RUN.getTime() + HOUR),
  baseline: BASELINE,
  tenant,
  sites,
  siteById,
  findings,
  findingsById,
  findingsBySite,
  duplicates: duplicates.sort((a, b) => b.wasted - a.wasted),
  massEvents,
  runs,
  scanner: {
    ruToday,
    ruBudget: 1_200_000,
    libraries: { total: libraryCount, ready: libraryCount - 3, resync: 1, gone: 2, resyncProgress: 0.62 },
    sources: [
      { label: 'File changes (Graph delta)', at: LAST_RUN, cadence: 'Every hour' },
      { label: 'Site storage samples', at: LAST_RUN, cadence: 'Every hour' },
      { label: 'Site settings, version limits, recycle bins', at: new Date('2026-10-26T02:30:00Z'), cadence: 'Daily at 03:30' },
      { label: 'Duplicates and findings snapshot', at: new Date('2026-10-26T02:30:00Z'), cadence: 'Daily at 03:30' },
      { label: 'Tenant quota (entered manually)', at: tenant.quotaConfirmed, cadence: 'Confirm every 90 days' },
    ],
  },
};
