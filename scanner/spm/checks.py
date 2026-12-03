"""Daily site-level checks (architecture §2): staleness, version limits, recycle bins, duplicates,
version-heavy files, the findings snapshot and the tenant row. Each REST call can fail on its own; the failure is recorded on the
site row (ChecksFailed) and the other checks still run."""

from __future__ import annotations

import zlib
from collections import defaultdict
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from statistics import median

from .config import Settings
from .delta import GONE, READY
from .exceptions import Approval, approval_for
from .classify import file_type
from .graph import ARCHIVE_STATES, GraphClient
from .http import AccessDenied, HttpError
from .sharepoint import EMPTY_GUID, SharePointClient, parse_time
from .state import StateStore


# SharePoint's own libraries, by internal name (the same in every language: "Nettstedsobjekter" is SiteAssets).
# They are not judged against the version standard.
PRESERVATION_HOLD = frozenset({"PreservationHoldLibrary", "Preservation_x0020_Hold_x0020_Library"})
SYSTEM_LIBRARIES = frozenset({"SiteAssets", "Style_x0020_Library", "FormServerTemplates", "SiteCollectionDocuments",
                              "SiteCollectionImages"}) | PRESERVATION_HOLD


def is_system_library(library: dict) -> bool:
    return library.get("EntityTypeName") in SYSTEM_LIBRARIES


def storage_bytes(usage: dict | None) -> int | None:
    """SharePoint's storage figure for a whole site collection (`/_api/site/usage`), the number the admin center
    shows as StorageUsageCurrent. REST (nometadata) sends 64-bit numbers as text."""
    value = (usage or {}).get("Storage")
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def site_collection(site_id: str) -> str:
    """The site-collection part of a Graph site id (`host,collectionId,webId`). Subsites share it, and share their
    collection's storage figure, so the tenant total counts each collection once."""
    parts = site_id.split(",")
    return parts[1].lower() if len(parts) == 3 else site_id


@dataclass
class TenantUsage:
    """SharePoint's storage figure summed over every site collection, in scope or not (OneDrive never)."""
    used_bytes: int = 0
    read: int = 0
    not_read: int = 0
    excluded: int = 0


TRIM_MODES = {0: "manual", 1: "time", 2: "automatic"}  # VersionPolicies.DefaultTrimMode (pilot 6, ⚠ community mapping)


def version_status(library: dict, standard: int) -> tuple[bool, str]:
    """(compliant, mode). Mode comes from VersionPolicies when the library query could expand it: automatic and
    time-based limits are listed separately and are not the standard (decision D3). Without it, mode is 'manual'
    when a count limit is set and 'off' when versioning is disabled."""
    if not library.get("EnableVersioning"):
        return False, "off"
    policies = library.get("VersionPolicies")
    if isinstance(policies, dict):
        mode = TRIM_MODES.get(policies.get("DefaultTrimMode"), "unknown")
        if mode == "manual" and int(policies.get("DefaultExpireAfterDays") or 0) > 0:
            mode = "time"
        if mode != "manual":
            return False, mode
    limit = library.get("MajorVersionLimit")
    if limit in (None, 0):
        return False, "unknown"
    return int(limit) == standard, "manual"


def site_version_status(template: dict, standard: int) -> tuple[bool | None, str]:
    """(compliant, mode) of the limit the site gives new libraries. −1 means it follows the organisation's limit
    ('tenant'), which only a SharePoint admin can read, so compliance is unknown there."""
    if template.get("MajorVersionLimit") == -1:
        return None, "tenant"
    return version_status({**template, "EnableVersioning": True}, standard)


