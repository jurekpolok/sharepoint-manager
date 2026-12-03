// App state that isn't in the URL: who is signed in, what the operator did, view settings and the open dialog.
// One small store with a version counter; useStore() re-renders on every change, like the old rerender().

import { useSyncExternalStore } from 'react';
import { config } from './config.js';
import { data } from '../data/index.js';

const THEME_KEY = 'spm-theme';

function storedTheme() {
  try { return localStorage.getItem(THEME_KEY) || 'system'; } catch { return 'system'; }
}

export const store = {
  // In the real app the role comes from the app roles SPM.Reader / SPM.Operator in the user's token.
  // Without config.actions everyone is a reader, whatever the role.
  session: { role: 'operator' },
  // merged: copy id → the id of the file it now links to. A merged copy is also in `recycled`.
  actions: { recycled: new Map(), merged: new Map(), log: [], selection: new Set(), lastResult: null, lastError: null },
  ui: {
    overviewPeriod: 'growth7',
    sites: { q: '', sort: 'total', dir: -1, page: 0, period: 'growth7' },
    files: { q: '', sort: 'size', dir: -1, page: 0 },
    dups: { expanded: new Set(), page: 0, keep: new Map() },
    changes: 'run',
    recycle: { page: 0 },
    site: { typesBy: 'bytes', showSystem: false },
  },
  dialog: null, // { kind: 'recycle' | 'merge' | 'trim' | 'archive', ... }
  theme: storedTheme(),
};

const listeners = new Set();
let version = 0;

export function update(change) {
  change(store);
  version += 1;
  for (const listener of listeners) listener();
}

function subscribe(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function useStore() {
  useSyncExternalStore(subscribe, () => version);
  return store;
}

export const isRecycled = (f) => store.actions.recycled.has(f.id);
export const isMerged = (f) => store.actions.merged.has(f.id);
// Live: only when the backend has the operator app (GET /api/me says actions) and the dashboard token holds
// SPM.Operator. Entra checks SPM.Operator on the operator app again at the moment of each action.
export const isOperator = () => config.actions && store.session.role === 'operator' && (data.source !== 'live' || data.actionsEnabled === true);
// Merging duplicates is v0.4: the sample data shows it, the live dashboard doesn't offer it yet.
export const canSwitchRole = () => config.actions && (data.source !== 'live' || data.actionsEnabled === true);
// Whether this dashboard can change anything at all (for anyone), for the footer's read-only line.
export const actionsOn = () => config.actions && (data.source !== 'live' || data.actionsOn === true);
export const canMergeDuplicates = () => isOperator() && data.source !== 'live';

/* ---------- mode: system, light or dark. HeroUI and a theme stylesheet switch on data-theme and .dark ---------- */

const darkQuery = matchMedia('(prefers-color-scheme: dark)');

export function applyTheme(pref = store.theme) {
  const dark = pref === 'dark' || (pref === 'system' && darkQuery.matches);
  document.documentElement.classList.toggle('dark', dark);
  document.documentElement.dataset.theme = dark ? 'dark' : 'light';
}

export function setTheme(pref) {
  try { localStorage.setItem(THEME_KEY, pref); } catch { /* private mode: keep it for this page only */ }
  update((s) => { s.theme = pref; });
  applyTheme(pref);
}

darkQuery.addEventListener('change', () => applyTheme());
