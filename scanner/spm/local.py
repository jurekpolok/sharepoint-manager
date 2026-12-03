"""Local test run against real sites, signed in as you (delegated permissions).

Same read-only guard and the same engine as the scanner, but:
- nothing is stored: state lives in memory and is gone when the command ends; nothing goes to Log Analytics
- it sees only what *you* can see (the real scanner uses app-only permissions)
- getAllSites doesn't work with a delegated token, so sites are named on the command line

    python -m spm local-run --site https://<tenant>.sharepoint.com/sites/<site> [--site ...] [--tenant-id <domain>]

With --app-certificate it signs in app-only as a test app registration instead, and sees only what that app was
granted. That is how to test Sites.Selected (docs/sites-selected-test.md) before changing the scanner's permissions.
"""

from __future__ import annotations

import re
import time
from collections import Counter, defaultdict
from datetime import datetime

from . import checks
from .config import Settings, normalize_url
from .context import RunContext
from .delta import READY, DriveScanner
from .graph import MAX_SUBSITES, GraphClient, site_drives
from .http import GRAPH_SCOPE, AccessDenied, HttpError, ReadOnlyClient, ReadOnlyViolation
from .probes import run_probes
from .sharepoint import SharePointClient
from .state import InMemoryStateStore

# Microsoft Graph Command Line Tools: the public client Connect-MgGraph uses. Use --client-id for your own
# app registration (public client, redirect http://localhost) if this one is blocked or can't reach SharePoint.
GRAPH_CLI_TOOLS = "14d82eec-204b-4c2f-b7e8-296a70dab67e"
GIB = 1024**3


class DelegatedTokens:
    """Delegated tokens for the two audiences. A refused audience is remembered, so you aren't prompted again
    and the checks that need it are reported as 'denied' instead of failing the run."""

    def __init__(self, credential, tenant_host: str) -> None:
        self._credential = credential
        self._scopes = {
            GRAPH_SCOPE: ["https://graph.microsoft.com/Sites.Read.All"],
            "sharepoint": [f"https://{tenant_host}/AllSites.Read"],
        }
        self._cache: dict[str, tuple[str, float]] = {}
        self.failed: dict[str, str] = {}

    def token(self, scope: str) -> str:
        from azure.core.exceptions import ClientAuthenticationError

        audience = GRAPH_SCOPE if scope == GRAPH_SCOPE else "sharepoint"
        if audience in self.failed:
            raise AccessDenied(401, audience, self.failed[audience])
        cached = self._cache.get(audience)
        if cached and cached[1] - 300 > time.time():
            return cached[0]
        try:
            access = self._credential.get_token(*self._scopes[audience])
        except ClientAuthenticationError as error:
            self.failed[audience] = (str(error).strip().splitlines() or ["sign-in refused"])[0][:200]
            raise AccessDenied(401, audience, self.failed[audience]) from None
        self._cache[audience] = (access.token, float(access.expires_on))
        return access.token


