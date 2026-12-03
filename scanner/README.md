# SharePoint Manager scanner

A read-only Azure Functions app (Python 3.12, Flex Consumption) with two timer triggers:

- `scan_hourly`: delta per library, storage samples, change summaries
- `scan_daily`: site checks, recycle bins, duplicates, findings snapshot, tenant row, pilot probes

The design is in [../docs/architecture.md](../docs/architecture.md); settings in [../schemas/settings.md](../schemas/settings.md). Approved exceptions (check C4) come from the file `SPM_EXCEPTIONS_FILE` names, which each organisation keeps in its own deployment repository and changes only by a reviewed pull request; the format is in the settings document. The product ships no list.

| Module | Role |
|---|---|
| `spm/http.py` | **the read-only guard**, rate limiter, retries (Retry-After, backoff), `$batch` |
| `spm/delta.py` | per-library delta engine: baseline, checkpoints, resync + mark-and-sweep, deletes, folder cascade |
| `spm/classify.py` | which files are flagged (category, large, old) |
| `spm/state.py` | state in Azure Table Storage (in-memory version for tests) |
| `spm/graph.py`, `spm/sharepoint.py` | the Graph and SharePoint REST calls (GET only) |
| `spm/checks.py` | daily site checks, duplicates, findings, tenant row, reconciliation |
| `spm/runs.py` | hourly and daily runs, lease, discovery, emission |
| `spm/emit.py` | schema-checked rows to Log Analytics (Logs Ingestion API) |
| `spm/probes.py` | pilot validation probes |
| `spm/__main__.py` | admin CLI: `status`, `reset-delta` |

## Develop

```bash
python3.13 -m venv ../.venv && ../.venv/bin/pip install --require-hashes -r requirements-dev.txt
../.venv/bin/python -m pytest --cov=spm
```

Dependencies are pinned in `requirements.in` and `requirements-dev.in`. The `.txt` files are generated from them, with every package pinned and hashed for Python 3.12 (the Function App's runtime); `requirements.in` has the two commands. Change a pin there, then regenerate both files.

`spm/tables.json` is a copy of `../schemas/tables.json`, and a test fails if they differ. After changing the schema, run:

```bash
cp ../schemas/tables.json spm/tables.json
```

## Reset delta tokens

Run from an admin workstation that is signed in with `az login` and has Storage Table Data Contributor on the state account:

```bash
SPM_STATE_TABLE_ENDPOINT=https://<account>.table.core.windows.net ../.venv/bin/python -m spm reset-delta --site https://<tenant>.sharepoint.com/sites/<site>
```

Use `--drive <id>` for one library or `--all` for everything. The next hourly runs do a full resync with mark-and-sweep.

## Local test run (real tenant, signed in as you)

```bash
../.venv/bin/python -m spm local-run --tenant-id <your-domain> --site https://<tenant>.sharepoint.com/sites/<site>
```

- **What it runs:** the real engine and read-only guard against 1–3 sites, with your own (delegated) access. `--site` takes a link to the site or to anything in it, and reads the whole site, subsites included.
- **Nothing is stored or sent:** state is in memory and the report prints to the terminal.
- **Options:**
  - `--show-files 10` lists the largest flagged files.
  - `--minutes` sets the time budget.
  - `--app-certificate <pem> --client-id <app> --tenant-id <domain>` signs in app-only as a test app instead of as you, the way the scanner's identity does. It sees only what that app was granted. For testing `Sites.Selected`: [../docs/sites-selected-test.md](../docs/sites-selected-test.md).
- **Sign-in:** the default is the Microsoft Graph Command Line Tools app, for `Sites.Read.All`. It may be refused SharePoint REST (`AllSites.Read`). If so, version limits, site admins and recycle bins show as "not checked". Use `--client-id` with your own app registration (public client, redirect `http://localhost`) for full coverage.