def library_storage(sp: SharePointClient, url: str, library: dict) -> tuple[int, int] | None:
    """(StorageBytes, VersionBytes) from the library's root-folder storage metrics (check C3). Total minus the
    current file streams is old versions: the streams matched the delta scan's file bytes (pilot 14). An empty
    library costs no request."""
    if int(library.get("ItemCount") or 0) == 0:
        return 0, 0
    metrics = sp.storage_metrics(url, library.get("Id"))
    total, streams = metrics.get("TotalSize"), metrics.get("TotalFileStreamSize")
    if total is None or streams is None:
        return None
    return int(total), max(int(total) - int(streams), 0)  # REST sends 64-bit numbers as text


def is_version_heavy(storage_bytes: int, version_bytes: int, settings: Settings) -> bool:
    """Old versions take most of the library's space, and enough of it to matter."""
    return version_bytes >= settings.version_heavy_min_bytes and version_bytes * 100 > storage_bytes * settings.version_heavy_percent


def _attempt(failed: list[str], name: str, fn: Callable, default=None):
    try:
        return fn()
    except AccessDenied:
        failed.append(f"{name}:denied")
    except (HttpError, ValueError) as error:
        failed.append(f"{name}:{getattr(error, 'status', 'error')}")
    return default


TOP_EXTENSIONS = 20


def file_types(counters: list[dict]) -> tuple[dict | None, list | None]:
    """Every file of a site by type ({type: {files, bytes}}) and its most-used extensions by size, from the libraries'
    counters. Extensions and counts only, no names. None while a library's counters predate file types (they are
    complete after its next full rebuild), so a partial picture is never shown as the whole."""
    if any("types" not in c for c in counters):
        return None, None
    by_type: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    by_ext: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for c in counters:
        for bucket, totals in ((c["types"], by_type), (c["extensions"], by_ext)):
            for key, (count, size) in bucket.items():
                totals[key][0] += int(count)
                totals[key][1] += int(size)
    types = {k: {"files": n, "bytes": b} for k, (n, b) in sorted(by_type.items(), key=lambda kv: -kv[1][1])}
    top = sorted(by_ext.items(), key=lambda kv: -kv[1][1])[:TOP_EXTENSIONS]
    return types, [{"ext": e, "type": file_type(e), "files": n, "bytes": b} for e, (n, b) in top]


