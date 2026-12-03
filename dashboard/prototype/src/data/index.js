// The data the views show: the sample data (mock.js), or the backend's API (live.js) when config.json says
// "dataSource": "api". Filled once at start, before the app's modules load (main.jsx), so the views and
// lib/derived.js can read it at import as they always have.

import { config } from '../lib/config.js';

export const data = {};

export async function loadData() {
  if (config.dataSource === 'api') {
    const { loadLive } = await import('./live.js');
    Object.assign(data, await loadLive());
  } else {
    const mock = await import('./mock.js');
    Object.assign(data, { source: 'sample', tenantHost: 'contoso.sharepoint.com', historyDays: mock.SAMPLE.historyDays, namesAvailable: true, snapshotTruncated: null, ...mock.data });
  }
}
