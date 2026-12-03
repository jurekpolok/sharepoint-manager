// Likely duplicates: groups of files with the same content hash and size. A row opens the group's copies, where an
// operator picks the copy to keep and merges the rest into links to it, or moves single copies to the recycle bin.
// HeroUI Table; an open group adds a row whose single cell spans every column (React Aria's colSpan).

import { Button, Radio, RadioGroup, Table } from '@heroui/react';
import { data } from '../data/index.js';
import { THRESHOLDS, CATEGORY_LABEL } from '../data/mock.js';
import { duplicates, pageOf, siteById, sum } from '../lib/derived.js';
import { bytes, fmtDate, num } from '../lib/format.js';
import { canMergeDuplicates, isMerged, isOperator, isRecycled, update, useStore } from '../lib/store.js';
import { confirmMerge, keptCopy, liveCopies, RecycleButton, ResultMessage } from '../components/actions.jsx';
import { Icon } from '../components/Icon.jsx';
import { FileLink, FolderLink, PageHead, Pager, Panel, Stat, StatusTag, NamesNotice, TruncatedNotice } from '../components/ui.jsx';

const HEADS = ['File', 'Type', 'Size', 'Copies', 'Extra space', 'Where'];
const COPIES = ':copies'; // id suffix of a group's detail row

const toggle = (id) => update((s) => {
  if (s.ui.dups.expanded.has(id)) s.ui.dups.expanded.delete(id);
  else s.ui.dups.expanded.add(id);
});

function CopyList({ group, files, live, keep, merged, canMerge }) {
  const items = files.map((f) => (
    <li key={f.id}>
      {canMerge ? (
        <span className="keep-choice">
          {isRecycled(f) ? null : (
            <Radio value={f.id}>
              <Radio.Content><Radio.Control><Radio.Indicator /></Radio.Control>Keep</Radio.Content>
            </Radio>
          )}
        </span>
      ) : null}
      <span className="file-name">{f.name}</span>
      <span className="cell-sub">{siteById.get(f.siteId).title} · <FolderLink f={f} /></span>
      <span className="cell-sub">Modified {fmtDate(f.modified)}</span>
      <span className="copy-actions">
        {isMerged(f) ? <StatusTag tone="brand">Replaced by a link</StatusTag>
          : merged && f.id === keep.id ? <StatusTag tone="success">Kept</StatusTag> : null}
        {isMerged(f) ? null : <FileLink f={f} />}
        {isMerged(f) || (merged && f.id === keep.id) ? null
          : <RecycleButton f={f} disabledReason={live.length <= 1 ? 'Keep at least one copy' : null} />}
      </span>
    </li>
  ));
  if (!canMerge) return <ul className="copy-list">{items}</ul>;
  return (
    <RadioGroup aria-label={`Copy of ${files[0].name} to keep`} value={keep.id}
      onChange={(id) => update((s) => { s.ui.dups.keep.set(group.id, id); })}>
      <ul className="copy-list has-keep">{items}</ul>
    </RadioGroup>
  );
}

// A group's row and, when open, its detail row. Returned as an array: Table.Body takes rows, not fragments.
function groupRows({ group, operator, expanded }) {
  const files = group.copies.map((id) => data.findingsById.get(id));
  const siteNames = [...new Set(files.map((f) => siteById.get(f.siteId).title))];
  const live = liveCopies(group);
  const keep = keptCopy(group);
  const merged = files.some(isMerged) && live.length === 1;
  const canMerge = canMergeDuplicates() && live.length > 1;
  const rows = [
    <Table.Row key={group.id} id={group.id} className="cursor-pointer">
      <Table.Cell>
        <span className="inline-flex items-center gap-2">
          <Button isIconOnly size="sm" variant="ghost" aria-expanded={expanded} aria-label={expanded ? 'Hide the copies' : 'Show the copies'}
            onPress={() => toggle(group.id)}>
            <Icon name={expanded ? 'keyboard_arrow_down' : 'chevron_right'} size="xs" />
          </Button>
          <span className="file-name">{files[0].name}</span>
          {merged ? <StatusTag tone="brand">Merged</StatusTag> : null}
        </span>
      </Table.Cell>
      <Table.Cell><StatusTag tone="neutral">{CATEGORY_LABEL[group.category]}</StatusTag></Table.Cell>
      <Table.Cell className="spm-r num">{bytes(group.size)}</Table.Cell>
      <Table.Cell className="spm-r num">{num(files.length)}</Table.Cell>
      <Table.Cell className="spm-r num strong">{bytes(group.size * Math.max(live.length - 1, 0))}</Table.Cell>
      <Table.Cell>
        <span className="cell-sub">
          {siteNames.length === 1 ? `${siteNames[0]} (different libraries)` : `${siteNames.slice(0, 2).join(', ')}${siteNames.length > 2 ? ` +${siteNames.length - 2}` : ''}`}
        </span>
      </Table.Cell>
    </Table.Row>,
  ];
  if (expanded) {
    rows.push(
      <Table.Row key={group.id + COPIES} id={group.id + COPIES} className="detail-row">
        <Table.Cell colSpan={HEADS.length}>
          <CopyList group={group} files={files} live={live} keep={keep} merged={merged} canMerge={canMerge} />
          {canMerge ? (
            <div className="copy-merge">
              <p className="cell-sub">{live.length === 2 ? 'The other copy becomes a link' : `The other ${num(live.length - 1)} copies become links`} to the kept file.</p>
              <Button size="sm" variant="danger" onPress={() => confirmMerge(group)}>Merge into one</Button>
            </div>
          ) : null}
        </Table.Cell>
      </Table.Row>,
    );
  }
  return rows;
}

export default function Duplicates() {
  const { ui } = useStore();
  const st = ui.dups;
  const copies = sum(duplicates, (g) => g.copies.length);
  const operator = isOperator();
  return (
    <>
      <PageHead title="Likely duplicates"
        lede={`Same content in more than one place, ${bytes(THRESHOLDS.duplicateMin)} or more`} />
      <NamesNotice />
      <TruncatedNotice />
      <ResultMessage />
      <div className="stat-row stat-row-page">
        <Stat label="Duplicate groups" value={num(duplicates.length)} />
        <Stat label="Files involved" value={num(copies)} />
        <Stat label="Space used by extra copies" value={bytes(sum(duplicates, (g) => g.size * Math.max(liveCopies(g).length - 1, 0)))} />
      </div>
      <Panel flush>
        <Table className="spm-table" variant="secondary">
          <Table.ScrollContainer>
            <Table.Content aria-label="Likely duplicates" onRowAction={(key) => { if (!String(key).endsWith(COPIES)) toggle(key); }}>
              <Table.Header>
                {HEADS.map((h, i) => <Table.Column key={h} id={h} isRowHeader={i === 0} className={i >= 2 && i <= 4 ? 'spm-r' : undefined}>{h}</Table.Column>)}
              </Table.Header>
              <Table.Body>
                {pageOf(duplicates, st.page).flatMap((g) => groupRows({ group: g, operator, expanded: st.expanded.has(g.id) }))}
              </Table.Body>
            </Table.Content>
          </Table.ScrollContainer>
        </Table>
        <Pager page={st.page} total={duplicates.length} onPage={(p) => update((s) => { s.ui.dups.page = p; })} />
      </Panel>
    </>
  );
}