def site_checks(site: dict, drives: list[dict], sp: SharePointClient, graph: GraphClient,
                settings: Settings, now: datetime, quota: dict | None = None, usage: dict | None = None) -> dict:
    """Returns {'site': row, 'libraries': [rows], 'recycle': row} for SPM_Sites_CL / SPM_Libraries_CL / SPM_RecycleBins_CL.
    `usage`: the site's usage already read for the tenant total, so it isn't read twice."""
    url, failed = site["url"], []
    web = _attempt(failed, "web", lambda: sp.web(url), {}) or {}
    info = _attempt(failed, "site", lambda: sp.site(url), {}) or {}
    if usage is None:
        usage = _attempt(failed, "usage", lambda: sp.usage(url), {}) or {}
    lists = _attempt(failed, "versionPolicies", lambda: sp.libraries(url, extra_select=",VersionPolicies", expand="VersionPolicies"))
    if lists is None:  # the expanded query failed: fall back to count limits only
        lists = _attempt(failed, "lists", lambda: sp.libraries(url), []) or []
    template = _attempt(failed, "siteVersionPolicy", lambda: sp.site_version_policy(url))
    site_compliant, site_mode = site_version_status(template, settings.version_standard) if template else (None, None)
    group_id = (info.get("GroupId") or "").lower()
    group_connected = bool(group_id) and group_id != EMPTY_GUID
    recycle = _attempt(failed, "recycle", lambda: sp.recycle_bin(url, now))
    if recycle is not None:
        recycle_status, recycle_bytes = "ok", int(recycle["first"]["bytes"])  # only the first stage counts toward storage
    elif quota and quota.get("deleted") is not None:
        # The recycle bin itself is denied to a reader (pilot 11), but SharePoint's quota (`quota.deleted`) says
        # how much it holds. ⚠ Which stages that figure covers isn't documented. Counts and ages stay unknown.
        recycle_status, recycle_bytes = "quota", int(quota["deleted"])
    else:
        recycle_status, recycle_bytes = ("denied" if "recycle:denied" in failed else "failed"), None
    unknown_stage = {"items": None, "bytes": None, "oldestDays": None}
    recycle = recycle or {"first": unknown_stage, "second": unknown_stage}

    live = [d for d in drives if d.get("status") != GONE]
    counters = [d.get("counters") or {} for d in live]
    file_bytes = sum(int(c.get("bytes") or 0) for c in counters)
    categories: dict[str, int] = defaultdict(int)
    for c in counters:
        for name, (_, size) in (c.get("categories") or {}).items():
            categories[name] += int(size)
    files_by_type, top_extensions = file_types(counters)
    last_file_change = max((c.get("maxLastModified") for c in counters if c.get("maxLastModified")), default=None)
    last_activity = max(filter(None, [parse_time(web.get("LastItemUserModifiedDate")), parse_time(last_file_change)]), default=None)

    storage_used = storage_bytes(usage)
    if storage_used is None and quota and quota.get("used") is not None:
        storage_used = int(quota["used"])

    by_name = {d.get("name"): d for d in live if not d.get("web")}  # a subsite's "Documents" isn't the site's
    library_rows, non_standard, version_heavy, storage_failed = [], 0, 0, []
    for lib in lists:
        if is_system_library(lib):
            compliant, mode = None, "system"
        else:
            compliant, mode = version_status(lib, settings.version_standard)
            non_standard += 0 if compliant else 1
        storage = _attempt(storage_failed, "storageMetrics", lambda lib=lib: library_storage(sp, url, lib))
        heavy = is_version_heavy(*storage, settings) if storage else None
        version_heavy += 1 if heavy else 0
        drive = by_name.get(lib.get("Title")) or {}
        library_rows.append({
            "SnapshotDate": now, "SiteId": site["siteId"], "DriveId": drive.get("driveId"), "ListId": lib.get("Id"),
            "LibraryName": lib.get("Title"), "ItemCount": lib.get("ItemCount"),
            "FileBytes": (drive.get("counters") or {}).get("bytes"), "FileCount": (drive.get("counters") or {}).get("files"),
            "StorageBytes": storage[0] if storage else None, "VersionBytes": storage[1] if storage else None,
            "IsVersionHeavy": heavy, "VersioningEnabled": lib.get("EnableVersioning"),
            "MajorVersionLimit": lib.get("MajorVersionLimit"), "MinorVersionsEnabled": lib.get("EnableMinorVersions"),
            "VersionPolicyMode": mode, "IsVersionCompliant": compliant, "ScanState": drive.get("status"),
        })
    failed += sorted(set(storage_failed))  # once per site, not once per library
    # Subsite libraries are scanned and counted with their site. Their version settings and storage metrics are
    # read on the top-level site only for now, so they are marked "subsite" and the old-version figure is estimated.
    subsite_drives = [d for d in live if d.get("web")]
    for drive in subsite_drives:
        library_rows.append({
            "SnapshotDate": now, "SiteId": site["siteId"], "DriveId": drive.get("driveId"), "LibraryName": drive.get("name"),
            "SubsiteUrl": drive["web"], "FileBytes": (drive.get("counters") or {}).get("bytes"),
            "FileCount": (drive.get("counters") or {}).get("files"),
            "VersionPolicyMode": "subsite", "ScanState": drive.get("status"),
        })

    # Old versions: exact when every library's storage metrics were read, otherwise estimated from the site total.
    if lists and not storage_failed and all(r.get("VersionBytes") is not None for r in library_rows):
        overhead, overhead_source = sum(r["VersionBytes"] for r in library_rows), "storage-metrics"
    elif storage_used is not None:
        overhead, overhead_source = max(storage_used - file_bytes - (recycle_bytes or 0), 0), "estimate"
    else:
        overhead, overhead_source = None, None

    site_row = {
        "SnapshotDate": now, "SiteId": site["siteId"], "SiteUrl": url, "SiteTitle": web.get("Title") or site.get("title"),
        "Template": web.get("WebTemplate"), "IsGroupConnected": group_connected,
        "LastContentActivity": last_activity,
        "IsStale": bool(last_activity and (now - last_activity).days > settings.stale_days),
        "StorageUsedBytes": storage_used, "FileBytes": file_bytes, "VersionOverheadBytes": overhead,
        "VersionOverheadSource": overhead_source,
        "RecycleBinBytes": recycle_bytes, "FileCount": sum(int(c.get("files") or 0) for c in counters),
        "LibraryCount": (len(lists) + len(subsite_drives)) or len(live), "NonStandardLibraries": non_standard,
        "VersionHeavyLibraries": version_heavy, "SiteVersionPolicyMode": site_mode,
        "SiteMajorVersionLimit": template.get("MajorVersionLimit") if site_mode == "manual" else None,
        "IsSiteVersionCompliant": site_compliant,
        "ColdBytes": sum(int((c.get("cold") or [0, 0])[1]) for c in counters),
        "BytesByCategory": dict(categories), "FilesByType": files_by_type, "TopExtensions": top_extensions,
        "ChecksFailed": failed or None,
    }
    recycle_row = {
        "SnapshotDate": now, "SiteId": site["siteId"],
        "FirstStageItems": recycle["first"]["items"], "FirstStageBytes": recycle["first"]["bytes"],
        "FirstStageOldestDays": recycle["first"]["oldestDays"],
        "SecondStageItems": recycle["second"]["items"], "SecondStageBytes": recycle["second"]["bytes"],
        "SecondStageOldestDays": recycle["second"]["oldestDays"], "Status": recycle_status,
    }
    return {"site": site_row, "libraries": library_rows, "recycle": recycle_row}


