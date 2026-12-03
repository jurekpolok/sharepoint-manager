// Shared building blocks on HeroUI v3 (Card, Chip, Alert, Table, EmptyState, TagGroup, SearchField, ToggleButtonGroup,
// Pagination, Checkbox, Link, Tooltip), styled in styles/app.css.

import {
  Alert, Card, Checkbox, Chip, CloseButton, EmptyState, Link, Pagination, SearchField, Table, Tag, TagGroup, ToggleButton,
  ToggleButtonGroup, Tooltip,
} from '@heroui/react';
import { THRESHOLDS, CATEGORY_LABEL } from '../data/mock.js';
import { data } from '../data/index.js';
import { PAGE_SIZE, siteById } from '../lib/derived.js';
import { bytes, fmtDate, fmtDay, num } from '../lib/format.js';
import { go, siteHref } from '../lib/router.js';
import { isMerged, isRecycled } from '../lib/store.js';
import { Icon } from './Icon.jsx';

/* ---------- page and panels ---------- */

export function PageHead({ title, lede, actions }) {
  return (
    <header className="page-head">
      <div>
        <h1 className="page-title">{title}</h1>
        {lede ? <p className="page-lede">{lede}</p> : null}
      </div>
      {actions ? <div className="page-actions">{actions}</div> : null}
    </header>
  );
}

// A card with an optional header (title, description, action) and footer. `flush` drops the body padding for tables.
export function Panel({ title, sub, action, flush, className = '', footer, children }) {
  return (
    <Card className={`spm-panel${flush ? ' spm-panel-flush' : ''} ${className}`}>
      {title ? (
        <Card.Header className="spm-panel-head">
          <div className="min-w-0">
            <Card.Title className="card-title">{title}</Card.Title>
            {sub ? <Card.Description className="card-sub">{sub}</Card.Description> : null}
          </div>
          {action || null}
        </Card.Header>
      ) : null}
      <Card.Content className="spm-panel-body">{children}</Card.Content>
      {footer ? <Card.Footer className="card-foot">{footer}</Card.Footer> : null}
    </Card>
  );
}

export function Stat({ label, value, sub, small, children }) {
  return (
    <Card className="spm-panel stat">
      <p className="stat-label">{label}</p>
      <p className={`stat-value${small ? ' stat-value-sm' : ''}`}>{value}</p>
      {children}
      {sub != null ? <p className="stat-sub num">{sub}</p> : null}
    </Card>
  );
}

/* ---------- status: tags and messages ---------- */

// Tones on HeroUI chips. HeroUI has no "info" colour, so info takes the --spm-info-* theme hooks through a class.
const TONES = {
  success: { color: 'success', icon: 'check_circle' },
  warning: { color: 'warning', icon: 'warning' },
  danger: { color: 'danger', icon: 'error' },
  info: { color: 'default', icon: 'info', className: 'spm-chip-info' },
  neutral: { color: 'default' },
  brand: { color: 'accent' },
  trend: { color: 'default', icon: 'trending_up' },
  flat: { color: 'default', icon: 'trending_flat' },
};

export function StatusTag({ tone = 'neutral', children }) {
  const t = TONES[tone] || TONES.neutral;
  return (
    <Chip size="sm" variant="soft" color={t.color} className={`spm-chip ${t.className || ''}`}>
      {t.icon ? <Icon name={t.icon} size="xs" /> : null}
      <Chip.Label>{children}</Chip.Label>
    </Chip>
  );
}

const ALERT_STATUS = { success: 'success', warning: 'warning', danger: 'danger', info: 'default' };

// `children` go under the title; `extra` (a list, say) below that, outside the description paragraph.
export function Message({ severity = 'info', title, children, extra, onClose }) {
  return (
    <Alert status={ALERT_STATUS[severity]} className="spm-message" role={severity === 'danger' ? 'alert' : undefined}>
      <Alert.Indicator />
      <Alert.Content>
        {title ? <Alert.Title>{title}</Alert.Title> : null}
        {children ? <Alert.Description>{children}</Alert.Description> : null}
        {extra || null}
      </Alert.Content>
      {onClose ? <CloseButton aria-label="Dismiss" onPress={onClose} /> : null}
    </Alert>
  );
}

