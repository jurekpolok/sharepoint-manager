// Operator actions: move to the recycle bin (live through the backend, simulated with the sample data), merge
// duplicates (sample data only until v0.4), and the admin plans for a version trim or an archive. Confirmations use HeroUI AlertDialog; the plans, which only show commands, use Modal.

import { useState } from 'react';
import { AlertDialog, Button, Checkbox, Input, Label, Modal, NumberField, TextField } from '@heroui/react';
import { data } from '../data/index.js';
import { PRICES, THRESHOLDS } from '../data/mock.js';
import { archiveCommands, trimCommands } from '../lib/commands.js';
import { MAX_PER_ACTION, TENANT_NAME, TYPE_TO_CONFIRM, siteById, sum } from '../lib/derived.js';
import { bytes, fmtDate, num, relDays } from '../lib/format.js';
import { actionResults } from '../lib/results.js';
import { canMergeDuplicates, isOperator, isRecycled, store, update, useStore } from '../lib/store.js';
import { Message, StatusTag, Tip } from './ui.jsx';

const openDialog = (dialog) => update((s) => { s.dialog = dialog; });
const closeDialog = () => update((s) => { s.dialog = null; });

export function confirmRecycle(files, onDone) {
  if (isOperator() && files.length) openDialog({ kind: 'recycle', files, onDone });
}
export function confirmMerge(group) {
  if (canMergeDuplicates()) openDialog({ kind: 'merge', group });
}
export const planTrim = (site, lib) => openDialog({ kind: 'trim', site, lib });
export const planArchive = (site) => openDialog({ kind: 'archive', site });

/* ---------- live: the backend moves the files ---------- */

// Confirming sends the selection to the backend, which answers with the operator sign-in. Entra checks the
// SPM.Operator role there and sends the browser back through the backend, which moves the files with a one-time
// write token and returns here with ?action=<id> (backend spmdash/actions.py).
const SIGN_IN = /^https:\/\/login\.microsoftonline\.com\//;

async function startLiveRecycle(files) {
  const response = await fetch('/api/actions/recycle', {
    method: 'POST',
    credentials: 'same-origin',
    // The page's no-referrer policy makes the browser send Origin: null on a POST, and App Service
    // authentication refuses that with 403. same-origin sends the real origin and still no referrer elsewhere.
    referrerPolicy: 'same-origin',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json', 'X-SPM-Action': '1' },
    body: JSON.stringify({ findingIds: files.map((f) => f.id), returnTo: location.hash || '#/files' }),
  });
  let body = null;
  try { body = await response.json(); } catch { /* an HTML error page */ }
  // The status helps when the answer didn't come from the app (App Service, sign-in, a restart).
  if (!response.ok || !SIGN_IN.test(body?.signInUrl || '')) throw new Error(body?.error || `The action couldn’t be started (HTTP ${response.status}${body ? '' : ', no message'}). Try again.`);
  location.assign(body.signInUrl);
}

// Back from the operator sign-in: read the action's results once and drop the id from the address.
async function pickUpLiveResult() {
  const params = new URLSearchParams(location.search);
  const id = params.get('action');
  if (!id) return;
  history.replaceState(null, '', location.pathname + location.hash);
  let body = null;
  try {
    const response = await fetch(`/api/actions/${encodeURIComponent(id)}`, { credentials: 'same-origin', headers: { Accept: 'application/json' } });
    body = await response.json();
  } catch { /* shown below */ }
  if (!body || body.error || !Array.isArray(body.results)) {
    update((s) => { s.actions.lastError = body?.error || 'The result of the action couldn’t be read. The files leave these lists after the next scan if they were moved.'; });
    return;
  }
  const results = actionResults(body.results, data.findingsById);
  const moved = results.filter((r) => r.ok);
  update((s) => {
    for (const r of moved) s.actions.recycled.set(r.f.id, { at: new Date() });
    s.actions.lastResult = { kind: 'recycle', results };
  });
}
if (data.source === 'live') pickUpLiveResult();

/* ---------- outcomes (simulated) ---------- */