GROWTH_HISTORY_DAYS = 35
GROWTH_MIN_DAYS = 14


def growth_anomaly(history: list, today: date, used: int | None, settings: Settings) -> dict:
    """Check C7: a site's growth since yesterday against its own usual daily growth over the last weeks, so a media
    site's normal 30 GB day stays quiet and a small site's sudden 8 GB doesn't. Usual = the median daily growth; the
    spread is the median absolute deviation, so one odd day in the history doesn't move it. Unusual: more than
    the median plus five scaled deviations and more than twice the median (a very regular site has almost no
    spread), and at least SPM_GROWTH_ANOMALY_MIN_BYTES. Needs 14 days of history.
    `history` is [[isoDate, bytes], ...] from earlier daily runs."""
    points = sorted((date.fromisoformat(d), int(b)) for d, b in history if date.fromisoformat(d) < today)
    if used is None or not points or points[-1][0] != today - timedelta(days=1):
        return {"Growth1dBytes": None, "GrowthUsualBytes": None, "IsGrowthAnomaly": None}
    growth = used - points[-1][1]
    daily = [b2 - b1 for (d1, b1), (d2, b2) in zip(points, points[1:]) if (d2 - d1).days == 1]
    if len(daily) < GROWTH_MIN_DAYS:
        return {"Growth1dBytes": growth, "GrowthUsualBytes": None, "IsGrowthAnomaly": None}
    usual = median(daily)
    spread = 1.4826 * median(abs(g - usual) for g in daily)  # scaled to a standard deviation for normal data
    unusual = growth >= settings.growth_anomaly_min_bytes and growth > max(usual + 5 * spread, 2 * usual)
    return {"Growth1dBytes": growth, "GrowthUsualBytes": int(usual), "IsGrowthAnomaly": unusual}