def local_run(site_urls: list[str], settings: Settings, graph: GraphClient, sp: SharePointClient, *,
              now: datetime, clock=time.monotonic, http: ReadOnlyClient | None = None) -> dict:
    store = InMemoryStateStore()
    start = clock()
    ctx = RunContext(run_id="local", run_type="Local", now=now, deadline=start + settings.run_budget_seconds, clock=clock)
    if http is not None:
        http.deadline = ctx.deadline
    report: dict = {"sites": [], "errors": []}

    sites = []
    for url in site_urls:
        try:
            found = graph.site_by_url(url)
            site = {"siteId": found["id"], "url": normalize_url(found.get("webUrl") or url),
                    "title": found.get("displayName"), "inScope": True}
            store.put_site(site)
            drives, complete = site_drives(graph, site["siteId"])  # the whole site: subsite libraries included
            for drive in drives:
                store.put_drive({"driveId": drive["id"], "siteId": site["siteId"], "name": drive.get("name"), "status": "new",
                                 **({"web": normalize_url(drive["web"])} if drive.get("web") else {})})
            if not complete:
                report["errors"].append(f"{url}: more than {MAX_SUBSITES} subsites; the libraries of the rest weren't read")
            sites.append(site)
        except AccessDenied as error:
            report["errors"].append(f"{url}: no access ({error.status}). Are you a member of this site?")
        except HttpError as error:
            report["errors"].append(f"{url}: could not open the site (HTTP {error.status})")

    outcomes: Counter = Counter()
    scan_start = clock()
    for drive in store.list_drives():
        try:
            outcomes[DriveScanner(drive, graph, store, settings, ctx).run()] += 1
        except ReadOnlyViolation:
            raise
        except Exception as error:  # report it and carry on with the next library
            outcomes["failed"] += 1
            report["errors"].append(f"Library {drive.get('name')}: {type(error).__name__}: {str(error)[:150]}")
    scan_seconds = max(clock() - scan_start, 1e-6)
    items_read = ctx.stats["itemsProcessed"]

    # One incremental pass per finished library: it follows the saved delta link through the guard, as every
    # hourly run will. A link shape the guard doesn't expect stops the run here, not in production.
    incremental: Counter = Counter()
    for drive in store.list_drives():
        if drive.get("status") != READY or ctx.out_of_time():
            continue
        try:
            incremental[DriveScanner(drive, graph, store, settings, ctx).run()] += 1
        except ReadOnlyViolation:
            raise
        except Exception as error:
            incremental["failed"] += 1
            report["errors"].append(f"Library {drive.get('name')} (incremental): {type(error).__name__}: {str(error)[:150]}")
    if http is not None:
        http.deadline = clock() + settings.run_budget_seconds  # the site checks get their own budget after the scan

    quotas = graph.site_quotas([s["siteId"] for s in sites]) if sites else {}
    duplicate_groups = checks.refresh_duplicates(store, graph, now)
    version_files = checks.refresh_version_heavy(store, graph, settings, now)  # at most SPM_VERSION_FILE_CHECKS files
    drives_by_site = defaultdict(list)
    for drive in store.list_drives():
        drives_by_site[drive["siteId"]].append(drive)
    for site in sites:
        result = checks.site_checks(site, drives_by_site[site["siteId"]], sp, graph, settings, now, quotas.get(site["siteId"]))
        findings = [f for _, _, f in store.iter_findings() if f.get("siteId") == site["siteId"]]
        report["sites"].append({
            "site": site, "row": result["site"], "libraries": result["libraries"], "recycle": result["recycle"],
            "scan": Counter(d.get("status") for d in drives_by_site[site["siteId"]]),
            "findings": findings,
        })
    report["duplicateGroups"] = duplicate_groups
    report["versionFiles"] = version_files
    report["probes"] = run_probes(sites, sp, graph, store, now) if sites else {}
    report["run"] = {
        "outcomes": dict(outcomes), "incremental": dict(incremental), "items": items_read, "scanSeconds": scan_seconds,
        "seconds": clock() - start, "maxPageSize": ctx.max_page_size, "notes": ctx.notes,
        "requests": http.stats.requests if http else None, "ru": http.stats.estimated_ru if http else None,
        "throttled": http.stats.throttled if http else None, "workers": 1,
    }
    return report


def _gb(value) -> str:
    return "–" if value is None else f"{int(value) / GIB:,.1f} GB".replace(",", " ")


def _recycle(row: dict, recycle: dict) -> str:
    """Both stages from the recycle bin itself when it can be read, else the whole figure from SharePoint's quota."""
    status = recycle.get("Status")
    if status == "ok":
        return (f"first stage {_gb(recycle.get('FirstStageBytes'))} "
                f"({recycle.get('FirstStageItems')} items), second stage {_gb(recycle.get('SecondStageBytes'))} "
                f"({recycle.get('SecondStageItems')} items)")
    if status == "quota":
        return f"{_gb(row.get('RecycleBinBytes'))} (SharePoint's quota.deleted; the bin itself can't be read)"
    return f"not readable [{status}]"


def _site_limit(row: dict) -> str:
    mode = row.get("SiteVersionPolicyMode")
    if mode is None:
        return "not readable"
    if mode == "tenant":
        return "the organisation's limit (only a SharePoint admin can read it)"
    limit = f" {row['SiteMajorVersionLimit']}" if row.get("SiteMajorVersionLimit") else ""
    return f"{mode}{limit} ({'ok' if row.get('IsSiteVersionCompliant') else 'off standard'})"


def _old_versions_note(lib: dict) -> str:
    """Old-version storage for a library row; left out below 0.1 GB, where a few bytes read as '100%'."""
    if (lib.get("StorageBytes") or 0) < GIB / 10:
        return ""
    share = round(lib["VersionBytes"] * 100 / lib["StorageBytes"])
    return (f"   old versions {_gb(lib['VersionBytes'])} of {_gb(lib['StorageBytes'])} ({share}%)"
            + ("  ⚠ most of the space" if lib.get("IsVersionHeavy") else ""))


def _type_lines(row: dict) -> list[str]:
    """The site's files by type, largest first, and its five largest extensions."""
    types, top = row.get("FilesByType"), row.get("TopExtensions")
    if types is None:
        return ["  File types     not counted yet (the next full rebuild of every library adds them)"]
    if not types:
        return []
    lines = [f"  File types     {len(types)} type(s); largest first"]
    for kind, t in list(types.items())[:8]:
        lines.append(f"    {kind:<14} {t['files']:>9,} files {_gb(t['bytes']):>11}".replace(",", " "))
    if len(types) > 8:
        lines.append(f"    … and {len(types) - 8} more")
    lines.append("  Extensions     " + ", ".join(f"{e['ext']} {_gb(e['bytes'])}" for e in (top or [])[:5]))
    return lines


