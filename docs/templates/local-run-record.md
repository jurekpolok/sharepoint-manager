# Local test run: _(date)_

A template for recording one `python -m spm local-run` (see [scanner/README.md](../../scanner/README.md)). The record names your sites and their sizes, so keep it in your organisation's own records, not in this repository.

**Code:** product version or commit `________` · **Signed in as:** _(role, not a name)_ · **Sites:** _(count)_ sites, _(count)_ document libraries

A local run reads delegated, with your own rights, and stores nothing. Items that depend on the scanner's own permissions stay open until the app-only pilot.

| Pilot item | Result | Consequence |
|---|---|---|
| Guard | `ReadOnlyViolation`: none / _(details)_. Every real request accepted? | the deploy checklist's local-run item is done for this commit, or not |
| 2. Speed | _(items)_ in _(minutes)_ (≈ _(items/min)_), up to _(n)_ items per page, _(requests)_ requests, ≈ _(RU)_ RU, _(n)_ throttled. Libraries read again with their saved delta links: _(n of n)_ | |
| 5. Storage source | Graph `quota.used` vs REST `Usage.Storage` per site | |
| 6. Version fields | `MajorVersionLimit` and `VersionPolicies` per library; libraries off your standard | |
| 7. Recycle bins | first and second stage per site, or the size from `quota.deleted` when the bin is denied | |
| 11. Recycle bins | readable, or 403 | |
| 14. Storage by library | `TotalFileStreamSize` vs the delta scan; do the libraries add up to the site? | |
| 15. Subsites | subsite libraries found and scanned? | |
| 16. Site version limit | the `Site limit` line per site | |
| C2 version listings | files read, files flagged, old-version total | |

**Notes:** anything that surprised you, and what you changed because of it.