def with_today(history: list, today: date, used: int | None) -> list:
    """The history kept on the site record: the last GROWTH_HISTORY_DAYS daily figures, today's replacing any
    earlier one from today."""
    kept = [[d, b] for d, b in history if d != today.isoformat() and date.fromisoformat(d) > today - timedelta(days=GROWTH_HISTORY_DAYS)]
    return sorted(kept + ([[today.isoformat(), int(used)]] if used is not None else []))


def tenant_row(site_rows: list[dict], recycle_rows: list[dict], settings: Settings, now: datetime,
               usage: TenantUsage | None = None) -> dict:
    """UsedBytes is SharePoint's figure for every site collection (`usage`), so the allow-list, excluded sites and
    the time budget don't shrink it. Without `usage` it falls back to the sites checked today."""
    in_scope = sum(int(r.get("StorageUsedBytes") or 0) for r in site_rows)
    readable = [r for r in recycle_rows if r.get("Status") == "ok"]
    used = usage.used_bytes if usage else in_scope
    quota = settings.tenant_quota_bytes
    return {
        "SnapshotDate": now, "UsedBytes": used, "UsedSource": "sharepoint-site-usage" if usage else "in-scope-sites",
        "SitesRead": usage.read if usage else None, "SitesNotRead": usage.not_read if usage else None,
        "SitesExcluded": usage.excluded if usage else None,
        "IsComplete": bool(usage) and usage.not_read == 0, "InScopeUsedBytes": in_scope,
        "QuotaBytes": quota or None,
        "PercentUsed": round(used / quota * 100, 2) if quota else None,
        "QuotaSource": "config" if quota else "unknown", "QuotaConfirmedDate": settings.tenant_quota_confirmed,
        "SiteCount": len(site_rows), "FileBytes": sum(int(r.get("FileBytes") or 0) for r in site_rows),
        # Stages only where the recycle bin itself could be read; the whole figure per site is on SPM_Sites_CL.
        "RecycleFirstStageBytes": sum(int(r["FirstStageBytes"]) for r in readable) if readable else None,
        "RecycleSecondStageBytes": sum(int(r["SecondStageBytes"]) for r in readable) if readable else None,
    }


def live_drive_ids(store: StateStore, *, include_archived: bool = False) -> set[str]:
    """Libraries the scanner still covers: not gone, on a site that is in scope."""
    in_scope = {s["siteId"] for s in store.list_sites()
                if s.get("inScope") and (include_archived or s.get("archiveStatus") not in ARCHIVE_STATES)}
    return {d["driveId"] for d in store.list_drives() if d["siteId"] in in_scope and d.get("status") != GONE}


def purge_out_of_scope(store: StateStore) -> int:
    """Deletes the findings (file names and URLs) of libraries that are gone or whose site left the scope, so they
    are neither refreshed nor sent to Log Analytics again (pre-pilot review M1). Returns the number deleted."""
    live = live_drive_ids(store, include_archived=True)
    stale = [(drive_id, item_id) for drive_id, item_id, _ in store.iter_findings() if drive_id not in live]
    for drive_id, item_id in stale:
        store.delete_finding(drive_id, item_id)
    return len(stale)


def purge_long_archived(store: StateStore, now: datetime, days: int) -> int:
    """Deletes the findings (file names and URLs) of sites archived for more than `days` (SPM_ARCHIVED_FINDINGS_DAYS),
    so an archived site's file names aren't kept for years (architecture section 6). A site records when it was first
    seen archived. Its libraries are marked for a full resync, which runs only if the site comes back, so its flagged
    files are found again then. Returns the number of findings deleted."""
    expired = set()
    for site in store.list_sites():
        archived = site.get("inScope") and site.get("archiveStatus") in ARCHIVE_STATES
        since = site.get("archivedSince")
        if archived and not since:
            site["archivedSince"] = now.isoformat()
            store.put_site(site)
        elif not archived and since:
            site.pop("archivedSince")
            store.put_site(site)
        elif archived and now - datetime.fromisoformat(since) > timedelta(days=days):
            expired.add(site["siteId"])
    if not expired:
        return 0
    drives = {d["driveId"]: d for d in store.list_drives() if d["siteId"] in expired}
    stale = [(drive_id, item_id) for drive_id, item_id, _ in store.iter_findings() if drive_id in drives]
    for drive_id, item_id in stale:
        store.delete_finding(drive_id, item_id)
    for drive_id in {drive_id for drive_id, _ in stale}:
        drive = drives[drive_id]
        if not drive.get("pendingReset"):
            drive["pendingReset"] = "archived"
            store.put_drive(drive)
    return len(stale)