def _storage_lines(probe: dict | None, site_storage) -> list[str]:
    if probe is None:
        return []
    if not probe["ok"]:
        return [f"  By library     not readable ({probe['error']})"]
    lines = ["  By library     SharePoint storage metrics (⚠ pilot 14: what each figure includes is unverified)"]
    for lib in probe["value"]:
        name = (lib["title"] or "?")[:28]
        if lib["error"]:
            lines.append(f"    {name:<28} not readable ({lib['error']})")
            continue
        total, streams = lib["totalBytes"], lib["fileStreamBytes"]
        rest = total - streams if isinstance(total, int) and isinstance(streams, int) else None
        tags = [t for t, on in (("hidden", lib["hidden"]), ("Preservation Hold Library", lib["preservationHold"])) if on]
        extra = f"   other streams {_gb(lib['additionalStreamBytes'])}" if lib["additionalStreamBytes"] else ""
        files = f"{lib['files']:,}".replace(",", " ") if isinstance(lib["files"], int) else "–"
        lines.append(f"    {name:<28} total {_gb(total):>9}   file streams {_gb(streams):>9}   rest {_gb(rest):>9}"
                     f"   {files} files{extra}{'   [' + ', '.join(tags) + ']' if tags else ''}")
    total = sum(lib["totalBytes"] for lib in probe["value"] if isinstance(lib["totalBytes"], int))
    lines.append(f"    {'All libraries':<28} total {_gb(total):>9}   of {_gb(site_storage)} site storage")
    return lines


# Site, library and file names come from SharePoint, where any member chooses them. Control characters (escape
# sequences that move the cursor, recolour or retitle the terminal) and the bidi overrides that reorder text are shown
# as "?", so a name can't change what the admin sees around it.
_UNSAFE = re.compile("[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")


def _printable(line: str) -> str:
    return _UNSAFE.sub("?", line)


