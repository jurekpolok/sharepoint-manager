"""The hourly and daily runs (architecture §4.1). One run at a time (lease); each run is bounded by
SPM_RUN_BUDGET_SECONDS and leaves cursors saved so the next run continues where this one stopped."""

from __future__ import annotations

import logging
import time
import uuid
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Lock
from urllib.parse import urlsplit

from . import checks, exceptions
from .config import Settings, normalize_url
from .context import CHANGE_FIELDS, RunContext
from .delta import BASELINE, GONE, NEW, READY, RESYNC, DriveScanner
from .emit import Emitter
from .graph import ARCHIVE_STATES, MAX_SUBSITES, GraphClient, site_archive_status, site_drives
from .http import BudgetExceeded, HttpError, ReadOnlyClient, ReadOnlyViolation, sharepoint_path_allowed
from .links import site_collection_url, site_from_link
from .probes import run_probes
from .sharepoint import SharePointClient
from .state import StateStore

log = logging.getLogger("spm.runs")
DISCOVERY_INTERVAL = timedelta(hours=6)


def check_order(sites: list[dict], usage: dict[str, dict]) -> list[dict]:
    """The order of the daily site checks: checked longest ago first (never checked before all others), and the
    biggest first among sites that waited as long. A daily run that stops at the time budget then leaves different
    sites for the next day, so with many sites each one still gets its turn, and the biggest ones go first."""
    return sorted(sites, key=lambda s: (s.get("lastChecked") or "",
                                        -(checks.storage_bytes(usage.get(s["siteId"])) or 0)))


def _guard_allows(site_url: str) -> bool:
    """Whether the read-only guard lets the scanner read a site's usage. It refuses a site collection under a managed
    path other than /sites/ and /teams/ (the search center at /search) and the content type hub
    (/sites/contenttypehub). A name that merely holds a blocked word (/sites/content-hub) is read like any other."""
    return sharepoint_path_allowed(urlsplit(site_url).path.rstrip("/") + "/_api/site/usage")


