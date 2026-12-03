// Hash routing: #/view?params. The URL holds what a link should restore (view, filter, site); view settings stay
// in the store.

import { useSyncExternalStore } from 'react';
import { update } from './store.js';

const VIEW_NAMES = ['overview', 'sites', 'site', 'files', 'duplicates', 'recycle', 'changes', 'governance', 'archive', 'scanner', 'privacy'];

function parse() {
  const raw = location.hash.replace(/^#\/?/, '');
  const [path, query] = raw.split('?');
  return { view: VIEW_NAMES.includes(path) ? path : 'overview', params: new URLSearchParams(query || ''), key: raw };
}

let current = parse();

function subscribe(listener) {
  const onHash = () => {
    current = parse();
    update((s) => { s.ui.files.page = 0; s.ui.sites.page = 0; });
    window.scrollTo(0, 0);
    listener();
  };
  window.addEventListener('hashchange', onHash);
  return () => window.removeEventListener('hashchange', onHash);
}

export function useRoute() {
  return useSyncExternalStore(subscribe, () => current);
}

export const go = (hash) => { location.hash = hash; };
export const siteHref = (site) => `#/site?id=${site.id}`;