def format_report(report: dict, *, show_files: int = 0, app_only: bool = False) -> str:
    lines = ["", "SharePoint Manager: local test run (read-only, nothing stored)", "=" * 64]
    probes = report.get("probes") or {}
    storage = {p["siteId"]: p.get("p14_storageByLibrary") for p in probes.get("sites", [])}
    for error in report["errors"]:
        lines.append(f"! {error}")
    for entry in report["sites"]:
        row, recycle, findings = entry["row"], entry["recycle"], entry["findings"]
        lines += ["", f"{row.get('SiteTitle') or entry['site'].get('title')} ({entry['site']['url']})"]
        scan = ", ".join(f"{n} {s}" for s, n in sorted(entry["scan"].items()))
        lines.append(f"  Libraries      {len(entry['libraries']) or sum(entry['scan'].values())} ({scan})")
        lines.append(f"  Storage used   {_gb(row.get('StorageUsedBytes'))}   current files {_gb(row.get('FileBytes'))} "
                     f"({row.get('FileCount', 0):,} files)".replace(",", " "))
        lines += _type_lines(row)
        if row.get("VersionOverheadSource") == "storage-metrics":
            lines.append(f"  Old versions   {_gb(row.get('VersionOverheadBytes'))} (SharePoint's storage figures per library)   "
                         f"{row.get('VersionHeavyLibraries', 0)} librar{'y' if row.get('VersionHeavyLibraries') == 1 else 'ies'} flagged")
        else:
            lines.append(f"  Not in files   {_gb(row.get('VersionOverheadBytes'))} (storage − current files − recycle bin: "
                         "version history, Preservation Hold Library, hidden libraries)")
        lines += _storage_lines(storage.get(entry["site"]["siteId"]), row.get("StorageUsedBytes"))
        lines.append(f"  Recycle bins   {_recycle(row, recycle)}")
        stale = "yes" if row.get("IsStale") else "no"
        last = row.get("LastContentActivity")
        lines.append(f"  Last change    {last.date() if last else '–'}   stale: {stale}")
        lines.append(f"  Site limit     new libraries: {_site_limit(row)}")
        for lib in entry["libraries"]:
            limit = lib.get("MajorVersionLimit")
            if lib.get("VersionPolicyMode") == "system":
                mark = "SharePoint system library, not checked"
            elif lib.get("VersionPolicyMode") == "subsite":
                lines.append(f"  Versions       {lib.get('LibraryName')} in subsite {lib.get('SubsiteUrl')}: "
                             "files scanned, version settings not checked yet")
                continue
            elif lib.get("VersionPolicyMode") in ("automatic", "time"):
                mark = f"off standard: {lib['VersionPolicyMode']} limits"
            else:
                mark = "ok" if lib.get("IsVersionCompliant") else "off standard"
            lines.append(f"  Versions       {lib.get('LibraryName')}: {lib.get('VersionPolicyMode')} {limit if limit else ''} ({mark})"
                         f"{_old_versions_note(lib)}")
        by_type: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        for f in findings:
            for t in f.get("types") or []:
                key = f"{t}:{f.get('category')}" if t == "Category" else t
                by_type[key][0] += 1
                by_type[key][1] += int(f.get("versionBytes" if t == "VersionHeavy" else "size") or 0)
        if by_type:
            for key, (count, size) in sorted(by_type.items(), key=lambda kv: -kv[1][1]):
                label = key.replace("Category:", "type ").replace("LargeFile", "very large (≥ 2 GiB)").replace("ColdLarge", "old large (2 years)").replace(
                    "VersionHeavy", "many old versions (old-version bytes)")
                lines.append(f"  Flagged        {label}: {count} file{'' if count == 1 else 's'}, {_gb(size)}")
        else:
            lines.append("  Flagged        nothing")
        if row.get("ChecksFailed"):
            lines.append(f"  Not checked    {', '.join(row['ChecksFailed'])}")
        if show_files:
            lines.append(f"  Largest flagged files (top {show_files}):")
            for f in sorted(findings, key=lambda x: -int(x.get("size") or 0))[:show_files]:
                lines.append(f"    {_gb(f.get('size')):>10}  {f.get('name')}  [{', '.join(f.get('types') or [])}]")

    run = report["run"]
    lines += ["", "Run"]
    lines.append(f"  Libraries      {', '.join(f'{n} {k}' for k, n in sorted(run['outcomes'].items())) or 'none'}")
    if run.get("incremental"):
        lines.append(f"  Incremental    {', '.join(f'{n} {k}' for k, n in sorted(run['incremental'].items()))} "
                     "(each finished library re-read once with its saved delta link)")
    rate = run["items"] / (run["scanSeconds"] / 60)
    lines.append(f"  Items read     {run['items']:,} in {run['scanSeconds'] / 60:.1f} min  ≈ {rate:,.0f} items/min (1 library at a time)".replace(",", " "))
    if run["items"] >= 1000 and run["scanSeconds"] >= 30:
        lines.append(f"  Estimate       5 M items ≈ {5_000_000 / rate / 60 / 4:.1f} h of scanning with 4 libraries in parallel (rough)")
    else:
        lines.append("  Estimate       too few items read to estimate the full baseline")
    if run["requests"] is not None:
        lines.append(f"  Requests       {run['requests']}   est. SharePoint RU {run['ru']}   throttled {run['throttled']}")
    lines.append(f"  Delta page     up to {run['maxPageSize']} items per page")
    duplicates = report.get("duplicateGroups")
    lines.append(f"  Duplicates     {duplicates} group(s) across the sites in this run")
    lines.append(f"  Versions read  {report.get('versionFiles', 0)} large file(s) (check C2, at most SPM_VERSION_FILE_CHECKS)")

    if probes.get("sites"):
        lines += ["", "Pilot questions (see docs/api-verification.md)"]
        for p in probes["sites"]:
            rest = p["p5_restUsageStorage"]
            lines.append(f"  p1 SharePoint REST reachable          {p['p1_spRestAccess']}")
            lines.append(f"  p5 Graph quota.used vs REST usage     {_gb(p['p5_graphQuotaUsed'])} vs "
                         f"{_gb(rest) if isinstance(rest, int) else rest}")
            lines.append(f"  p6 version limit fields returned      {p['p6_versionFieldsReturned']}   policies readable: {p['p6_versionPoliciesReadable']}")
            if p.get("p6_versionPoliciesSample"):
                lines.append(f"  p6 VersionPolicies (first library)    {p['p6_versionPoliciesSample']}")
            bins = p["p11_recycleBin"]
            if isinstance(bins, dict):
                bins = "   ".join(f"{stage} {b['items']} items / {_gb(b['bytes'])}" for stage, b in bins.items())
            lines.append(f"  p11 recycle bin stages readable       {bins}")
            lines.append(f"  p11 recycle bin by quota.deleted      {_gb(p.get('p11_quotaDeleted'))}")
    for note in run["notes"]:
        lines.append(f"  note: {note}")
    access = ("This run used app-only access as the test app: it sees only what that app was granted." if app_only else
              "This run used your own access. The real scanner uses app-only permissions and may see more.")
    lines += ["", access, "Nothing was written to disk or sent anywhere.", ""]
    return "\n".join(_printable(line) for line in lines)