// Prototype only. The real dashboard calls DELETE /drives/{drive-id}/items/{item-id} as the signed-in user
// (delegated Files.ReadWrite.All), with If-Match set to the eTag from the last scan: 412 means the file changed.
// The backend allows only that call: permanentDelete needs the same permission, so it is blocked by path.
// The outcomes below are simulated to show each case the UI has to handle.
function simulateOutcome(f) {
  const site = siteById.get(f.siteId);
  if (site.title === 'Legal and Compliance') return { ok: false, reason: 'Blocked. A retention label marks the file as a record.' };
  if (site.title.startsWith('Finance')) return { ok: false, reason: 'No access. You can’t edit files in this site. Ask a site owner, or get added as a site admin in the SharePoint admin center.' };
  if (Number(f.id.slice(1)) % 11 === 0) return { ok: false, reason: 'Skipped. The file changed after the last scan. Check it and try again.' };
  if (site.profile === 'archive') return { ok: true, note: 'A retention policy keeps a copy in the Preservation Hold Library, so this frees no storage.' };
  return { ok: true };
}

/* ---------- merge duplicates ---------- */

// Prototype only. For each copy the real dashboard, as the signed-in user:
//   1. uploads "<copy name>.url" next to the copy: an internet shortcut to the kept file, the same kind of item
//      SharePoint's own "New > Link" creates (PUT /drives/{id}/items/{parent-id}:/{name}.url:/content);
//   2. moves the copy to the recycle bin (DELETE with If-Match on the eTag from the last scan);
//   3. if step 2 fails, removes the link again, so nobody sees both a copy and a link.
export const liveCopies = (g) => g.copies.map((id) => data.findingsById.get(id)).filter((f) => !isRecycled(f));

export function keptCopy(g) {
  const live = liveCopies(g);
  const chosen = live.find((f) => f.id === store.ui.dups.keep.get(g.id));
  // Default: the copy changed longest ago, the likeliest original. The real build can fetch createdDateTime instead.
  return chosen || [...live].sort((a, b) => b.modifiedDays - a.modifiedDays)[0];
}

/* ---------- small pieces ---------- */

const FileList = ({ files, detail }) => (
  <ul className="modal-files">
    {files.map((f) => (
      <li key={f.id}>
        <span className="file-name">{f.name}</span>
        <span className="num">{bytes(f.size)}</span>
        <span className="cell-sub">{detail ? detail(f) : `${siteById.get(f.siteId).title} · ${f.location ?? f.library}`}</span>
      </li>
    ))}
  </ul>
);

export function RecycleButton({ f, onDone, disabledReason }) {
  useStore();
  if (isRecycled(f)) return <StatusTag tone="brand">In recycle bin</StatusTag>;
  if (!isOperator()) return null;
  const button = (
    <Button size="sm" variant="tertiary" isDisabled={Boolean(disabledReason)} onPress={() => confirmRecycle([f], onDone)}
      aria-label={`Move ${f.name} to the recycle bin`}>
      Move to recycle bin
    </Button>
  );
  return disabledReason ? <Tip content={disabledReason}>{button}</Tip> : button;
}

