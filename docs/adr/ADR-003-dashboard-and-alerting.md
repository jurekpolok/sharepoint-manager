# ADR-003: Dashboard hosting and alerting

**Status:** Proposed
**Date:** 2026-10-26
**Deciders:** M365 service owner, Security

## Context

We need:

- a clean web dashboard over the Log Analytics data
- Teams and email alerts for: tenant storage > 90 %, site growth > X GB/24 h, uploads > Y GB, and scanner health

The constraints:

- no secrets in code
- least-privilege data access, and the dashboard must not be able to read security logs
- tenant-only access
- O365 connectors in Teams **stopped working in May 2026**
- action groups have **no native Teams action**

## Decision

- **Dashboard:**
  - a small **App Service (Linux B1)** web app: Python backend, static frontend
  - **frontend: React with HeroUI v3**, with a neutral default theme that each organisation can replace with its own ([below](#frontend-component-library-and-theming))
  - **Easy Auth**: single tenant, *assignment required*, plus an **app-role check in code** (`SPM.Reader`), because Global Administrators bypass "assignment required"
  - a system-assigned identity with **Log Analytics Data Reader** limited to the `SPM_*_CL` tables
  - with ids only in Log Analytics (`SPM_FILE_NAMES_IN_LOGS=false`), also **Storage Table Data Reader** on the state store's `spmfindings` table alone, to show flagged files' names ([below](#file-names-when-log-analytics-holds-ids-only))
  - only fixed, parameterised KQL queries, cached for 10 minutes
- **Alerts:**
  - **Azure Monitor log search alert rules**
  - an **action group** that sends email to a shared mailbox
  - a **Logic App** (consumption), which posts a card to a **Teams Workflows webhook**
  - the webhook URL in **Key Vault**, readable only by the Logic App's identity
  - the security-flavoured "mass delete" rule as a **Sentinel analytics rule**

## Options considered

### Dashboard A: App Service web app (chosen)

| Dimension | Assessment |
|---|---|
| Complexity | Low–Medium |
| Cost | ~€12–13/month (B1) |
| Security | single tenant, assignment + role check, managed identity, table-scoped read |
| Fit | full control over UX |

### Dashboard B: Azure Monitor Workbook only

| Dimension | Assessment |
|---|---|
| Complexity | Low |
| Cost | ~free |
| Security | Azure RBAC on the workspace; users need workspace read |
| Fit | functional but generic. Users need Azure portal access |

A good *complement* for Sentinel users, built on the same KQL, and cheap to add later.

### Dashboard C: Azure Static Web Apps

**Rejected:**
- the built-in Entra provider lets **any** Microsoft account sign in
- single-tenant needs a custom provider, which needs the Standard plan
- SWA **managed functions have no managed identity**, so we'd need "bring your own Functions" on Standard

That's more parts than App Service for the same result.

### Dashboard D: HTTP functions on the scanner app

**Rejected:** it would put an internet-facing endpoint on the same app whose identity can read all of SharePoint. Keeping the scanner with zero inbound surface is a core control.

### Alerts A: Azure Monitor log search alerts + Logic App → Workflows (chosen)

- Purpose-built for threshold and health alerts.
- Thresholds are Bicep parameters.
- The webhook secret stays in Key Vault.

### Alerts B: Sentinel analytics rules for everything

Storage thresholds would become security incidents in the SOC queue, which is noise. Used only for the mass-delete rule.

### Alerts C: action group webhook straight to the Workflows URL

- Simpler, with no Logic App.
- But the URL is stored in the action group definition, readable by anyone with read on the resource group.
- The Workflow has to reshape the common alert schema itself.

An acceptable fallback if the Logic App is unwanted.

## Trade-off analysis

App Service costs about €12/month more than a Workbook. In return we get an access model scoped to SPM data only and a UI built for non-Azure users. Separating the scanner identity (reads SharePoint, no inbound) from the dashboard identity (reads SPM tables, inbound, no SharePoint access) means compromising one gives nothing of the other.

## Consequences

- **Easier:**
  - safe sharing with M365 admins who have no Azure access
  - alert thresholds tuned without code changes
- **Harder:**
  - one more app to patch (runtime updates are managed by App Service)
  - the Workflows webhook belongs to a user, so add co-owners
  - payloads ≤ ~28 KB
- **Revisit:**
  - a Workbook for SOC use
  - Graph change notifications if alerts must arrive within minutes

## File names when Log Analytics holds ids only

**Decision (2026-11-02):** when an organisation sets `SPM_FILE_NAMES_IN_LOGS=false` (DPO decision G6), the dashboard backend looks up flagged files' names and links in the state store's `spmfindings` table, by drive id and item id from the Log Analytics rows. The scanner already keeps them there for every open finding and refreshes the links weekly (`UrlAsOf`).

- **Access:** the dashboard identity gets Storage Table Data Reader scoped to the `spmfindings` table only, not the storage account. It can't read the item index, the hashes, the cursors or the code package.
- **What the user sees:** a name only while the finding is open. A closed finding has no row, so the dashboard shows the id and says the file is no longer flagged. A name can be up to 7 days old after a rename.
- **Rejected: Graph on demand** with the signed-in user's delegated rights. Every reader would need a Graph token, which is what the pre-pilot review's H2 warns against, and each page would cost many Graph calls.
- **Cost of the choice:** the dashboard identity now touches the scanner's storage account, one table, read-only. The separation above still holds for SharePoint: the dashboard has no SharePoint access.

## Backend framework

**Decision (2026-11-06):** the backend is **Flask** behind gunicorn, the App Service default for Python. It is a thin layer: sign-in check, request-value checks, fixed queries, JSON. FastAPI was the alternative; its validation and async model bring more dependencies than ten GET routes need. Pinned and hashed like the scanner (`dashboard/backend/requirements.txt`). Code and API: [`dashboard/backend`](../../dashboard/backend/README.md).

## Frontend component library and theming

**Decision:** the dashboard's frontend uses **HeroUI v3** (React 19, Tailwind CSS v4, React Aria) for its components (D22). It ships with a **neutral default theme**. Each organisation can supply its own theme (name, logo, colours, font) and its locale and time zone through a runtime config file, without changing the product's code. An organisation's theme lives in its own private deployment, not in this repository. The prototype in `dashboard/prototype` is built this way.

| Option | For | Against |
|---|---|---|
| **HeroUI v3, neutral default theme, per-organisation themes (chosen)** | Accessible components out of the box (React Aria: keyboard, focus, screen readers); tables with sorting, selection and spanning rows, dialogs, tabs, selects and tooltips that would otherwise be hand-built; free, Apache 2.0, actively maintained; one product for every organisation | HeroUI's shapes and spacing, whatever the theme; React and a build step; a third-party dependency to keep current |
| One organisation's own component library | That organisation's exact look | Ties the product to one organisation; the prototype's hand-built controls show how much would have to be written |
| Hand-built controls (the first prototype) | No dependency | Every control's keyboard, focus and ARIA behaviour is ours to build and test |

**Consequences:**

- **Where HeroUI has no component, it stays our own:** the charts (SVG), the side navigation and the attention list. The icons come from a pinned icon package.
- **Pinned and locked:** exact versions in `package.json`, `package-lock.json` with integrity hashes, installed with `npm ci`. Update deliberately, not on every build (risk R30).
- **No runtime CDN:** the build bundles everything, so the Content Security Policy can stay `self`-only.
- **Themes stay outside the code:** a theme only sets HeroUI's and the app's CSS variables, plus the logo and fonts it brings. The product's own styles name no organisation. How to make a theme is in the dashboard README.

## Action items

1. [x] Bicep: App Service plan B1 + web app, Easy Auth (single tenant), app role, Log Analytics Data Reader with table condition, and Storage Table Data Reader on `spmfindings` when file names stay out of Log Analytics. Done 2026-11-06: `infra/modules/dashboard.bicep`. Easy Auth without a client secret (ID token only) and with the token store off, so a session holds no access token (review H2). The app registration is a manual step (deployment.md step 8).
2. [ ] Bicep: action group, Logic App, Key Vault + secret placeholder (value set out-of-band), 4 alert rules + 1 Sentinel rule.
3. [x] Dashboard design pass (interface-design + dataviz). Component library: HeroUI v3 with a neutral default theme and per-organisation themes.
4. [ ] Build the dashboard on the prototype's structure; add `npm ci && npm run build` to the pipeline.