// A short explanation on hover or keyboard focus. The trigger takes focus itself, so it also works around disabled
// controls and plain tags.
export function Tip({ content, children }) {
  return (
    <Tooltip delay={300}>
      <Tooltip.Trigger className="spm-tip" tabIndex={0}>{children}</Tooltip.Trigger>
      <Tooltip.Content showArrow className="spm-tip-content">{content}</Tooltip.Content>
    </Tooltip>
  );
}

/* ---------- filters and controls ---------- */

export function Search({ label, value, onChange }) {
  return (
    <SearchField aria-label={label} value={value} onChange={onChange} className="spm-search">
      <SearchField.Group>
        <SearchField.SearchIcon />
        <SearchField.Input placeholder={label} />
        <SearchField.ClearButton />
      </SearchField.Group>
    </SearchField>
  );
}

// Filter chips that change the URL: one selected at a time.
export function FilterTags({ label, items, selected }) {
  return (
    <TagGroup aria-label={label} selectionMode="single" disallowEmptySelection selectedKeys={new Set([selected])}
      onSelectionChange={(keys) => { const it = items.find((i) => i.key === [...keys][0]); if (it) go(it.href); }}
      className="spm-filter-tags">
      <TagGroup.List>
        {items.map((i) => (
          <Tag key={i.key} id={i.key} textValue={i.count != null ? `${i.label} ${i.count}` : i.label}>
            {i.label}
            {i.count != null ? <span className="chip-count num">{num(i.count)}</span> : null}
          </Tag>
        ))}
      </TagGroup.List>
    </TagGroup>
  );
}

// One of a few options.
export function Segmented({ label, options, value, onChange }) {
  return (
    <ToggleButtonGroup aria-label={label} selectionMode="single" disallowEmptySelection size="sm" selectedKeys={new Set([value])}
      onSelectionChange={(keys) => { const k = [...keys][0]; if (k != null && k !== value) onChange(k); }}>
      {options.map((o, i) => (
        <ToggleButton key={o.value} id={o.value}>{i > 0 ? <ToggleButtonGroup.Separator /> : null}{o.label}</ToggleButton>
      ))}
    </ToggleButtonGroup>
  );
}

/* ---------- tables ---------- */

const SelectBox = ({ label }) => (
  <Checkbox aria-label={label} slot="selection">
    <Checkbox.Content><Checkbox.Control><Checkbox.Indicator /></Checkbox.Control></Checkbox.Content>
  </Checkbox>
);

// Columns: { key, label, align: 'r', sort(row), render(row), width, title, nowrap }.
// sort: { key, dir } with onSort(key); selection: { keys: Set, onChange(Set), disabledKeys, label(row) }.
export function DataTable({ columns, rows, rowKey = (r) => r.id, sort, onSort, onRowAction, rowClass, selection,
  empty = 'Nothing matches these filters.', caption }) {
  const byKey = onRowAction ? new Map(rows.map((r) => [rowKey(r), r])) : null;
  const sortable = (c) => Boolean(c.sort && onSort);
  return (
    <Table className="spm-table" variant="secondary">
      <Table.ScrollContainer>
        <Table.Content aria-label={caption}
          sortDescriptor={sort ? { column: sort.key, direction: sort.dir < 0 ? 'descending' : 'ascending' } : undefined}
          onSortChange={onSort ? (d) => onSort(d.column) : undefined}
          selectionMode={selection ? 'multiple' : 'none'}
          selectedKeys={selection?.keys}
          onSelectionChange={selection ? (keys) => selection.onChange(keys === 'all' ? new Set(rows.map(rowKey)) : keys) : undefined}
          disabledKeys={selection?.disabledKeys}
          onRowAction={onRowAction ? (key) => onRowAction(byKey.get(key)) : undefined}>
          <Table.Header>
            {selection ? <Table.Column id="select" className="spm-col-select"><SelectBox label="Select all on this page" /></Table.Column> : null}
            {columns.map((c, i) => (
              <Table.Column key={c.key} id={c.key} isRowHeader={i === 0} allowsSorting={sortable(c)} title={c.title}
                className={c.align === 'r' ? 'spm-r' : undefined} style={c.width ? { width: c.width } : undefined}>
                {sortable(c)
                  ? ({ sortDirection }) => <Table.SortableColumnHeader sortDirection={sortDirection}>{c.label}</Table.SortableColumnHeader>
                  : c.label}
              </Table.Column>
            ))}
          </Table.Header>
          <Table.Body renderEmptyState={() => <EmptyState className="spm-empty">{empty}</EmptyState>}>
            {rows.map((row) => (
              <Table.Row key={rowKey(row)} id={rowKey(row)} className={rowClass ? rowClass(row) : undefined}>
                {selection ? <Table.Cell className="spm-col-select"><SelectBox label={selection.label(row)} /></Table.Cell> : null}
                {columns.map((c) => (
                  <Table.Cell key={c.key} className={[c.align === 'r' ? 'spm-r num' : '', c.nowrap ? 'nowrap' : ''].join(' ').trim() || undefined}>
                    {c.render(row)}
                  </Table.Cell>
                ))}
              </Table.Row>
            ))}
          </Table.Body>
        </Table.Content>
      </Table.ScrollContainer>
    </Table>
  );
}