export function ResultMessage() {
  const { actions } = useStore();
  if (actions.lastError) {
    return (
      <Message severity="danger" title="No files were moved." onClose={() => update((s) => { s.actions.lastError = null; })}>
        {actions.lastError}
      </Message>
    );
  }
  if (!actions.lastResult) return null;
  const { kind, results, keep } = actions.lastResult;
  const merge = kind === 'merge';
  const moved = results.filter((r) => r.ok);
  const failed = results.filter((r) => !r.ok);
  const noun = (n) => (merge ? (n === 1 ? 'copy' : 'copies') : (n === 1 ? 'file' : 'files'));
  const title = moved.length
    ? (merge
      ? `${num(moved.length)} ${noun(moved.length)} replaced with a link to ${keep.name} (${bytes(sum(moved, (r) => r.f.size))} moved to recycle bins).`
      : `${num(moved.length)} ${noun(moved.length)} moved to the recycle bin (${bytes(sum(moved, (r) => r.f.size))}).`)
    : (merge ? 'No copies were replaced.' : 'No files were moved.');
  const text = failed.length
    ? `${num(failed.length)} not ${merge ? 'replaced' : 'moved'}. See the reasons below.`
    : merge
      ? 'Each copy’s folder now has a link with the same name. The copies leave these lists after the next scan, and count toward storage until the recycle bins are emptied.'
      : 'They leave these lists after the next scan. They count toward storage until the site’s recycle bin is emptied.';
  // Group by reason, so 40 "no access" files read as one line.
  const groups = new Map();
  for (const r of [...failed, ...moved.filter((x) => x.note)]) {
    const key = r.reason || r.note;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(r.f.name);
  }
  const list = groups.size ? (
    <ul className="result-list">
      {[...groups].map(([reason, names]) => (
        <li key={reason}>
          <span className="result-reason">{num(names.length)} {noun(names.length)}: {reason}</span>
          <span className="cell-sub result-files">{names.slice(0, 4).join(', ') + (names.length > 4 ? ` and ${num(names.length - 4)} more` : '')}</span>
        </li>
      ))}
    </ul>
  ) : null;
  return (
    <Message severity={failed.length ? 'warning' : 'success'} title={title} extra={list}
      onClose={() => update((s) => { s.actions.lastResult = null; })}>{text}</Message>
  );
}

// The admin's commands as a block to copy, and its copy button.
function useCommandBlock(commands) {
  const [copied, setCopied] = useState('Copy commands');
  const text = commands.map(([what, cmd]) => `# ${what}\n${cmd}`).join('\n\n');
  const copy = async () => {
    try { await navigator.clipboard.writeText(text); setCopied('Copied'); } catch { setCopied('Select the text to copy'); }
  };
  return { code: <pre className="code" tabIndex={0}>{text}</pre>, copy: <Button variant="secondary" onPress={copy}>{copied}</Button> };
}

const CHANGE_RECORD = /^[A-Za-z0-9][A-Za-z0-9._/-]{2,63}$/;

function ChangeRecordField({ onChange }) {
  return (
    <TextField className="confirm-type" onChange={(v) => onChange(CHANGE_RECORD.test(v.trim()) ? v.trim() : '')}>
      <Label>Change record (fills in the commands that change something)</Label>
      <Input autoComplete="off" placeholder="e.g. CHG0012345" />
    </TextField>
  );
}

/* ---------- dialogs ---------- */

function RecycleDialog({ files, onDone }) {
  const [typed, setTyped] = useState('');
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState(null);
  const total = sum(files, (f) => f.size);
  const tooMany = files.length > MAX_PER_ACTION;
  const mustType = files.length >= TYPE_TO_CONFIRM;
  const siteCount = new Set(files.map((f) => f.siteId)).size;
  const verb = `Move ${num(files.length)} ${files.length === 1 ? 'file' : 'files'} to the recycle bin`;
  const shown = files.slice(0, 6);
  const confirm = () => {
    if (data.source === 'live') {
      setBusy(true);
      setProblem(null);
      startLiveRecycle(files).catch((err) => { setBusy(false); setProblem(err.message); });
      return;
    }
    const results = files.map((f) => ({ f, ...simulateOutcome(f) }));
    const moved = results.filter((r) => r.ok);
    update((s) => {
      for (const r of moved) s.actions.recycled.set(r.f.id, { at: new Date() });
      for (const f of files) s.actions.selection.delete(f.id);
      s.actions.log.unshift({ at: new Date(), by: 'You', kind: 'recycle', count: files.length, moved: moved.length, bytes: sum(moved, (r) => r.f.size), failed: results.length - moved.length });
      s.actions.lastResult = { kind: 'recycle', results };
      s.dialog = null;
    });
    if (onDone) onDone();
  };
  return (
    <AlertDialog.Backdrop isOpen isDismissable isKeyboardDismissDisabled={false} onOpenChange={(open) => { if (!open) closeDialog(); }}>
      <AlertDialog.Container size="md">
        <AlertDialog.Dialog>
          <AlertDialog.Header>
            <AlertDialog.Icon status="danger" />
            <AlertDialog.Heading>{verb}?</AlertDialog.Heading>
          </AlertDialog.Header>
          <AlertDialog.Body className="modal-body">
            <p className="modal-lede">{bytes(total)} in {siteCount === 1 ? '1 site' : `${num(siteCount)} sites`}.</p>
            <FileList files={shown} />
            {files.length > shown.length ? <p className="cell-sub">and {num(files.length - shown.length)} more</p> : null}
            {tooMany ? <Message severity="warning" title={`You can move up to ${MAX_PER_ACTION} files at a time.`}>Select fewer files and try again.</Message> : null}
            <ul className="modal-notes">
              <li>Files go to each site’s recycle bin, where they can be restored for 93 days.</li>
              <li>They still count toward storage until someone empties the site’s recycle bin.</li>
              <li>This runs with your own SharePoint rights and is logged with your name.</li>
              <li>Files that changed after the last scan are skipped.</li>
              {data.source === 'live' ? <li>You’ll sign in to the operator app first. That sign-in checks you’re an operator.</li> : null}
            </ul>
            {problem ? <Message severity="danger" title="The action wasn’t started.">{problem}</Message> : null}
            {mustType && !tooMany ? (
              <TextField className="confirm-type" value={typed} onChange={setTyped}>
                <Label>Type {files.length} to confirm</Label>
                <Input inputMode="numeric" autoComplete="off" />
              </TextField>
            ) : null}
          </AlertDialog.Body>
          <AlertDialog.Footer>
            <Button slot="close" variant="tertiary">Cancel</Button>
            <Button variant="danger" isPending={busy} isDisabled={busy || tooMany || (mustType && typed.trim() !== String(files.length))} onPress={confirm}>{busy ? 'Signing in…' : verb}</Button>
          </AlertDialog.Footer>
        </AlertDialog.Dialog>
      </AlertDialog.Container>
    </AlertDialog.Backdrop>
  );
}

