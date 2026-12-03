# Scanner test plan

Run the tests from `scanner/`:

```bash
../.venv/bin/python -m pytest --cov=spm
```

Current status (2026-10-28, after checks C2, C4 and C7): **312 passed, 1 skipped** (the Azurite integration test). Line coverage is 88% overall, and 95–100% on the security guard, config, link resolver, classifier and delta engine.

## Pyramid

| Level | What | Where | How it runs |
|---|---|---|---|
| Unit (most) | classification, settings and scope, the read-only guard, retries and throttling, the delta engine, SharePoint parsing, schema validation, daily checks | `tests/test_*.py` | in-process. Graph and SharePoint are replaced by scripted fakes (`tests/fakes.py`) or `httpx.MockTransport` |
| Integration | Azure Table Storage implementation (keys, batches over 100, Int64, queries, lease) | `test_graph_state.py::test_table_store_against_azurite` | opt-in: `SPM_TEST_AZURITE=<Azurite connection string>` |
| Contract | every emitted row matches `schemas/tables.json`; the scanner's copy equals the canonical schema; only three tables may hold file names | `test_sharepoint_emit.py`, `test_runs.py` | in-process |
| End-to-end | the real tenant, 3–5 pilot sites, with probes | [pilot.md](pilot.md) | in Azure, before the full baseline |

## Areas, risks and the tests that cover them

| Area | Risk if wrong | Tests |
|---|---|---|
| **Read-only guard** (security boundary) | a write, a content download or a OneDrive read | 40 cases: every write method; `/content`, `permanentDelete`, a version's content, `restoreVersion`, versions without `$select`, `/$value`, `download.aspx`; foreign and personal hosts; plain http; batches smuggling a write or a download; batch size cap; guard runs before sending. **Never weaken these to make another test pass.** |
| Throttling and retries | throttled, blocked by SharePoint, or runs that never end | Retry-After on 429; backoff on 503; give up after 6 attempts; a Retry-After beyond the budget stops the run; inner `$batch` 429s retried; User-Agent decoration; token audiences |
| Delta engine (data integrity) | wrong storage numbers, missed deletes, stale findings | baseline counters, categories, file types and extensions (a delete takes them off; counters from before file types are never partly counted) and duplicates; checkpoint and resume; incremental create/modify/delete; a delete with no name or size; last occurrence wins; replaying a page doesn't double count; 410 → resync with mark-and-sweep; folder delete cascade; library gone; failure keeps the cursor; resume-after-expiry probe; a deleted file loses a duplicate or version-heavy finding |
| Data minimisation (GDPR) | names stored where they shouldn't be | the item index never holds names or URLs; unflagged files aren't findings; only `SPM_FileEvents_CL`, `SPM_Findings_CL` and `SPM_Actions_CL` have a FileName column; owner counts only; no recycle-bin names requested |
| Daily checks | wrong governance flags | version compliance; a denied check is recorded and the rest continue; recycle bins by stage with paging, and from the site quota when the bin is denied (unknown ≠ empty); tenant row; duplicates with names fetched on demand; stale hash entries dropped; reconciliation spreads every library exactly once per cycle |
| Runs | double runs, wrong scope | lease blocks a second run; pilot allow-list; OneDrive excluded; discovery cached for 6 h; whole sites with their subsites' libraries, subsites never stored as sites, an exclusion covers the whole site, a site with too many subsites keeps its libraries; whole hourly and daily runs produce schema-valid rows |
| Links | the wrong site, or another tenant, scanned or excluded | site, library, file, page and sharing links resolve to their site collection; OneDrive, Teams, other tenants, plain http, user info and ports refused with a reason; a setting with a bad link stops the scanner |
| Version-heavy files (C2) | wrong flags, or too many requests | the newest version is the file itself; a file is read again only after a content change, a flagged one weekly; a trim clears the flag but keeps other flags; the daily cap, never-read files first; deleted files lose their check and flag; batched calls follow paging through the guard |
| Approved exceptions (C4) | content hidden by mistake, or a typo approving too much | only the named site, library, finding type and category are approved; expired entries cover nothing; a missing change record, a name field, an unknown type, OneDrive or another tenant, or an expiry beyond two years stops the run |
| Unusual growth (C7) | noisy alerts, or a real spike missed | a media site's normal day stays quiet, a quiet site's 8 GB doesn't; below 5 GiB never alerts; no verdict without 14 days of history or yesterday's figure; one odd day in the history doesn't hide the next; the history keeps 35 days |
| Admin CLI | reset hits the wrong libraries | reset by site marks only that site's libraries; status output |
| Table Storage | crash on large files, broken keys | key encoding round trip; nested values; **sizes beyond Int32 (found and fixed while writing these tests)**; Azurite suite |

## Not covered by automated tests (checked in the pilot)

These are the undocumented Microsoft behaviours on the [pilot validation list](api-verification.md#pilot-validation-list): page size, `nextLink` resume after an hour, folder-delete semantics, quota vs. site usage, version-policy fields, site-admin filter, second-stage recycle-bin access, and the Graph activity log rows. The scanner records evidence for each in `SPM_RunLog_CL.Probes`.

## Before go-live

- Run the Azurite suite once.
- Code review (`/code-review`) of `scanner/` and `infra/`.
- Run the deploy checklist.