export function Pager({ page, total, onPage }) {
  const pages = Math.ceil(total / PAGE_SIZE);
  if (pages <= 1) return null;
  return (
    <Pagination size="sm" className="spm-pager">
      <Pagination.Summary className="num">{num(page * PAGE_SIZE + 1)}-{num(Math.min(total, (page + 1) * PAGE_SIZE))} of {num(total)}</Pagination.Summary>
      <Pagination.Content>
        <Pagination.Item>
          <Pagination.Previous isDisabled={page === 0} onPress={() => onPage(page - 1)}><Pagination.PreviousIcon /><span>Previous</span></Pagination.Previous>
        </Pagination.Item>
        <Pagination.Item>
          <Pagination.Next isDisabled={page >= pages - 1} onPress={() => onPage(page + 1)}><span>Next</span><Pagination.NextIcon /></Pagination.Next>
        </Pagination.Item>
      </Pagination.Content>
    </Pagination>
  );
}

// A table's own state: sort toggles direction on the same column, otherwise starts descending (ascending for names).
export function toggleSort(state, key) {
  if (state.sort === key) state.dir *= -1;
  else { state.sort = key; state.dir = key === 'title' || key === 'name' ? 1 : -1; }
  state.page = 0;
}

/* ---------- cells ---------- */

export function SiteLink({ site, sub }) {
  return (
    <div className="cell-site">
      <Link className="cell-link" href={siteHref(site)}>{site.title}</Link>
      {sub ? <span className="cell-sub">{sub}</span> : null}
    </div>
  );
}

export function FileName({ f }) {
  return (
    <div className="cell-file">
      <span className="file-name">{f.name}</span>
      <span className="cell-sub">{siteById.get(f.siteId).title} · <FolderLink f={f} /></span>
    </div>
  );
}

// Links into SharePoint, in a new tab. With sample data they're disabled and the tooltip says where they'd go.
// Only https links on the tenant's own SharePoint host are followed.
const safeHref = (url) => {
  try {
    const u = new URL(url);
    return u.protocol === 'https:' && u.host === data.tenantHost ? u.href : null;
  } catch { return null; }
};

function SharePointLink({ label, tip, href }) {
  const target = data.source === 'live' ? safeHref(href) : null;
  if (data.source === 'live' && !target) return null;
  return (
    <Tip content={tip}>
      {target
        ? <Link className="file-link" href={target} target="_blank" rel="noopener noreferrer">{label}<Icon name="open_in_new" size="xs" /></Link>
        : <Link isDisabled className="file-link">{label}<Icon name="open_in_new" size="xs" /></Link>}
    </Tip>
  );
}

export const FileLink = ({ f }) => (
  <SharePointLink label="Open" href={f.webUrl}
    tip={data.source === 'live' ? `Opens the file in SharePoint. Link as of ${fmtDay(f.urlAsOf)}.` : `Opens the file in SharePoint. Disabled in the prototype. Link as of ${fmtDay(f.urlAsOf)}.`} />
);