def drop_small_category_findings(store: StateStore, min_bytes: int) -> int:
    """Removes the "Category" finding from media, archive and program files below SPM_CATEGORY_MIN_BYTES, for files
    flagged before the floor was set or raised. A file with no finding type left loses its name and URL at once
    (GDPR data minimisation) instead of waiting for its library's next full resync. Returns the number of files."""
    if min_bytes <= 0:
        return 0
    changed = 0
    for drive_id, item_id, finding in list(store.iter_findings()):
        types = finding.get("types") or []
        if "Category" not in types or int(finding.get("size") or 0) >= min_bytes:
            continue
        rest = [t for t in types if t != "Category"]
        if rest:
            store.upsert_finding(drive_id, item_id, {**finding, "types": rest})
        else:
            store.delete_finding(drive_id, item_id)
        changed += 1
    return changed


def refresh_duplicates(store: StateStore, graph: GraphClient, now: datetime, max_groups: int = 500) -> int:
    """Groups of ≥ 2 files with the same quickXorHash and size. Members get a 'Duplicate' finding (name and URL
    fetched on demand). Stale index entries (file changed or gone, or library out of scope) are dropped.
    Returns the number of groups."""
    live = live_drive_ids(store)
    groups = [(k, m) for k, m in store.iter_hash_groups() if len(m) >= 2]
    groups.sort(key=lambda g: int(g[0].rsplit("_", 1)[1]) * (len(g[1]) - 1), reverse=True)
    count = 0
    for hash_key, members in groups[:max_groups]:
        valid = []
        for member, data in members:
            if data["driveId"] not in live:
                store.delete_hash(hash_key, member)
                continue
            record = store.get_items(data["driveId"], [data["itemId"]]).get(data["itemId"])
            if not record or f"{record.get('hash')}_{record.get('size')}" != hash_key:
                store.delete_hash(hash_key, member)
                continue
            valid.append(data)
        if len(valid) < 2:
            continue
        missing = [(d["driveId"], d["itemId"]) for d in valid if not store.get_finding(d["driveId"], d["itemId"])]
        fetched = graph.items_metadata(missing) if missing else {}
        for data in valid:
            drive_id, item_id = data["driveId"], data["itemId"]
            finding = store.get_finding(drive_id, item_id) or _metadata_finding(data, fetched.get((drive_id, item_id)), now)
            if finding is None:
                continue
            if "Duplicate" not in finding["types"]:
                finding["types"] = [*finding["types"], "Duplicate"]
            finding["duplicateGroup"] = hash_key
            store.upsert_finding(drive_id, item_id, finding)
        count += 1
    return count


def _metadata_finding(data: dict, meta: dict | None, now: datetime) -> dict | None:
    """A new finding for a file that wasn't flagged at ingest (a duplicate, or one with heavy versions)."""
    if not meta:
        return None
    return {"siteId": data["siteId"], "name": meta.get("name"), "webUrl": meta.get("webUrl"),
            "size": int(meta.get("size") or 0), "ext": None, "category": "other", "isLarge": False, "isCold": False,
            "lastModified": meta.get("lastModifiedDateTime"), "eTag": meta.get("eTag"),
            "firstSeen": now.isoformat(), "urlAsOf": now.isoformat(), "types": []}


