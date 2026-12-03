// Formatting helpers. React renders every value as text, so file and site names never become HTML.
// Numbers, dates and times follow the configured locale and time zone (config.json).

import { config } from './config.js';

export const MB = 1024 ** 2;
export const GB = 1024 ** 3;
export const TB = 1024 ** 4;

const MINUS = '−';

const numberFormats = new Map();
function numberFormat(min, max = min) {
  const key = `${config.locale}|${min}|${max}`;
  if (!numberFormats.has(key)) numberFormats.set(key, new Intl.NumberFormat(config.locale, { minimumFractionDigits: min, maximumFractionDigits: max }));
  return numberFormats.get(key);
}
const fixed = (v, digits) => numberFormat(digits).format(v);

// Sizes use the same 1024-based units as the SharePoint admin center.
export function bytes(b) {
  const abs = Math.abs(b);
  const sign = b < 0 ? MINUS : '';
  if (abs === 0) return '0 GB';
  if (abs >= TB * 0.995) return `${sign}${fixed(abs / TB, abs >= 10 * TB ? 1 : 2)} TB`;
  if (abs >= GB) return `${sign}${fixed(abs / GB, abs >= 100 * GB ? 0 : 1)} GB`;
  if (abs >= MB) return `${sign}${num(abs / MB)} MB`;
  return `${sign}< 1 MB`;
}

export const signedBytes = (b) => (b > 0 ? '+' : '') + bytes(b);

export const num = (n) => fixed(Math.round(n), 0);
export const decimal = (v, maxDigits = 2) => numberFormat(0, maxDigits).format(v); // trailing zeros dropped
export const pct = (x, digits = 0) => `${fixed(x * 100, digits)}%`;

export function relDays(days) {
  if (days < 1) return 'today';
  if (days < 2) return 'yesterday';
  if (days < 14) return `${Math.floor(days)} days ago`;
  if (days < 60) return `${Math.round(days / 7)} weeks ago`;
  if (days < 730) return `${Math.round(days / 30.4)} months ago`;
  return `${fixed(days / 365, 1)} years ago`;
}

const inZone = (options) => ({ ...options, timeZone: config.timeZone });
// No date (an empty workspace, a run that hasn't happened): a dash, not a crash.
const NO_DATE = '—';
export const fmtDate = (d) => (d ? d.toLocaleDateString(config.locale, inZone({ day: 'numeric', month: 'short', year: 'numeric' })) : NO_DATE);
export const fmtDay = (d) => (d ? d.toLocaleDateString(config.locale, inZone({ day: 'numeric', month: 'short' })) : NO_DATE);
export const fmtMonthYear = (d) => (d ? d.toLocaleDateString(config.locale, inZone({ month: 'short', year: 'numeric' })) : NO_DATE);
export const fmtMonth = (d) => (d ? d.toLocaleDateString(config.locale, inZone({ month: 'short' })) : NO_DATE);
export const fmtTime = (d) => (d ? d.toLocaleTimeString(config.locale, inZone({ hour: '2-digit', minute: '2-digit' })) : NO_DATE);
export const dayOfMonth = (d) => Number(d.toLocaleDateString('en-GB', inZone({ day: 'numeric' }))); // plain digits in any locale
export const fmtDuration = (sec) => (sec < 60 ? `${sec} s` : `${Math.floor(sec / 60)} min ${String(sec % 60).padStart(2, '0')} s`);