function MergeDialog({ group }) {
  const [checked, setChecked] = useState(false);
  const keep = keptCopy(group);
  const copies = liveCopies(group).filter((f) => f.id !== keep.id);
  const keepSite = siteById.get(keep.siteId);
  const otherSites = copies.filter((f) => f.siteId !== keep.siteId);
  const confirm = () => {
    const results = copies.map((f) => {
      const outcome = simulateOutcome(f);
      return outcome.ok ? { f, ok: true, note: outcome.note } : { f, ok: false, reason: `${outcome.reason} The copy stays, and no link was added.` };
    });
    const replaced = results.filter((r) => r.ok);
    update((s) => {
      for (const r of replaced) {
        s.actions.recycled.set(r.f.id, { at: new Date() });
        s.actions.merged.set(r.f.id, keep.id);
      }
      s.actions.log.unshift({ at: new Date(), by: 'You', kind: 'merge', count: copies.length, moved: replaced.length, bytes: sum(replaced, (r) => r.f.size), failed: results.length - replaced.length });
      s.actions.lastResult = { kind: 'merge', results, keep };
      s.dialog = null;
    });
  };
  return (
    <AlertDialog.Backdrop isOpen isDismissable isKeyboardDismissDisabled={false} onOpenChange={(open) => { if (!open) closeDialog(); }}>
      <AlertDialog.Container size="md">
        <AlertDialog.Dialog>
          <AlertDialog.Header>
            <AlertDialog.Icon status="danger" />
            <AlertDialog.Heading>Merge into one?</AlertDialog.Heading>
          </AlertDialog.Header>
          <AlertDialog.Body className="modal-body">
            <p className="modal-lede">
              Keep 1 file and replace {num(copies.length)} {copies.length === 1 ? 'copy' : 'copies'} with a link to it. {bytes(sum(copies, (f) => f.size))} moves to recycle bins.
            </p>
            <p className="modal-section">Kept</p>
            <FileList files={[keep]} detail={(f) => `${keepSite.title} · ${f.library}, modified ${fmtDate(f.modified)}`} />
            <p className="modal-section">Replaced with a link</p>
            <FileList files={copies} />
            {otherSites.length ? (
              <Message severity="warning" title={`${num(otherSites.length)} ${otherSites.length === 1 ? 'copy is' : 'copies are'} in another site`}>
                People who use {otherSites.length === 1 ? 'it' : 'them'} may not have access to {keepSite.title}, and the link won’t open for them. Check with the site owners first.
              </Message>
            ) : null}
            <ul className="modal-notes">
              <li>Links to a copy from Teams, pages or other files stop working: ask the site owner first.</li>
              <li>Each copy is replaced by a link with the same name in the same folder. Opening it opens the kept file.</li>
              <li>The copies, with their own version history, go to their site’s recycle bin and can be restored for 93 days.</li>
              <li>They still count toward storage until the recycle bins are emptied.</li>
              <li>If the kept file is later moved or renamed, the links stop working.</li>
              <li>This runs with your own SharePoint rights and is logged with your name. Copies that changed after the last scan are skipped.</li>
            </ul>
            {otherSites.length ? (
              <Checkbox isSelected={checked} onChange={setChecked} className="confirm-check">
                <Checkbox.Content>
                  <Checkbox.Control><Checkbox.Indicator /></Checkbox.Control>
                  I’ve checked that people in the other {otherSites.length === 1 ? 'site' : 'sites'} can open the kept file
                </Checkbox.Content>
              </Checkbox>
            ) : null}
          </AlertDialog.Body>
          <AlertDialog.Footer>
            <Button slot="close" variant="tertiary">Cancel</Button>
            <Button variant="danger" isDisabled={otherSites.length > 0 && !checked} onPress={confirm}>Merge into one</Button>
          </AlertDialog.Footer>
        </AlertDialog.Dialog>
      </AlertDialog.Container>
    </AlertDialog.Backdrop>
  );
}