class Scanner:
    def __init__(self, settings: Settings, store: StateStore, graph: GraphClient, sp: SharePointClient,
                 emitter: Emitter, *, http: ReadOnlyClient | None = None, clock: Callable[[], float] = time.monotonic,
                 now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self.settings = settings
        self.store = store
        self.graph = graph
        self.sp = sp
        self.emitter = emitter
        self.http = http
        self.clock = clock
        self.now = now

    # ------------------------------------------------------------------ entry points

    def hourly(self) -> dict:
        return self._run("Hourly", self._hourly)

    def daily(self) -> dict:
        return self._run("Daily", self._daily)

    def _run(self, run_type: str, body: Callable[[RunContext], dict | None]) -> dict:
        start = self.clock()
        ctx = RunContext(run_id=uuid.uuid4().hex, run_type=run_type, now=self.now(),
                         deadline=start + self.settings.run_budget_seconds, clock=self.clock)
        ctx.event_sink = lambda rows: self.emitter.emit("SPM_FileEvents_CL", rows, ctx.now)
        if self.http is not None:
            self.http.deadline = ctx.deadline
            before = (self.http.stats.requests, self.http.stats.estimated_ru, self.http.stats.throttled)
        else:
            before = (0, 0, 0)
        if not self.store.try_acquire_lease(ctx.run_id, self.settings.run_budget_seconds + 300):
            row = self._run_row(ctx, "Skipped", start, before, note="Another run holds the lease")
            self.emitter.emit("SPM_RunLog_CL", [row], ctx.now)
            return row
        status, probes = "Succeeded", None
        try:
            self._load_archive_inventory(ctx)
            probes = body(ctx)
            if ctx.stats["failed"]:
                status = "Partial"
        except Exception as error:  # the run log must record every failure, then the host sees it too
            status = "Failed"
            ctx.note(f"{type(error).__name__}: {str(error)[:200]}")
            log.exception("Run %s failed", ctx.run_id)
            raise
        finally:
            self.store.release_lease(ctx.run_id)
            row = self._run_row(ctx, status, start, before, probes=probes)
            self.emitter.emit("SPM_RunLog_CL", [row], ctx.now)
            log.info("Run %s %s: %s", ctx.run_type, ctx.run_id, status)
        return row

    def _load_archive_inventory(self, ctx: RunContext) -> None:
        if not self.settings.archive_inventory:
            return
        from azure.core.exceptions import AzureError

        try:
            inventory = self.store.archive_inventory()
            if inventory is None:
                raise ValueError("no verified snapshot")
            captured = datetime.fromisoformat(inventory["capturedAt"])
            if not isinstance(inventory.get("sites"), dict):
                raise ValueError("missing site map")
            states = {}
            for url, status in inventory["sites"].items():
                if status not in ("inventoryArchived", "inventoryReactivating"):
                    raise ValueError("invalid archive status")
                states[site_from_link(url, self.settings.tenant_host)] = status
            age = ctx.now - captured
            if age < -timedelta(minutes=5):
                raise ValueError("snapshot is in the future")
            ctx.archive_inventory = states
            ctx.archive_inventory_captured_at = captured
            # A scheduled sync should be at most two hours old. A manual one has the age the deployment chooses
            # (SPM_ARCHIVE_INVENTORY_MAX_AGE_DAYS), so a site reactivated without a sync isn't skipped unnoticed.
            if self.settings.archive_inventory_scheduled:
                limit, label = timedelta(hours=2), "two hours"
            elif self.settings.archive_inventory_max_age_days:
                days = self.settings.archive_inventory_max_age_days
                limit, label = timedelta(days=days), f"{days} day{'' if days == 1 else 's'}"
            else:
                return
            if age <= limit:
                return
            ctx.note(f"Archive inventory sync: last verified snapshot is over {label} old")
        except (AzureError, KeyError, ValueError, TypeError):
            ctx.note("Archive inventory sync: no readable verified snapshot")
        ctx.bump("archiveInventoryUnhealthy")

    def _apply_archive_inventory(self, ctx: RunContext, site: dict) -> bool:
        url = site.get("url")
        status = "configuredArchived" if url in self.settings.site_archived else (ctx.archive_inventory or {}).get(url)
        if status and site.get("archiveStatus") != status:
            site["archiveStatus"] = status
            self.store.put_site(site)
        return status is not None

    # ------------------------------------------------------------------ hourly

    def _hourly(self, ctx: RunContext) -> None:
        self.discover(ctx, full=False)
        self.scan_drives(ctx)
        self.sample_storage(ctx)
        self._emit_archive_status(ctx)
        self._emit_changes(ctx)

    def discover(self, ctx: RunContext, *, full: bool, all_sites: list[dict] | None = None) -> list[dict]:
        """Returns the in-scope sites. `all_sites` collects every SharePoint site, in scope or not, for the tenant
        total: in memory only, the URLs of out-of-scope sites are never stored."""
        known = {s["siteId"]: s for s in self.store.list_sites()}
        for record in known.values():  # stored as in scope before this rule existed: correct it now
            if record.get("inScope") and not _guard_allows(record.get("url") or ""):
                self._leave_scope(ctx, record)
            elif record.get("inScope"):
                self._apply_archive_inventory(ctx, record)
        recent = [s.get("lastDiscovered") for s in known.values() if s.get("lastDiscovered")]
        if not full and recent and ctx.now - datetime.fromisoformat(max(recent)) < DISCOVERY_INTERVAL:
            cached = [s for s in known.values() if s.get("inScope")]
            for record in cached:  # in scope but its libraries never listed: e.g. a site that just entered the scope
                if ctx.out_of_time():
                    break
                if record.get("archiveStatus") in ARCHIVE_STATES:
                    self._refresh_archived_site(ctx, record)
                elif not record.get("drivesListed"):
                    self._sync_drives(ctx, record)
            return cached
        in_scope, seen = [], set()
        for site in self.graph.iter_sites():
            url = normalize_url(site.get("webUrl") or "")
            if site.get("isPersonalSite") or "-my.sharepoint.com" in url or "/personal/" in url:
                ctx.bump("personalSitesSkipped")  # OneDrive: never stored, not even its URL or owner's name (D1, GDPR)
                continue
            if not url:
                ctx.bump("sitesWithoutUrl")  # can't be scoped, so not scanned
                continue
            if all_sites is not None:  # subsites too: the tenant total counts each site collection once, by its id
                all_sites.append({"siteId": site["id"], "url": url})
            if site_collection_url(url, self.settings.tenant_host) != url:
                ctx.bump("subsitesInSites")  # a subsite: its libraries are read with its site collection
                continue
            seen.add(site["id"])
            scoped = self.settings.site_in_scope(url)
            if scoped and not _guard_allows(url):
                # A system site the guard never reads (the content type hub, the search center): asking would stop
                # the whole run, so it is out of scope, like an excluded site, and named in the run log.
                ctx.bump("sitesGuardSkipped")
                ctx.note(f"Not scanned, the read-only guard never reads it: {url}")
                scoped = False
            record = {**known.get(site["id"], {}), "siteId": site["id"], "inScope": scoped, "lastDiscovered": ctx.now.isoformat()}
            if scoped:
                record.update(url=url, title=site.get("displayName"))
                status = site_archive_status(site)
                if status in ARCHIVE_STATES:
                    record["archiveStatus"] = status
                self._apply_archive_inventory(ctx, record)
            else:  # out of scope: keep no URL or title (pre-pilot review M2); discovery reads them again if that changes
                record.pop("url", None)
                record.pop("title", None)
            record.setdefault("firstSeen", ctx.now.isoformat())
            is_new = site["id"] not in known
            self.store.put_site(record)
            if record["inScope"]:
                in_scope.append(record)
                if ctx.out_of_time():
                    continue
                if record.get("archiveStatus") in ARCHIVE_STATES:
                    if status not in ARCHIVE_STATES:
                        self._refresh_archived_site(ctx, record)
                elif is_new or full or not record.get("drivesListed"):
                    self._sync_drives(ctx, record)
        for site_id, record in known.items():
            if (site_id in seen or not record.get("inScope")
                    or not self.settings.site_in_scope(record.get("url") or "")):
                continue
            if record.get("archiveStatus") in ARCHIVE_STATES:
                if not ctx.out_of_time():
                    self._refresh_archived_site(ctx, record)
            elif not ctx.out_of_time():
                status = self._read_archive_status(site_id)
                if status in ARCHIVE_STATES:
                    record["archiveStatus"] = status
                    self.store.put_site(record)
                else:
                    continue
            else:
                continue
            in_scope.append(record)
            if all_sites is not None:
                all_sites.append({"siteId": site_id, "url": record["url"]})
        ctx.bump("sitesInScope", len(in_scope))
        return in_scope

    def _leave_scope(self, ctx: RunContext, record: dict) -> None:
        ctx.note(f"Not scanned, the read-only guard never reads it: {record.get('url')}")
        record["inScope"] = False
        record.pop("url", None)  # out of scope: no URL or title kept (pre-pilot review M2)
        record.pop("title", None)
        self.store.put_site(record)

    def _read_archive_status(self, site_id: str) -> str | None:
        try:
            return self.graph.archive_status(site_id)
        except (HttpError, BudgetExceeded):
            return None

    def _refresh_archived_site(self, ctx: RunContext, site: dict) -> None:
        if self._apply_archive_inventory(ctx, site):
            return
        previous = site.get("archiveStatus")
        inventory_archive = previous in {"inventoryArchived", "inventoryReactivating"}
        if inventory_archive and ctx.archive_inventory is None and self.settings.archive_inventory:
            return  # missing inventory: keep the previously confirmed exclusion
        status = self._read_archive_status(site["siteId"])
        if status in ARCHIVE_STATES:
            site["archiveStatus"] = status
            self.store.put_site(site)
        elif (status == "active" or inventory_archive or previous == "configuredArchived") and self._sync_drives(ctx, site):
            site["archiveStatus"] = "active"
            self.store.put_site(site)

    def _emit_archive_status(self, ctx: RunContext) -> None:
        sites = [s for s in self.store.list_sites() if s.get("inScope") and s.get("archiveStatus") and self.settings.site_in_scope(s.get("url") or "")]
        archived = sum(s["archiveStatus"] in ARCHIVE_STATES for s in sites)
        if archived:
            ctx.bump("archivedSitesSkipped", archived)
        self.emitter.emit("SPM_Sites_CL", [
            {"SiteId": s["siteId"], "SiteUrl": s["url"], "SiteTitle": s.get("title"),
             "ArchiveStatus": s["archiveStatus"], "LastScannedAt": s.get("lastChecked")}
            for s in sites
        ], ctx.now)

    def _sync_drives(self, ctx: RunContext, site: dict) -> bool:
        """The whole site collection: its own libraries and those of every subsite."""
        try:
            listed, complete = site_drives(self.graph, site["siteId"])
        except HttpError as error:
            status = self._read_archive_status(site["siteId"]) if error.status == 423 else None
            if status in ARCHIVE_STATES:
                site["archiveStatus"] = status
                self.store.put_site(site)
            else:
                ctx.note(f"Site {site['siteId']}: listing libraries failed ({error.status})")
            return False
        except BudgetExceeded:
            ctx.bump("librarySyncDeferred")  # throttled near the end of the run: the next full discovery retries
            return False
        listed_ids = {d["id"] for d in listed}
        site["drivesListed"] = ctx.now.isoformat()  # a site that enters the scope later is listed at once
        self.store.put_site(site)
        for drive in listed:
            if self.store.get_drive(drive["id"]) is None:
                record = {"driveId": drive["id"], "siteId": site["siteId"], "name": drive.get("name"), "status": NEW}
                if drive.get("web"):
                    record["web"] = normalize_url(drive["web"])
                self.store.put_drive(record)
                ctx.bump("librariesDiscovered")
        if not complete:  # libraries that weren't listed may still exist: don't mark them gone
            ctx.note(f"Site {site['siteId']}: more than {MAX_SUBSITES} subsites, the libraries of the rest aren't scanned")
            return True
        for existing in self.store.list_drives():
            if existing["siteId"] == site["siteId"] and existing["driveId"] not in listed_ids and existing["status"] != GONE:
                existing["status"] = GONE
                self.store.put_drive(existing)
        return True

    def _usage(self, ctx: RunContext, site: dict) -> dict | None:
        """SharePoint's usage for one site, or None when it can't be read (denied, gone, out of time)."""
        if ctx.out_of_time():
            return None
        try:
            usage = self.sp.usage(site["url"])
        except (HttpError, ValueError, BudgetExceeded):
            return None
        return usage if checks.storage_bytes(usage) is not None else None

    def read_usage(self, ctx: RunContext, sites: list[dict]) -> tuple[dict[str, dict], checks.TenantUsage]:
        """SharePoint's storage figure for every site collection, in scope or not, so the tenant total matches the
        admin center during the pilot too. Excluded sites aren't contacted. Returns the usage per site id (the
        site checks reuse it) and the tenant total."""
        collections: dict[str, dict] = {}
        for site in sorted(sites, key=lambda s: len(s["url"])):  # a collection's root before its subsites
            collections.setdefault(checks.site_collection(site["siteId"]), site)
        total = checks.TenantUsage()
        readable, off_paths = [], 0
        archived = {s["siteId"] for s in self.store.list_sites() if s.get("archiveStatus") in ARCHIVE_STATES}
        for site in collections.values():
            if site_collection_url(site["url"], self.settings.tenant_host) in self.settings.site_exclude:
                total.excluded += 1  # an exclusion covers the whole site collection
            elif site["siteId"] in archived:
                total.not_read += 1
            elif not _guard_allows(site["url"]):
                off_paths += 1  # asking would stop the whole run (ReadOnlyViolation), so the site stays unread
            else:
                readable.append(site)
        total.not_read += off_paths
        if off_paths:
            ctx.note(f"Tenant storage: {off_paths} sites are at a path the scanner doesn't read (for example /search)")
        found: dict[str, dict] = {}
        with ThreadPoolExecutor(max_workers=self.settings.workers) as pool:
            for site, usage in zip(readable, pool.map(lambda s: self._usage(ctx, s), readable)):
                if usage is None:
                    total.not_read += 1
                    continue
                found[site["siteId"]] = usage
                total.read += 1
                total.used_bytes += checks.storage_bytes(usage)
        if total.not_read:
            ctx.note(f"Tenant storage: {total.not_read} of {len(readable) + off_paths} sites could not be read, so the total is too low")
        return found, total

    def sample_storage(self, ctx: RunContext) -> None:
        """SharePoint's own storage figure per in-scope site, the same one the daily run and the admin center use.
        Graph's library quota is the fallback: it leaves out lists and pages, and a site without a default library
        has none."""
        sites = [s for s in self.store.list_sites() if s.get("inScope") and s.get("url") and s.get("archiveStatus") not in ARCHIVE_STATES]
        with ThreadPoolExecutor(max_workers=self.settings.workers) as pool:
            used = list(pool.map(lambda s: checks.storage_bytes(self._usage(ctx, s)), sites))
        rows = [{"RunId": ctx.run_id, "SiteId": site["siteId"], "StorageUsedBytes": value, "Source": "sharepoint-site-usage"}
                for site, value in zip(sites, used) if value is not None]
        missing = [site["siteId"] for site, value in zip(sites, used) if value is None]
        try:
            quotas = self.graph.site_quotas(missing) if missing else {}
        except (HttpError, BudgetExceeded):
            quotas = {}
        for site_id in missing:
            quota = quotas.get(site_id) or {}
            if quota.get("used") is None:
                ctx.bump("storageSampleMissing")
                continue
            rows.append({"RunId": ctx.run_id, "SiteId": site_id, "StorageUsedBytes": quota["used"],
                         "StorageQuotaBytes": quota.get("total"), "RecycleBinBytes": quota.get("deleted"),
                         "Source": "graph-drive-quota"})
        self.emitter.emit("SPM_SiteStorage_CL", rows, ctx.now)

    def scan_drives(self, ctx: RunContext) -> Counter:
        in_scope = {s["siteId"]: s for s in self.store.list_sites()
                    if s.get("inScope") and s.get("archiveStatus") not in ARCHIVE_STATES}
        drives = [d for d in self.store.list_drives() if d.get("status") != GONE and d["siteId"] in in_scope]
        # Cheap incremental runs first; full enumerations use whatever budget is left.
        order = {READY: 0, RESYNC: 1, BASELINE: 2, NEW: 3}
        drives.sort(key=lambda d: (order.get(d.get("status"), 4) + (2 if d.get("pendingReset") else 0), int(d.get("failures") or 0)))
        archive_checks = {}
        archive_lock = Lock()

        def confirm_archive(site_id: str) -> bool:
            with archive_lock:
                if site_id not in archive_checks:
                    status = self._read_archive_status(site_id)
                    archive_checks[site_id] = status in ARCHIVE_STATES
                    if archive_checks[site_id]:
                        self.store.put_site({**in_scope[site_id], "archiveStatus": status})
                return archive_checks[site_id]

        def scan_one(drive: dict) -> str:
            if archive_checks.get(drive["siteId"]):
                return "archived"
            try:
                return DriveScanner(drive, self.graph, self.store, self.settings, ctx, archived=confirm_archive).run()
            except ReadOnlyViolation:
                raise  # a guard violation is a bug in the scanner: stop the whole run, loudly
            except Exception as error:  # one broken library must not stop the others, every hour
                log.exception("Library %s failed unexpectedly", drive["driveId"])
                saved = self.store.get_drive(drive["driveId"]) or drive  # never persist a half-processed page
                saved["failures"] = int(saved.get("failures") or 0) + 1
                saved["lastError"] = f"{type(error).__name__}: {str(error)[:200]}"
                self.store.put_drive(saved)
                ctx.note(f"Library {drive['driveId']} failed: {type(error).__name__}")
                return "failed"

        results: Counter = Counter()
        with ThreadPoolExecutor(max_workers=self.settings.workers) as pool:
            for outcome in pool.map(scan_one, drives):
                results[outcome] += 1
        for outcome, count in results.items():
            ctx.bump(outcome, count)
        return results

    def _emit_changes(self, ctx: RunContext) -> None:
        rows = [{"RunId": ctx.run_id, "SiteId": site, "DriveId": drive, "Category": category, **dict(zip(CHANGE_FIELDS, values))}
                for (site, drive, category), values in ctx.changes.items()]
        self.emitter.emit("SPM_Changes_CL", rows, ctx.now)
        self.emitter.emit("SPM_FileEvents_CL", ctx.file_events, ctx.now)

    # ------------------------------------------------------------------ daily

    def _daily(self, ctx: RunContext) -> dict | None:
        all_sites: list[dict] = []
        sites = [s for s in self.discover(ctx, full=True, all_sites=all_sites)
                 if s.get("archiveStatus") not in ARCHIVE_STATES]
        usage, tenant_usage = self.read_usage(ctx, all_sites)
        sites = check_order(sites, usage)
        # Every site's quota: the storage figure where usage couldn't be read, and the recycle bin's size, which a
        # reader can't list (pilot 11). One $batch per 20 sites.
        try:
            quotas = self.graph.site_quotas([s["siteId"] for s in sites]) if sites else {}
        except (HttpError, BudgetExceeded):
            quotas = {}  # the checks still run: recycle-bin sizes stay unknown
        drives_by_site: dict[str, list[dict]] = {}
        for drive in self.store.list_drives():
            drives_by_site.setdefault(drive["siteId"], []).append(drive)

        def check(site: dict) -> dict | None:
            if ctx.out_of_time():
                return None
            try:
                return checks.site_checks(site, drives_by_site.get(site["siteId"], []), self.sp, self.graph,
                                          self.settings, ctx.now, quotas.get(site["siteId"]), usage.get(site["siteId"]))
            except BudgetExceeded:
                return None  # counted below with the sites the budget stopped; the rows already done are kept

        with ThreadPoolExecutor(max_workers=self.settings.workers) as pool:
            results = [r for r in pool.map(check, sites) if r]
        if len(results) < len(sites):
            ctx.note(f"Site checks stopped at the time budget: {len(results)} of {len(sites)} sites; the rest go first tomorrow")
        for r in results:  # check C7: today's growth against the site's own history, kept on its state record
            record = self.store.get_site(r["site"]["SiteId"]) or {}
            history, used = record.get("storageHistory") or [], r["site"].get("StorageUsedBytes")
            r["site"].update(checks.growth_anomaly(history, ctx.now.date(), used, self.settings))
            self.store.put_site({**record, "storageHistory": checks.with_today(history, ctx.now.date(), used),
                                 "lastChecked": ctx.now.isoformat()})
        site_rows = [r["site"] for r in results]
        recycle_rows = [r["recycle"] for r in results]
        self.emitter.emit("SPM_Sites_CL", site_rows, ctx.now)
        self._emit_archive_status(ctx)
        self.emitter.emit("SPM_Libraries_CL", [row for r in results for row in r["libraries"]], ctx.now)
        self.emitter.emit("SPM_RecycleBins_CL", recycle_rows, ctx.now)
        self.emitter.emit("SPM_Tenant_CL", [checks.tenant_row(site_rows, recycle_rows, self.settings, ctx.now, tenant_usage)],
                          ctx.now)

        ctx.bump("findingsPurged", checks.purge_out_of_scope(self.store))
        ctx.bump("findingsPurged", checks.purge_long_archived(self.store, ctx.now, self.settings.archived_findings_days))
        ctx.bump("smallCategoryDropped", checks.drop_small_category_findings(self.store, self.settings.category_min_bytes))
        for name, refresh in (("duplicateGroups", checks.refresh_duplicates), ("linksRefreshed", checks.refresh_stale_links)):
            try:
                ctx.bump(name, refresh(self.store, self.graph, ctx.now))
            except BudgetExceeded:
                ctx.note(f"{name}: stopped at the time budget, continues tomorrow")
        try:
            ctx.bump("versionFilesRead", checks.refresh_version_heavy(self.store, self.graph, self.settings, ctx.now, ctx.out_of_time))
        except BudgetExceeded:
            ctx.note("versionFilesRead: stopped at the time budget, continues tomorrow")
        approvals = exceptions.load(self.settings.tenant_host, ctx.now.date(), self.settings.exceptions_file)
        expired = sum(1 for a in approvals if a.expires < ctx.now.date())
        if expired:
            ctx.note(f"Approved exceptions: {expired} expired; their findings count again ({self.settings.exceptions_file})")
        self.emitter.emit("SPM_Findings_CL", checks.findings_rows(self.store, ctx.now, approvals), ctx.now)
        ctx.bump("reconcileScheduled", checks.schedule_reconciliation(self.store, ctx.now, self.settings.reconcile_days))
        ctx.bump("libraries", sum(len(r["libraries"]) for r in results))

        if self.settings.pilot_probes:
            return run_probes(sites, self.sp, self.graph, self.store, ctx.now)
        return None

    # ------------------------------------------------------------------ run log

    def _run_row(self, ctx: RunContext, status: str, start: float, before: tuple[int, int, int], *,
                 note: str | None = None, probes: dict | None = None) -> dict:
        stats = ctx.stats
        requests, ru, throttled = (0, 0, 0)
        if self.http is not None:
            requests = self.http.stats.requests - before[0]
            ru = self.http.stats.estimated_ru - before[1]
            throttled = self.http.stats.throttled - before[2]
        notes = ([note] if note else []) + ctx.notes
        extra = {k: v for k, v in stats.items() if k not in {"done", "paused", "failed", "gone", "skipped", "itemsProcessed"}}
        if ctx.max_page_size:
            extra["maxPageSize"] = ctx.max_page_size
        probe_summary = {"stats": extra, **(probes or {})}
        if ctx.archive_inventory_captured_at is not None:
            probe_summary["archiveInventoryCapturedAt"] = ctx.archive_inventory_captured_at.isoformat()
        return {
            "RunId": ctx.run_id, "RunType": ctx.run_type, "Status": status,
            "DurationSec": round(self.clock() - start, 1),
            "LibrariesProcessed": stats["done"] + stats["paused"], "LibrariesBaseline": stats["baselines"],
            "LibrariesResync": stats["resyncStarted"] + stats["resyncs"], "LibrariesFailed": stats["failed"],
            "ItemsProcessed": stats["itemsProcessed"], "Requests": requests, "EstimatedRU": ru, "Throttled": throttled,
            "Errors": stats["failed"] + (1 if status == "Failed" else 0),
            "Notes": " | ".join(notes)[:4000] or None,
            "Probes": probe_summary if extra or probes or ctx.archive_inventory_captured_at else None,
        }
