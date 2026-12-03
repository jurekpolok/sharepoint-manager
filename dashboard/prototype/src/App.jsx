// The shell: top bar, side navigation, the current view and the footer. Views live in src/views.

import { useEffect } from 'react';
import { Button, Chip, Tooltip } from '@heroui/react';
import { data } from './data/index.js';
import { counted, duplicates, offStandard, siteById, siteSegments, sites, staleSites, tenant } from './lib/derived.js';
import { config } from './lib/config.js';
import { bytes, fmtTime, num, pct } from './lib/format.js';
import { useRoute } from './lib/router.js';
import { actionsOn, canSwitchRole, isOperator, setTheme, update, useStore } from './lib/store.js';
import { ChartTooltip, MiniStrata, hideTip } from './components/charts.jsx';
import { Dialogs } from './components/actions.jsx';
import { Tip } from './components/ui.jsx';
import { Icon } from './components/Icon.jsx';
import Overview from './views/Overview.jsx';
import Sites from './views/Sites.jsx';
import Site from './views/Site.jsx';
import Files from './views/Files.jsx';
import Duplicates from './views/Duplicates.jsx';
import Recycle from './views/Recycle.jsx';
import Changes from './views/Changes.jsx';
import Governance from './views/Governance.jsx';
import Archive from './views/Archive.jsx';
import Scanner from './views/Scanner.jsx';
import Privacy from './views/Privacy.jsx';

const VIEWS = { overview: Overview, sites: Sites, site: Site, files: Files, duplicates: Duplicates, recycle: Recycle, changes: Changes, governance: Governance, archive: Archive, scanner: Scanner, privacy: Privacy };

const NAV = [
  ['overview', 'Overview', null, 'home'],
  ['sites', 'Sites', sites.length, 'language'],
  ['files', 'Flagged files', counted.length, 'flag'],
  ['duplicates', 'Duplicates', duplicates.length, 'content_copy'],
  ['recycle', 'Recycle bins', null, 'delete'],
  ['changes', 'Changes', null, 'history'],
  ['governance', 'Governance', staleSites.length + offStandard.length, 'shield'],
  ['archive', 'Archive', null, 'inventory_2'],
  ['scanner', 'Scanner', null, 'monitoring'],
];

const NEXT_THEME = { system: 'light', light: 'dark', dark: 'system' };
const THEME_ICON = { system: 'contrast', light: 'light_mode', dark: 'dark_mode' };

function ThemeButton({ theme }) {
  const label = `Theme: ${theme}`;
  return (
    <Tooltip delay={400}>
      <Button isIconOnly size="sm" variant="ghost" className="on-brand" aria-label={`${label}. Switch to ${NEXT_THEME[theme]}.`}
        onPress={() => setTheme(NEXT_THEME[theme])}>
        <Icon name={THEME_ICON[theme]} />
      </Button>
      <Tooltip.Content>{label}</Tooltip.Content>
    </Tooltip>
  );
}

export default function App() {
  const store = useStore();
  const { view, params, key } = useRoute();
  const operator = isOperator();
  const current = view === 'site' ? 'sites' : view;
  const share = tenant.quota ? tenant.used / tenant.quota : null;
  const atLeast = tenant.complete ? '' : 'at least ';
  const View = VIEWS[view];

  useEffect(() => {
    hideTip();
    const page = view === 'site' ? siteById.get(params.get('id'))?.title ?? 'Site' : NAV.find(([id]) => id === view)?.[1] ?? 'Privacy';
    document.title = `${page} · SharePoint Manager`;
  }, [key]);

  return (
    <div className="app">
      <a className="skip-link" href="#main" onClick={(e) => { e.preventDefault(); document.getElementById('main').focus(); }}>Skip to content</a>
      <header className="topbar">
        <a className="brand" href="#/overview">
          {config.logo ? <span className="brand-logo" style={{ '--spm-logo': `url("${new URL(config.logo, document.baseURI).href}")` }} aria-hidden="true" /> : null}
          <span className="brand-name">SharePoint Manager</span>
        </a>
        <span className="topbar-tenant">{data.tenantHost}</span>
        {data.source === 'sample' ? <Chip size="sm" variant="soft" className="proto-tag">Prototype · sample data</Chip> : null}
        <div className="topbar-end">
          <Tip content={operator ? 'You can move flagged files to the recycle bin' : 'You can view, not change'}>
            <Chip size="sm" variant="tertiary" className="role-tag">{operator ? 'Operator' : 'Reader'}</Chip>
          </Tip>
          <span className="freshness"><Icon name="schedule" size="xs" />Scanned {fmtTime(data.lastRun)} · next {fmtTime(data.nextRun)}</span>
          <ThemeButton theme={store.theme} />
        </div>
      </header>
      <nav className="sidenav" aria-label="Sections">
        <ul className="nav-list">
          {NAV.map(([id, label, count, icon]) => (
            <li key={id}>
              <a className="nav-link" href={`#/${id}`} aria-current={id === current ? 'page' : undefined}>
                <Icon name={icon} /><span className="nav-text">{label}</span>
                {count != null ? <span className="nav-count num">{num(count)}</span> : null}
              </a>
            </li>
          ))}
        </ul>
        <div className="nav-foot">
          <p className="eyebrow">Tenant storage</p>
          {tenant.quota ? (
            <>
              <MiniStrata segments={[...siteSegments(tenant), { label: 'Headroom', value: Math.max(tenant.quota - tenant.used, 0), color: 'var(--spm-headroom)' }]}
                shareOf="the quota" label={`${atLeast}${pct(share)} of the quota used`} />
              <p className="nav-foot-text num">{atLeast}{pct(share)} of {bytes(tenant.quota)}</p>
            </>
          ) : (
            <>
              <MiniStrata segments={siteSegments(tenant)} shareOf="the storage used" label={`${atLeast}${bytes(tenant.used)} used, no quota set`} />
              <p className="nav-foot-text num">{atLeast}{bytes(tenant.used)} used · no quota set</p>
            </>
          )}
          <p className="nav-foot-text muted">{actionsOn() ? 'Changes files only when an operator chooses.' : 'Read-only. Never changes content.'} <a href="#/privacy" aria-current={view === 'privacy' ? 'page' : undefined}>Privacy</a></p>
        </div>
      </nav>
      <main className="main" id="main" tabIndex={-1}>
        <View key={key} params={params} />
        {canSwitchRole() ? (
          <footer className="page-foot">
            <Button size="sm" variant="ghost" className="foot-toggle"
              onPress={() => update((s) => { s.session.role = operator ? 'reader' : 'operator'; s.actions.selection.clear(); })}>
              {operator ? 'View as a reader' : 'View as an operator'}
            </Button>
          </footer>
        ) : null}
      </main>
      <Dialogs />
      <ChartTooltip />
    </div>
  );
}
