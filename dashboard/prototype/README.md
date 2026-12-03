# SharePoint Manager: dashboard prototype

A clickable front-end prototype for reviewing the look and the views before the real build. It uses **sample data for a fictional tenant (contoso)**. It doesn't call Microsoft Graph and shows no real SharePoint data.

Built with **React 19 and HeroUI v3** (on Tailwind CSS v4 and React Aria), in HeroUI's own default theme unless a deployment supplies its own (see [Themes](#themes)). HeroUI is the decided component library for the dashboard (decision D22, [ADR-003](../../docs/adr/ADR-003-dashboard-and-alerting.md)). The versions are pinned in `package.json` and locked in `package-lock.json`.

## Run it

```bash
cd dashboard/prototype && npm ci && npm run dev
```

Then open http://localhost:4174. Vite reloads on every edit. `npm run build` writes a static copy to `dist/` that opens from any folder or static host.

## Code

| Path | Holds |
|---|---|
| `src/App.jsx` | the shell: top bar, side navigation, footer, routing |
| `src/views/` | one file per view |
| `src/components/ui.jsx` | shared pieces on HeroUI: panels (Card), tags (Chip), messages (Alert), tables (Table, EmptyState), filters (TagGroup), search (SearchField), toggles (ToggleButtonGroup), paging (Pagination), links (Link), hints (Tooltip) |
| `src/components/actions.jsx` | the operator actions and admin plans: confirmations (AlertDialog), plans (Modal) |
| `src/components/charts.jsx` | the charts, hand-built in SVG (HeroUI has none) |
| `src/lib/` | the runtime config (`config.js`), formatters, derived lists, the app state store and hash routing |
| `src/styles/` | `app.css`, which takes its colours from HeroUI's variables, and `tokens.css`, the neutral scales |
| `src/data/mock.js` | the sample data |

## Views

The views follow the [design pass against real pilot data](../../docs/dashboard-design-pass.md). The first build is **read-only**: the actions below appear only with `"actions": true` in `config.json`.

| View | Shows |
|---|---|
| Overview | tenant storage as layers (files / version history / recycle bin / headroom) against the quota and the 80% and 90% lines; without a quota, the storage used only. "At least" when some sites couldn't be read. A needs-attention list; the trend since the first scan; growth and changes (7 or 30 days, once the history covers them); flagged files by type; largest sites |
| Sites | all sites with storage layers, growth, version share, last change and flags. Click a site for its own page |
| Flagged files | large, unexpected-type, old, duplicate and version-heavy files, filterable by type and site; approved exceptions under their own filter |
| Site page | storage layers and trend; libraries with current files, old versions and their version limits (system libraries behind a switch), and the limit the site gives new libraries; every file by type (by size or by number) and the largest extensions, "other" included; flagged files, governance checks, duplicates, changes and the recycle bin |
| Duplicates | groups with the same content hash and size, and the extra space they use |
| Changes | new, changed and deleted files since the last run, 24 h, 7 or 30 days (as far as the history goes); large uploads; the mass-delete security event, or a note that there were none |
| Governance | stale sites, libraries off the 10-version standard (system libraries aren't checked), empty sites, very large libraries |
| Recycle bins | per site: one figure from the site quota when the bin can't be read (the usual case with read-only permissions), or the first stage (counts toward storage) and second stage (doesn't) when it can; links to each site's recycle bin |
| Scanner | run health, run durations, SharePoint throttling budget, data freshness, the alert rules the deployment creates, thresholds; the action log when actions are on |

**Sample switches.** The query string, before the `#`, shows the states a real deployment goes through:

| Switch | Default | Shows |
|---|---|---|
| `?history=90` | 9 days | days of daily snapshots. Growth over 7 and 30 days, and the unusual-growth check (14 days), appear once the history covers them |
| `?quota=unknown` | quota set | no tenant quota yet (`SPM_TENANT_QUOTA_BYTES` empty): no 80%/90% lines, no forecast |
| `?bins=readable` | most bins sized from the site quota | every recycle bin read by stage |

For example http://localhost:4174/?history=3&quota=unknown#/overview.