VERSION_RECHECK = timedelta(days=7)    # flagged files: a trim removes versions without changing the file
VERSION_REFRESH = timedelta(days=90)   # the rest: versions only grow when the file changes, and then its hash does


def _set_version_heavy(store: StateStore, drive_id: str, item_id: str, finding: dict | None, check: dict | None) -> None:
    """Adds the 'VersionHeavy' type to a finding (check is a heavy result) or takes it away (check is None)."""
    if finding is None:
        return
    types = [t for t in finding.get("types") or [] if t != "VersionHeavy"]
    finding.pop("versionCount", None)
    finding.pop("versionBytes", None)
    if check:
        types.append("VersionHeavy")
        finding.update(versionCount=check["count"], versionBytes=check["bytes"])
    if types:
        store.upsert_finding(drive_id, item_id, {**finding, "types": types})
    else:
        store.delete_finding(drive_id, item_id)


def refresh_version_heavy(store: StateStore, graph: GraphClient, settings: Settings, now: datetime,
                          out_of_time: Callable[[], bool] = lambda: False) -> int:
    """Check C2: files whose old versions take at least SPM_VERSION_HEAVY_FILE_BYTES get a 'VersionHeavy' finding
    with their number of versions and old-version bytes. The files are those in the duplicate index (at least
    SPM_DUPLICATE_MIN_BYTES). A file is read again when its content changes, a flagged one weekly. At most
    SPM_VERSION_FILE_CHECKS files a day, never-read ones first. Returns the number of files read."""
    live = live_drive_ids(store)
    members = {member: (hash_key, data) for hash_key, group in store.iter_hash_groups()
               for member, data in group if data["driveId"] in live}
    known = store.version_checks()
    flagged = {f"{d}_{i}": (d, i, f) for d, i, f in store.iter_findings() if "VersionHeavy" in (f.get("types") or [])}
    for member in set(known) - set(members):  # deleted, shrunk below the floor, or out of scope
        store.delete_version_check(member)
    for member in set(flagged) - set(members):
        _set_version_heavy(store, *flagged[member], None)

    due = []
    for member, (hash_key, data) in members.items():
        check = known.get(member)
        if check and check.get("heavy") and member not in flagged:
            due.append(("", member, hash_key, data))  # a change at ingest replaced its finding: flag it again
            continue
        age = VERSION_RECHECK if check and check.get("heavy") else VERSION_REFRESH
        if check is None or check.get("hashKey") != hash_key or check["checkedAt"] < (now - age).isoformat():
            due.append(((check or {}).get("checkedAt", ""), member, hash_key, data))
    due = sorted(due, key=lambda d: d[0])[:settings.version_file_checks]

    read = 0
    for start in range(0, len(due), 100):
        if out_of_time():
            break
        chunk = due[start:start + 100]
        found = graph.item_versions([(d["driveId"], d["itemId"]) for *_, d in chunk])
        results = []
        for _, member, hash_key, data in chunk:
            versions = found.get((data["driveId"], data["itemId"]))
            if versions is None:
                continue  # not readable today: tried again tomorrow
            old = sum(int(v.get("size") or 0) for v in versions[1:])  # newest first; the newest is the file itself
            check = {"hashKey": hash_key, "checkedAt": now.isoformat(), "count": len(versions), "bytes": old,
                     "heavy": old >= settings.version_heavy_file_bytes}
            store.put_version_check(member, check)
            results.append((data, check))
            read += 1
        missing = [(d["driveId"], d["itemId"]) for d, c in results if c["heavy"] and not store.get_finding(d["driveId"], d["itemId"])]
        fetched = graph.items_metadata(missing) if missing else {}
        for data, check in results:
            drive_id, item_id = data["driveId"], data["itemId"]
            finding = store.get_finding(drive_id, item_id)
            if check["heavy"]:
                _set_version_heavy(store, drive_id, item_id, finding or _metadata_finding(data, fetched.get((drive_id, item_id)), now), check)
            elif finding and "VersionHeavy" in (finding.get("types") or []):
                _set_version_heavy(store, drive_id, item_id, finding, None)
    return read