// Version trimming deletes old versions permanently and needs a SharePoint Administrator in SharePoint Online
// PowerShell (architecture §16.6). The dashboard can't run it: it plans the trim and hands the admin the commands
// for infra/trim-versions.ps1 (lib/commands.js builds them). Nothing here changes SharePoint.
function PlanModal({ heading, lede, children, commandsLabel, block }) {
  return (
    <Modal.Backdrop isOpen onOpenChange={(open) => { if (!open) closeDialog(); }}>
      <Modal.Container size="lg" scroll="inside">
        <Modal.Dialog>
          <Modal.CloseTrigger />
          <Modal.Header><Modal.Heading>{heading}</Modal.Heading></Modal.Header>
          <Modal.Body className="modal-body">
            <p className="modal-lede">{lede}</p>
            {children}
            <p className="modal-section">{commandsLabel}</p>
            {block.code}
          </Modal.Body>
          <Modal.Footer>
            <Button slot="close" variant="tertiary">Close</Button>
            {block.copy}
          </Modal.Footer>
        </Modal.Dialog>
      </Modal.Container>
    </Modal.Backdrop>
  );
}

function TrimDialog({ site, lib }) {
  const [keep, setKeep] = useState(THRESHOLDS.versionStandard);
  const [change, setChange] = useState('');
  const libs = lib ? [lib] : [...site.libraries].sort((a, b) => b.versionBytes - a.versionBytes);
  const old = sum(libs, (l) => l.versionBytes);
  const atStandard = libs.every((l) => l.versioning.mode === 'manual' && l.versioning.limit <= THRESHOLDS.versionStandard);
  return (
    <PlanModal heading={`Plan a version trim: ${lib ? lib.name : `every library in ${site.title}`}`}
      lede={`${bytes(old)} of old versions now. A SharePoint admin runs the trim with their own account; this dashboard can’t.`}
      commandsLabel="Commands for the admin (infra/trim-versions.ps1)" block={useCommandBlock(trimCommands({ tenant: TENANT_NAME, site, lib, keep, standard: THRESHOLDS.versionStandard, change }))}>
      <p className="modal-section">{lib ? 'Library' : 'Libraries'}</p>
      <ul className="modal-files">
        {libs.map((l) => (
          <li key={l.id}>
            <span className="file-name">{l.name}</span>
            <span className="num">{bytes(l.versionBytes)} old versions</span>
            <span className="cell-sub">Now: {l.versioning.mode === 'manual' ? `${num(l.versioning.limit)} major versions` : l.versioning.mode === 'off' ? 'versioning off' : `${l.versioning.mode} limits`} · {num(l.fileCount)} files</span>
          </li>
        ))}
      </ul>
      {atStandard ? (
        <Message severity="info" title="Already at the standard">
          {lib ? 'This library keeps' : 'These libraries keep'} {THRESHOLDS.versionStandard} versions or fewer, so a trim frees only versions from before the limit was set.
        </Message>
      ) : null}
      <NumberField className="confirm-type" value={keep} minValue={1} maxValue={50000} onChange={(v) => { if (Number.isFinite(v) && v >= 1) setKeep(Math.trunc(v)); }}>
        <Label>Major versions to keep per file</Label>
        <NumberField.Group>
          <NumberField.DecrementButton />
          <NumberField.Input />
          <NumberField.IncrementButton />
        </NumberField.Group>
      </NumberField>
      {keep < THRESHOLDS.versionStandard ? <p className="cell-sub">Below the {THRESHOLDS.versionStandard}-version standard: needs its own reason in the change record.</p> : null}
      <ChangeRecordField onChange={setChange} />
      <ul className="modal-notes">
        <li><strong>Old versions are deleted permanently. </strong>A trim bypasses the recycle bin, so they can’t be restored unless a backup holds them.</li>
        <li>Current files are never touched. Each file keeps its newest versions, with their drafts.</li>
        <li>Versions under a retention policy, hold or record label are kept: SharePoint sets an expiry date instead.</li>
        <li>The exact saving depends on how many versions each file has: the preview report shows it. Storage drops as the job runs, often over days.</li>
        <li>A trim doesn’t change the library’s version setting. Set it to the standard too, or the old versions grow back.</li>
      </ul>
    </PlanModal>
  );
}