// The file's library and folders; opens that folder in SharePoint (with the reader's own access) when there is a link.
export function FolderLink({ f }) {
  const text = f.location ?? f.library;
  const target = data.source === 'live' ? safeHref(f.folderUrl) : null;
  if (!target) return text;
  return (
    <Tip content="Opens the folder in SharePoint.">
      <Link className="folder-link" href={target} target="_blank" rel="noopener noreferrer">{text}</Link>
    </Tip>
  );
}

export const BinLink = ({ label = 'Open recycle bin in SharePoint', site }) => (
  <SharePointLink label={label} href={site ? `${site.url}/_layouts/15/RecycleBin.aspx` : null}
    tip={data.source === 'live' ? 'Opens the site’s recycle bin in SharePoint.' : 'Opens the site’s recycle bin (/_layouts/15/RecycleBin.aspx) in SharePoint. Disabled in the prototype.'} />
);

// When file names come from the findings table and it couldn't be read, the pages show ids; this says why.
export const NamesNotice = () => (data.namesAvailable === false ? (
  <Message severity="warning" title="File names couldn’t be read">
    The flagged files are shown by id. The dashboard reads names from the scanner’s findings table, and that read failed; the app log says why.
  </Message>
) : null);

// The backend sends at most a set number of flagged files, largest first. Above that the lists and their totals
// leave out the smallest ones; this says so.
export const TruncatedNotice = () => (data.snapshotTruncated ? (
  <Message severity="warning" title={`Only the ${num(data.snapshotTruncated)} largest flagged files are shown`}>
    There are more. The smaller ones aren’t in these lists, counts or totals.
  </Message>
) : null);

export function VersionTag({ v }) {
  if (v.mode === 'system') return <StatusTag tone="neutral">System library</StatusTag>;
  if (v.mode === 'tenant') return <StatusTag tone="neutral">Organisation default</StatusTag>;
  if (v.mode === 'off') return <StatusTag tone="danger">Versioning off</StatusTag>;
  if (v.mode === 'automatic') return <StatusTag tone="info">Automatic limits</StatusTag>;
  if (v.mode === 'time') return <StatusTag tone="info">Time limits</StatusTag>;
  if (v.limit === THRESHOLDS.versionStandard) return <StatusTag tone="success">{v.limit} versions</StatusTag>;
  return <StatusTag tone="warning">{num(v.limit)} versions</StatusTag>;
}

export function SiteFlags({ site }) {
  if (site.archived) return <StatusTag tone="neutral">{['reactivating', 'inventoryReactivating'].includes(site.archiveStatus) ? 'Reactivating' : 'Archived'}</StatusTag>;
  return (
    <div className="flags">
      {site.lastActivityDays > THRESHOLDS.staleDays ? <StatusTag tone="neutral">Stale</StatusTag> : null}
      {site.growthAnomaly ? <StatusTag tone="warning">Unusual growth</StatusTag> : null}
      {site.growth7 >= THRESHOLDS.fastGrowth7d ? <StatusTag tone="info">Fast growth</StatusTag> : null}
      {site.nonStandardLibraries ? <StatusTag tone="neutral">Versions ×{site.nonStandardLibraries}</StatusTag> : null}
      {site.empty ? <StatusTag tone="neutral">Empty</StatusTag> : null}
    </div>
  );
}

export function FileFlags({ f }) {
  return (
    <div className="flags">
      {f.approved ? (
        <Tip content={`${f.approved.reason} (${f.approved.ref})`}><StatusTag tone="success">Approved until {fmtDate(f.approved.until)}</StatusTag></Tip>
      ) : null}
      {isMerged(f) ? <StatusTag tone="brand">Replaced by a link</StatusTag> : isRecycled(f) ? <StatusTag tone="brand">In recycle bin</StatusTag> : null}
      <StatusTag tone="neutral">{CATEGORY_LABEL[f.category]}</StatusTag>
      {f.isLarge ? <StatusTag tone="warning">Large</StatusTag> : null}
      {f.isCold ? <StatusTag tone="neutral">Untouched 2 years</StatusTag> : null}
      {f.dupGroup ? <StatusTag tone="info">Duplicate</StatusTag> : null}
      {f.versionHeavy ? <StatusTag tone="warning">{num(f.versionHeavy.count)} versions · {bytes(f.versionHeavy.bytes)} old</StatusTag> : null}
    </div>
  );
}