def refresh_stale_links(store: StateStore, graph: GraphClient, now: datetime, max_items: int = 2000) -> int:
    """Delta never re-reports files inside a renamed folder, so stored links go stale. Refresh links older than
    a week, oldest first, at most `max_items` a day."""
    cutoff = (now - timedelta(days=7)).isoformat()
    archived = {s["siteId"] for s in store.list_sites() if s.get("archiveStatus") in ARCHIVE_STATES}
    stale = sorted((f.get("urlAsOf") or "", d, i) for d, i, f in store.iter_findings()
                   if f.get("siteId") not in archived and (f.get("urlAsOf") or "") < cutoff)
    refs = [(d, i) for _, d, i in stale[:max_items]]
    if not refs:
        return 0
    fetched = graph.items_metadata(refs)
    for (drive_id, item_id), meta in fetched.items():
        finding = store.get_finding(drive_id, item_id)
        if finding:
            finding.update(name=meta.get("name"), webUrl=meta.get("webUrl"), urlAsOf=now.isoformat())
            store.upsert_finding(drive_id, item_id, finding)
    return len(fetched)


def findings_rows(store: StateStore, now: datetime, approvals: tuple[Approval, ...] = ()) -> Iterator[dict]:
    """One row per finding and type. A type covered by an approved exception (check C4) says until when and under
    which change record. A generator: the snapshot of a tenant with very many flagged files is never held in memory
    as a whole."""
    sites = store.list_sites()
    archived = {s["siteId"] for s in sites if s.get("archiveStatus") in ARCHIVE_STATES}
    site_urls = {s["siteId"]: s.get("url") for s in sites}
    libraries = {d["driveId"]: d.get("name") for d in store.list_drives()}
    for drive_id, item_id, f in store.iter_findings():
        if f.get("siteId") in archived:
            continue
        for finding_type in f.get("types") or []:
            approval = approval_for(approvals, now.date(), site_urls.get(f.get("siteId")), libraries.get(drive_id),
                                    finding_type, f.get("category"))
            yield {
                "SnapshotDate": now, "FindingType": finding_type, "SiteId": f.get("siteId"), "DriveId": drive_id,
                "ItemId": item_id, "FileName": f.get("name"), "WebUrl": f.get("webUrl"), "Extension": f.get("ext"),
                "Category": f.get("category"), "SizeBytes": f.get("size"), "LastModified": f.get("lastModified"),
                "DuplicateGroup": f.get("duplicateGroup") if finding_type == "Duplicate" else None,
                "VersionCount": f.get("versionCount") if finding_type == "VersionHeavy" else None,
                "VersionBytes": f.get("versionBytes") if finding_type == "VersionHeavy" else None,
                "FirstSeen": f.get("firstSeen"), "UrlAsOf": f.get("urlAsOf"),
                "ApprovedUntil": datetime.combine(approval.expires, time.max, UTC) if approval else None,
                "ApprovalRef": approval.change if approval else None,
            }


def schedule_reconciliation(store: StateStore, now: datetime, days: int) -> int:
    """Every library gets a full resync once per `days`: the ones whose id hashes to today's slot."""
    slot, scheduled = now.toordinal() % days, 0
    archived = {s["siteId"] for s in store.list_sites() if s.get("archiveStatus") in ARCHIVE_STATES}
    for drive in store.list_drives():
        if drive.get("siteId") in archived:
            continue
        if drive.get("status") == READY and zlib.crc32(drive["driveId"].encode()) % days == slot and not drive.get("pendingReset"):
            drive["pendingReset"] = "reconcile"
            store.put_drive(drive)
            scheduled += 1
    return scheduled