// Microsoft 365 Archive moves an inactive site out of the storage quota. A SharePoint admin archives it with
// infra/archive-sites.ps1 (architecture §16.7): the dashboard lists the candidates and plans it, nothing more.
function ArchiveDialog({ site }) {
  const [change, setChange] = useState('');
  return (
    <PlanModal heading={`Plan an archive: ${site.title}`}
      lede={`${bytes(site.total)} would leave the active storage quota. A SharePoint admin archives the site with their own account; this dashboard can’t.`}
      commandsLabel="Commands for the admin (infra/archive-sites.ps1)" block={useCommandBlock(archiveCommands({ tenant: TENANT_NAME, site, change }))}>
      <ul className="modal-files">
        <li>
          <span className="file-name">{site.title}</span>
          <span className="num">{bytes(site.total)}</span>
          <span className="cell-sub">Last content change {relDays(site.lastActivityDays)}</span>
        </li>
      </ul>
      <ChangeRecordField onChange={setChange} />
      <ul className="modal-notes">
        <li><strong>Tell the site owners first. </strong>Nobody can open an archived site. Search, retention and eDiscovery keep working.</li>
        <li>Reactivation within 7 days is instant and free. Later it can take up to 24 hours, and Microsoft’s pages disagree about a charge: check the price the admin center shows.</li>
        <li>Archived storage costs ${PRICES.archive.toFixed(2)} per GB a month, and only for the part where archived plus active storage exceed the quota.</li>
        <li>Needs Microsoft 365 Archive turned on, with pay-as-you-go billing. A reactivated site can’t be archived again for about four months.</li>
      </ul>
    </PlanModal>
  );
}

// The open dialog, if any. One at a time, like the old <dialog>.
export function Dialogs() {
  const { dialog } = useStore();
  if (!dialog) return null;
  if (dialog.kind === 'recycle') return <RecycleDialog key="recycle" files={dialog.files} onDone={dialog.onDone} />;
  if (dialog.kind === 'merge') return <MergeDialog key={dialog.group.id} group={dialog.group} />;
  if (dialog.kind === 'trim') return <TrimDialog key={`${dialog.site.id}-${dialog.lib?.id}`} site={dialog.site} lib={dialog.lib} />;
  if (dialog.kind === 'archive') return <ArchiveDialog key={dialog.site.id} site={dialog.site} />;
  return null;
}

