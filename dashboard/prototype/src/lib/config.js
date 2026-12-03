// Per-deployment settings, read once at start from config.json next to index.html (README, "Configuration").
// No file, or a value that doesn't check out: the neutral defaults below. Anyone can fetch this file: no secrets.

export const config = {
  theme: null,         // a stylesheet, relative to the app, that sets HeroUI's variables, the scales and fonts
  logo: null,          // an SVG, relative to the app, drawn in the top bar's text colour
  locale: 'en-GB',     // numbers, dates and times
  timeZone: undefined, // undefined: the viewer's own time zone
  privacyController: null, // who is responsible for the data, shown on the Privacy page
  privacyContact: null,    // an email address for privacy questions
  privacyNotice: null,     // an https link to the organisation's full privacy notice
  actions: false,          // true: operators can act on findings (v0.3). The first build is read-only
  dataSource: 'sample',    // 'api': read the backend's API (dashboard/backend); 'sample': the built-in sample data
};

const BOOLEAN = new Set(['actions']);

const SAME_ORIGIN = /^(?!\/)(?!.*\.\.)[\w./-]+$/; // a relative path: no scheme, no leading slash, no ..

function valid(key, value) {
  try {
    if (key === 'theme') return SAME_ORIGIN.test(value) && value.endsWith('.css');
    if (key === 'logo') return SAME_ORIGIN.test(value) && value.endsWith('.svg');
    if (key === 'locale') return Intl.NumberFormat.supportedLocalesOf(value).length > 0;
    if (key === 'timeZone') return Boolean(new Intl.DateTimeFormat('en', { timeZone: value }));
    if (key === 'privacyController') return /^[^\u0000-\u001f<>]{1,100}$/.test(value);
    if (key === 'privacyContact') return /^[^\s@<>"]+@[^\s@<>"]+\.[a-z]{2,}$/i.test(value);
    if (key === 'dataSource') return value === 'api' || value === 'sample';
    if (key === 'privacyNotice') return /^https:\/\/[^\s<>"']+$/.test(value);
  } catch {
    return false; // Intl throws on a malformed locale or an unknown time zone
  }
  return false;
}

export async function loadConfig() {
  let file = {};
  try {
    const response = await fetch('config.json', { cache: 'no-store' });
    // The dev server answers a missing file with index.html, so only JSON counts.
    if (response.ok && (response.headers.get('content-type') || '').includes('json')) file = await response.json();
  } catch {
    // unreadable: the defaults
  }
  if (!file || typeof file !== 'object') file = {};
  for (const key of Object.keys(config)) {
    if (BOOLEAN.has(key) ? typeof file[key] === 'boolean' : typeof file[key] === 'string' && valid(key, file[key])) config[key] = file[key];
    else if (key in file) console.warn(`config.json: ignored ${key}`);
  }
  if (config.theme) {
    await new Promise((resolve) => {
      document.head.append(Object.assign(document.createElement('link'), { rel: 'stylesheet', href: config.theme, onload: resolve, onerror: resolve }));
    });
  }
}
