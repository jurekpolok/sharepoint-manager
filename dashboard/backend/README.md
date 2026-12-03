# SharePoint Manager: dashboard backend

A small Flask app for App Service (Linux, Python 3.12). It serves the built frontend from `static/` and a JSON API under `/api`, which is read-only unless operator actions are turned on. Every query is fixed KQL over the `SPM_*_CL` tables in the scanner's workspace; the browser never sends a query. Design: [ADR-003](../../docs/adr/ADR-003-dashboard-and-alerting.md), [design pass](../../docs/dashboard-design-pass.md).

## Security

- **Sign-in:** App Service Authentication (Easy Auth), single tenant, "assignment required". The backend reads the `X-MS-CLIENT-PRINCIPAL` header Easy Auth adds (App Service strips any copy a client sends), refuses other tenants (`SPM_TENANT_ID`), and requires the app role `SPM.Reader` or `SPM.Operator` on **every** request, the frontend included, because Global Administrators bypass "assignment required".
- **Read-only by default:** GET routes only, and the identity has no write role in SharePoint or Graph. With operator actions on (`SPM_OPERATOR_CLIENT_ID`), `POST /api/actions/recycle` and its callback let an operator move flagged files to their site's recycle bin with the operator's own delegated rights, and the identity can write the action log (`SPM_Actions_CL`) and nothing else. See `spmdash/actions.py`.
- **Request values:** a site id must match the Graph site-id pattern, a finding type and a period come from fixed lists, a page is a bounded number (`spmdash/kql.py`). Values are then written as escaped KQL string literals.
- **Data access:** the web app's managed identity, with Log Analytics Data Reader limited to the `SPM_*` tables, and, when file names stay out of Log Analytics, Storage Table Data Reader on the `spmfindings` table only.
- **Headers:** a `self`-only Content Security Policy, no framing, no referrer, `no-store` on the API. Errors show no details; they go to the app log.

## API

| Route | Returns |
|---|---|
| `GET /api/me` | the signed-in user's name and roles |
| `GET /api/tenant` | the latest tenant row and the daily history (90 days) |
| `GET /api/sites` | every site at the latest daily snapshot, with growth over 7 and 30 days where the history allows (`null` before) |
| `GET /api/sites/{siteId}` | one site: its row, libraries, recycle bin, storage history and changes per period |
| `GET /api/recycle-bins` | every site's recycle-bin row (`Status` `ok` with stages, or `quota` with one figure) |
| `GET /api/findings/summary` | flagged files and bytes by type, category and approval |
| `GET /api/findings?type=&site=&page=&approved=` | flagged files, one row per file, largest first, 50 a page |
| `GET /api/duplicates?page=` | duplicate groups, most extra space first, 50 a page |
| `GET /api/changes?window=run\|d1\|d7\|d30` | changes per site, and file events (large uploads, mass deletes) |
| `GET /api/runs` | scanner runs of the last 7 days |
| `GET /api/findings/snapshot` | every open finding at the latest snapshot, one row per file, largest first, with names; capped at 20 000 rows (`truncated` says when) |
| `GET /api/libraries` | every library at the latest snapshot |
| `GET /api/storage-history` | every site's storage, one sample a day, 90 days |

The frontend uses the snapshot routes: it loads the whole latest snapshot once (about 150 KB compressed for 3 800 flagged files) and works on it in the browser, as the views always have. File names for the snapshot are read per library (one table query per partition), not per file. Above 20 000 flagged files the views need the paged routes; that's a later change.

JSON answers over 2 KB are gzip-compressed.

**File names.** With `SPM_FILE_NAMES_IN_LOGS=false`, findings carry ids only; the backend reads names and links from `spmfindings` for the rows on the page. `StillFlagged: false` means the finding has closed since the snapshot. If the table can't be read, the page still loads with ids, `namesAvailable: false` and `StillFlagged: null`, and the app log says why.

## Settings

| Setting | Meaning |
|---|---|
| `SPM_WORKSPACE_ID` | the workspace (customer) id of the scanner's Log Analytics workspace |
| `SPM_TENANT_ID` | the organisation's tenant id; required |
| `SPM_TABLE_ENDPOINT` | `https://<account>.table.core.windows.net`; required unless names are in the logs |
| `SPM_FILE_NAMES_IN_LOGS` | `false` if the scanner keeps names out of Log Analytics (then `SPM_TABLE_ENDPOINT` is needed); default `true`, like the scanner. The deployment sets it from the scanner's setting |
| `SPM_CANONICAL_HOST` | the dashboard's own address (host name only, such as `dashboard.contoso.com`). Set: requests to any other host name, such as the `azurewebsites.net` one, get a 301 to it, path and query kept; `/.auth/` is left alone. Empty (default): every host name is served. The deployment sets it from `dashboardHost` |
| `SPM_AUTH_MODE` | `easyauth` (default). `dev` signs everyone in as a reader for a laptop run, and is refused in App Service |
| `SPM_CACHE_SECONDS` | how often the kept answers are rebuilt in the background; default `600`, `0` turns the cache off |
| `SPM_OPERATOR_CLIENT_ID`, `SPM_OPERATOR_IDENTITY_CLIENT_ID` | the operator app registration and the identity that is its credential (v0.3 actions). Empty: read-only. The deployment sets both from `operatorClientId` |
| `SPM_ACTIONS_DCR_ENDPOINT`, `SPM_ACTIONS_DCR_IMMUTABLE_ID` | the data collection rule for `SPM_Actions_CL`; required with the operator app, set by the deployment |
| `SPM_ARCHIVE_SYNC_CLIENT_ID`, `SPM_ARCHIVE_SYNC_IDENTITY_CLIENT_ID` | the archive sync app registration and its identity. Empty: no sync. Set by the deployment from `archiveSyncClientId` |
| `SPM_SHAREPOINT_TENANT` | the tenant's SharePoint name (`contoso`), for the archive sync's admin host; set by the deployment |

Startup command: `gunicorn --bind=0.0.0.0:8000 --workers=1 --threads=8 --timeout=120 wsgi:app`.

## Run and test locally

```bash
cd dashboard/backend
python3.12 -m venv .venv && .venv/bin/pip install --require-hashes -r requirements-dev.txt
.venv/bin/python -m pytest

# Against a real workspace with your own `az login` (needs Log Analytics read on the workspace):
(cd ../prototype && npm ci && npm run build) && cp -R ../prototype/dist static
SPM_AUTH_MODE=dev SPM_WORKSPACE_ID=<workspace id> SPM_FILE_NAMES_IN_LOGS=false SPM_TABLE_ENDPOINT=https://<account>.table.core.windows.net \
  .venv/bin/flask --app wsgi run --port 8000
```

Without a data role on `spmfindings`, a laptop run shows ids instead of file names; that's expected.

The built frontend in `static/` reads this API when its `config.json` has `"dataSource": "api"`:

```bash
printf '{"dataSource": "api"}\n' > static/config.json
```

Then open http://localhost:8000.