**Actions (simulated, only with `"actions": true`):**
- Operators can select flagged files and move them to the recycle bin from Flagged files, a site's page or Duplicates.
- In Duplicates, **Merge into one** keeps the copy marked Keep and replaces the others with links to it (v0.4, architecture section 16.5). Copies in other sites need an extra confirmation.
- On a site page, **Plan a trim** (per library or the whole site) shows the old versions, the rule (keep 10 versions by default) and the commands a SharePoint admin runs with `infra/trim-versions.ps1` (proposed v0.5, architecture section 16.6). The dashboard itself never trims.
- The flow includes the confirm dialog, type-to-confirm from 10 files, a 50-file limit, and grouped results (moved / no access / changed since scan / record label / kept by retention).
- The footer link switches between the operator and reader roles.
- Nothing is sent anywhere.

The Archive view (proposed v0.6) is left out until that version; its file stays in `src/views/`.

## Configuration

Each deployment can put a `config.json` next to `index.html`. Every key is optional; a missing file or a value that doesn't check out leaves the default. The file is public, like the rest of the app: never put secrets in it.

| Key | Default | Meaning |
|---|---|---|
| `theme` | none: HeroUI's default theme | a stylesheet, relative to the app (`theme/theme.css`), loaded before the first render |
| `logo` | none: the name only | an SVG, relative to the app, drawn in the top bar's text colour |
| `locale` | `en-GB` | number, date and time format, a BCP 47 tag such as `en-US`, `nb-NO` or `en-NO` (English with Norwegian numbers) |
| `timeZone` | the viewer's own | an IANA time zone such as `Europe/London` |
| `privacyController` | none | who is responsible for the data, shown on the Privacy page |
| `privacyContact` | none: "Ask your administrator" | an email address for privacy questions |
| `privacyNotice` | none | an `https` link to your full privacy statement |
| `dataSource` | `sample` | `api` reads the backend's API ([dashboard/backend](../backend/README.md)) instead of the built-in sample data; set it in the deployed `config.json` |
| `actions` | `false` | `true` turns on the operator actions (v0.3). Leave it off until the go-live conditions in architecture section 16.4 are met |

[`config.example.json`](config.example.json) shows every key; its `theme` and `logo` point to files of your own, so remove those two keys if you have no theme (`package.sh` stops when a named file is missing). Keep your organisation's `config.json` and theme in your private deployment repository. To preview them, copy both into `public/` (git ignores them there); for a deployment, `dashboard/package.sh` puts them in the package.

## Themes

A theme is a stylesheet that sets CSS variables, so the app's own CSS never changes:

- **HeroUI's variables** for colours, radius, shadows and font: `--background`, `--foreground`, `--surface`, `--muted`, `--border`, `--accent`, the status colours and their `-soft` variants, `--font-sans` and so on. The app's CSS uses these too.
- **The scales** in [`src/styles/tokens.css`](src/styles/tokens.css): spacing, type, radii, icon sizes and motion.
- **The dashboard's hooks:** `--spm-topbar-bg`, `--spm-topbar-fg`, `--spm-topbar-border`, `--spm-topbar-shadow` (the top bar), and `--spm-info-bg`, `--spm-info-fg` (info tags).

Set them on `:root`, and again under `.dark, [data-theme="dark"]` for dark mode where they differ. Leave the selectors unlayered so they win over HeroUI's defaults. A theme can `@import` its own token file and fonts, relative to itself. Check contrast after theming: secondary text and tags need 4.5:1 in both modes.

## Design

- **Icons:** Google's Material Symbols, Rounded (`@material-symbols/svg-400`, pinned, Apache-2.0). `src/components/Icon.jsx` draws them inline so they take the text colour, and bundles only the names it lists.
- **Default look:** HeroUI's default theme, cards with the raised shadow on the page background, sentence case, and the locale's own number and time format.
- **Chart colours:**
  - The storage layers are teal for files, orange for version history and purple for the recycle bin.
  - Light and dark use their own steps, checked with the dataviz palette validator: colour-blind safe and ≥ 3:1 against the card surface. The chart neutrals (headroom, grid lines, axes) follow the theme's variables.
- **Dark mode:** follows the system setting, or use the toggle in the top bar.

## Known gaps (prototype only)

- **Links:** "Open" file links are disabled.
- **Accessibility:** has keyboard focus, table twins for the trend chart and ARIA labels, but no audit has been run yet.
