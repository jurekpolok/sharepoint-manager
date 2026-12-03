// Archive: what each way out of a full quota costs, the inactive sites Microsoft 365 Archive could
// move out of it, archived sites, and old large files in active sites. A SharePoint admin archives.

import { useEffect, useState } from 'react';
import { Button, Link } from '@heroui/react';
import { data } from '../data/index.js';
import { PRICES } from '../data/mock.js';
import { archiveCandidates, coldFiles, DAY, inactiveChannels, siteById, sites, sum, tenant } from '../lib/derived.js';
import { bytes, fmtDate, fmtTime, num, relDays } from '../lib/format.js';
import { planArchive } from '../components/actions.jsx';
import { DataTable, PageHead, Panel, SiteFlags, SiteLink } from '../components/ui.jsx';

const price = (perGB) => `$${(perGB * 100).toFixed(0)}`;

const OPTIONS = [
  { option: 'Buy more storage', cost: price(PRICES.extraStorage), note: 'Pay-as-you-go (preview) or the storage add-on' },
  { option: 'Archive inactive sites and files', cost: price(PRICES.archive), note: 'Charged only above the quota' },
  { option: 'Trim versions, merge duplicates, empty recycle bins', cost: '$0', note: 'Permanent: trimmed versions can’t be restored' },
];

const SYNC_RESULTS = {
  saved: 'Archive inventory saved.',
  expired: 'The sync sign-in expired. Start the sync again.',
  denied: 'The sync sign-in was refused. Check your SharePoint admin access and try again.',
  conflict: 'Another sync is publishing an inventory. Try again shortly.',
  failed: 'The sync could not publish a verified inventory. Check your SharePoint admin access and try again.',
};

function ArchiveSyncButton() {
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState('');
  useEffect(() => {
    const address = new URL(location.href);
    const result = address.searchParams.get('archiveSync');
    if (!result) return;
    if (Object.hasOwn(SYNC_RESULTS, result)) setMessage(SYNC_RESULTS[result]);
    address.searchParams.delete('archiveSync');
    history.replaceState(null, '', address);
  }, []);

  async function begin() {
    setPending(true);
    setMessage('');
    try {
      const response = await fetch('/api/archive-sync', {
        method: 'POST', credentials: 'same-origin', referrerPolicy: 'same-origin',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json', 'X-SPM-Action': '1' },
        body: '{}',
      });
      const { signInUrl } = await response.json();
      if (!response.ok || !/^https:\/\/login\.microsoftonline\.com\//.test(signInUrl)) throw new Error();
      location.assign(signInUrl);
    } catch {
      setMessage('The sync could not start. Try again.');
      setPending(false);
    }
  }

  return <div>
    <Button size="sm" variant="secondary" isDisabled={pending} onPress={begin}>Sync archived sites</Button>
    {message && <p className="cell-sub" role="status">{message}</p>}
  </div>;
}

export default function Archive() {
  const headroom = tenant.quota - tenant.used;
  const coldBySite = [...Map.groupBy(coldFiles.filter((f) => !siteById.get(f.siteId).stale), (f) => f.siteId)]
    .map(([id, files]) => ({ site: siteById.get(id), count: files.length, bytes: sum(files, (f) => f.size) }))
    .sort((a, b) => b.bytes - a.bytes);

  return (
    <>
      <PageHead title="Archive" />

      <Panel flush title="Archived sites"
        action={data.me?.archiveSync ? <ArchiveSyncButton /> : null}
        sub={data.archiveInventoryCapturedAt
          ? `Last verified inventory · ${fmtDate(data.archiveInventoryCapturedAt)} ${fmtTime(data.archiveInventoryCapturedAt)}`
          : undefined}>
        <DataTable rows={sites.filter((site) => site.archived)} empty="No archived sites." caption="Archived sites" columns={[
          { key: 'site', label: 'Site', render: (site) => <SiteLink site={site} /> },
          { key: 'lastScanned', label: 'Last site snapshot', render: (site) => site.lastScannedAt ? fmtDate(site.lastScannedAt) : '—' },
          { key: 'status', label: 'Status', render: (site) => <SiteFlags site={site} /> },
        ]} />
      </Panel>

      <Panel flush title="When the quota runs out"
        sub={headroom > 0
          ? `${bytes(headroom)} left of ${bytes(tenant.quota)}${Number.isFinite(tenant.daysToFull) ? `, full around ${fmtDate(new Date(+data.now + tenant.daysToFull * DAY))}` : ''}`
          : `${bytes(-headroom)} over the quota of ${bytes(tenant.quota)}`}
        footer={<p className="cell-sub">Microsoft US list prices, {fmtDate(PRICES.checked)}. Yours may differ.</p>}>
        <DataTable rowKey={(r) => r.option} caption="Options when the quota runs out" rows={OPTIONS} columns={[
          { key: 'option', label: 'Option', render: (r) => <div className="cell-site"><span className="cell-title">{r.option}</span><span className="cell-sub">{r.note}</span></div> },
          { key: 'cost', label: 'Per 100 GB a month', align: 'r', render: (r) => <span className="num">{r.cost}</span> },
        ]} />
      </Panel>

      <Panel flush title="Inactive sites"
        sub={`${num(archiveCandidates.length)} sites, ${bytes(sum(archiveCandidates, (d) => d.total))}, unchanged for 6 months`}>
        <DataTable rows={archiveCandidates} empty="No inactive sites." caption="Inactive sites" columns={[
          { key: 'site', label: 'Site', render: (d) => <SiteLink site={d} sub={`${d.template} · /sites/${d.slug}`} /> },
          { key: 'storage', label: 'Storage', align: 'r', render: (d) => bytes(d.total) },
          { key: 'activity', label: 'Last content change', render: (d) => relDays(d.lastActivityDays) },
            { key: 'plan', label: <span className="sr-only">Plan</span>, render: (d) => <Button size="sm" variant="tertiary" onPress={() => planArchive(d)}>Plan an archive</Button> },
        ]} />
      </Panel>
      {inactiveChannels.length ? (
        <p className="cell-sub">
          {num(inactiveChannels.length)} inactive channel sites ({bytes(sum(inactiveChannels, (d) => d.total))}) left out: channel sites can’t be archived.
        </p>
      ) : null}

      <Panel flush title="Old large files in active sites"
        sub={`${num(sum(coldBySite, (r) => r.count))} files, ${bytes(sum(coldBySite, (r) => r.bytes))}, untouched for 2 years`}>
        <DataTable rows={coldBySite.slice(0, 10)} rowKey={(r) => r.site.id} empty="No old large files." caption="Old large files by site" columns={[
          { key: 'site', label: 'Site', render: (r) => <SiteLink site={r.site} sub={`${num(r.count)} files`} /> },
          { key: 'bytes', label: 'Size', align: 'r', render: (r) => bytes(r.bytes) },
          { key: 'link', label: <span className="sr-only">Files</span>, align: 'r', render: (r) => <Link className="card-link" href={`#/files?type=cold&site=${r.site.id}`}>Show files</Link> },
        ]} />
      </Panel>
    </>
  );
}
