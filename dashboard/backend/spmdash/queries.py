"""Every query the dashboard runs. Fixed KQL over the SPM_*_CL tables only (the dashboard identity's role has a
table condition, so anything else is refused anyway). Request values come in through kql.py and nowhere else.

Daily tables (Sites, Libraries, RecycleBins, Findings, Tenant) are read at their latest snapshot: the rows whose
SnapshotDate is the newest in the last few days. Hourly tables (SiteStorage, Changes, FileEvents, RunLog) by time."""

import json
import logging
from datetime import date, datetime, timedelta

from . import kql
from .names import NamesUnavailable

log = logging.getLogger("spmdash")

SNAPSHOT_DAYS = 3  # how far back to look for the latest daily snapshot
HISTORY_DAYS = 90  # trend charts
PAGE_SIZE = 50
# The whole findings snapshot in one answer, for the dashboard's views. Above this the answer is cut, largest
# files first, and the views say so; a tenant that size needs the paged routes in the views (design pass,
# section 4). 50,000 rows is about 20 MB from Log Analytics (its limit is 64 MB) and about 2 MB gzipped to the
# browser; the cache (cache.py) builds it in the background, so its time doesn't reach the reader.
SNAPSHOT_LIMIT = 50_000

# One row per file: a file flagged for several reasons has one row per reason, and each reason's own columns
# (the duplicate group, the version counts, the category) are only on its row. Combined, not picked.
PER_FILE = (
    " | summarize Types = make_set(FindingType), SizeBytes = max(SizeBytes), SiteId = take_any(SiteId),"
    " FileName = take_any(FileName), WebUrl = take_any(WebUrl), Extension = take_any(Extension),"
    " Category = take_anyif(Category, FindingType == \"Category\"), LastModified = max(LastModified),"
    " DuplicateGroup = take_anyif(DuplicateGroup, isnotempty(DuplicateGroup)),"
    " VersionCount = max(VersionCount), VersionBytes = max(VersionBytes), FirstSeen = min(FirstSeen),"
    " UrlAsOf = max(UrlAsOf), ApprovedUntil = max(ApprovedUntil),"
    " ApprovalRef = take_anyif(ApprovalRef, isnotempty(ApprovalRef)) by DriveId, ItemId"
)

# JSON held as text in the tables; parsed before it leaves the backend.
# Log Analytics also returns dynamic values (make_set, make_list) as text.
JSON_COLUMNS = {"BytesByCategory", "FilesByType", "TopExtensions", "ChecksFailed", "Probes", "Types", "Files"}
# Empty text in Log Analytics means "no value"; ids-only rows have FileName and WebUrl empty.
EMPTY_IS_NONE = {"FileName", "WebUrl"}


def latest(table: str, where: str = "", columns: str = "") -> str:
    """Rows of a daily table at its newest snapshot. `where` and `columns` are fixed text from this module."""
    base = f"{table} | where TimeGenerated > ago({SNAPSHOT_DAYS}d)"
    return (f"let snap = toscalar({base} | summarize max(SnapshotDate));\n"
            f"{base} | where SnapshotDate == snap{where}{columns}")


class Queries:
    def __init__(self, logs, workspace_id: str, names=None, names_in_logs: bool = False):
        self._logs = logs  # LogsClient (data.py) or a fake
        self._ws = workspace_id
        self._names = names  # FindingNames, or None when names are in Log Analytics
        self._names_in_logs = names_in_logs

    @property
    def names_in_logs(self) -> bool:
        return self._names_in_logs

    def _rows(self, query: str) -> list[dict]:
        rows = self._logs.query(self._ws, query)
        for row in rows:
            for col in JSON_COLUMNS & row.keys():
                if isinstance(row[col], str) and row[col]:
                    try:
                        row[col] = json.loads(row[col])
                    except ValueError:
                        pass
            for col, value in row.items():
                if isinstance(value, (datetime, date)):
                    row[col] = value.isoformat()
            for col in EMPTY_IS_NONE & row.keys():
                if row[col] == "":
                    row[col] = None
        return rows

    # -- tenant
    def tenant(self) -> dict:
        history = self._rows(
            f"SPM_Tenant_CL | where TimeGenerated > ago({HISTORY_DAYS}d)\n"
            "| summarize arg_max(TimeGenerated, *) by Day = startofday(TimeGenerated)\n"
            "| project Day, UsedBytes, FileBytes, InScopeUsedBytes, RecycleFirstStageBytes, QuotaBytes, IsComplete\n"
            "| order by Day asc")
        current = self._rows("SPM_Tenant_CL | where TimeGenerated > ago(3d) | top 1 by TimeGenerated desc")
        return {"current": current[0] if current else None, "history": history}

    # -- sites
    def _site_rows(self, where: str = "") -> list[dict]:
        # Hourly archive rows carry no SnapshotDate, so they cannot displace the daily metrics snapshot.
        base = f"SPM_Sites_CL | where TimeGenerated > ago({SNAPSHOT_DAYS}d)"
        rows = self._rows(
            f"let snap = toscalar({base} | summarize max(SnapshotDate));\n"
            f"{base}{where}"
            " | extend ArchiveMarker = isnull(SnapshotDate) and isnotempty(tostring(column_ifexists('ArchiveStatus', '')))"
            " | where ArchiveMarker or SnapshotDate == snap"
            " | summarize arg_max(TimeGenerated, *) by SiteId, ArchiveMarker")
        sites, markers = {}, []
        for row in rows:
            if row.pop("ArchiveMarker", False):
                markers.append(row)
            else:
                sites[row["SiteId"]] = row
        for marker in markers:
            site = sites.setdefault(marker["SiteId"], {"SiteId": marker["SiteId"]})
            site.update({k: marker[k] for k in ("SiteUrl", "SiteTitle", "ArchiveStatus", "LastScannedAt") if marker.get(k)})
        return list(sites.values())

    def sites(self) -> list[dict]:
        rows = self._site_rows()
        growth = self._growth()
        for row in rows:
            row.update(growth.get(row.get("SiteId"), {"Growth7dBytes": None, "Growth30dBytes": None, "HistoryDays": 0}))
        return rows

    def _growth(self) -> dict:
        """Growth over 7 and 30 days from the hourly storage samples, as far as the history goes."""
        rows = self._rows(
            f"SPM_SiteStorage_CL | where TimeGenerated > ago(31d) and isnotnull(StorageUsedBytes)\n"
            "| summarize arg_max(TimeGenerated, StorageUsedBytes) by SiteId, Day = startofday(TimeGenerated)\n"
            "| project SiteId, Day, StorageUsedBytes")
        by_site: dict[str, list] = {}
        for row in rows:
            by_site.setdefault(row["SiteId"], []).append((row["Day"], row["StorageUsedBytes"]))
        out = {}
        for site, points in by_site.items():
            points.sort()
            days = {d[:10]: b for d, b in points}
            last_day = date.fromisoformat(points[-1][0][:10])

            def back(n, days=days, last_day=last_day, now=points[-1][1]):
                then = days.get((last_day - timedelta(days=n)).isoformat())
                return None if then is None or now is None else now - then

            out[site] = {"Growth7dBytes": back(7), "Growth30dBytes": back(30), "HistoryDays": len(points)}
        return out

    def site(self, site_id: str) -> dict | None:
        lit = kql.literal(kql.site_id(site_id))
        rows = self._site_rows(f" | where SiteId == {lit}")
        if not rows:
            return None
        return {
            "site": rows[0],
            "libraries": self._rows(latest("SPM_Libraries_CL", f" | where SiteId == {lit}", " | order by StorageBytes desc")),
            "recycleBin": next(iter(self._rows(latest("SPM_RecycleBins_CL", f" | where SiteId == {lit}"))), None),
            "history": self._rows(
                f"SPM_SiteStorage_CL | where TimeGenerated > ago({HISTORY_DAYS}d) and SiteId == {lit}\n"
                "| summarize arg_max(TimeGenerated, StorageUsedBytes, RecycleBinBytes) by Day = startofday(TimeGenerated)\n"
                "| project Day, StorageUsedBytes, RecycleBinBytes | order by Day asc"),
            "changes": {w: self._changes_by_site(w, lit) for w in kql.WINDOWS},
        }

    def recycle_bins(self) -> list[dict]:
        return self._rows(latest("SPM_RecycleBins_CL"))

    # -- findings
    def finding_summary(self) -> list[dict]:
        return self._rows(latest(
            "SPM_Findings_CL", "",
            " | extend Approved = isnotempty(ApprovedUntil)"
            " | summarize Files = count(), Bytes = sum(SizeBytes) by FindingType, Category, Approved"))

    def findings(self, finding_type: str | None, site_id: str | None, page_no: int, approved: bool = False) -> dict:
        where = " | where " + ("isnotempty(ApprovedUntil)" if approved else "isempty(ApprovedUntil)")
        if finding_type:
            where += f" and FindingType == {kql.literal(kql.finding_type(finding_type))}"
        if site_id:
            where += f" and SiteId == {kql.literal(kql.site_id(site_id))}"
        # One row per file: a file can be flagged for several reasons.
        base = latest("SPM_Findings_CL", where, PER_FILE)
        total = self._rows(base + " | count")
        rows = self._rows(base + f" | order by SizeBytes desc, ItemId asc | take {(page_no + 1) * PAGE_SIZE}")
        rows = rows[page_no * PAGE_SIZE:]
        named = self._add_names(rows)
        return {"total": total[0]["Count"] if total else 0, "page": page_no, "pageSize": PAGE_SIZE,
                "namesAvailable": named, "rows": rows}

    def findings_snapshot(self) -> dict:
        """Every open finding at the latest snapshot, one row per file, largest first, with names."""
        rows = self._rows(latest(
            "SPM_Findings_CL", "",
            PER_FILE + f" | order by SizeBytes desc, ItemId asc | take {SNAPSHOT_LIMIT + 1}"))
        truncated = len(rows) > SNAPSHOT_LIMIT
        rows = rows[:SNAPSHOT_LIMIT]
        named = True
        if not self._names_in_logs and self._names is not None:
            try:
                found = self._names.by_drives([r.get("DriveId") for r in rows])
            except NamesUnavailable as exc:
                log.warning("file names unavailable: %s", exc)
                found, named = {}, False
            for row in rows:
                hit = found.get((row.get("DriveId"), row.get("ItemId")))
                row["FileName"] = hit["name"] if hit else None
                row["WebUrl"] = hit["webUrl"] if hit else None
                row["StillFlagged"] = bool(hit) if named else None
        return {"truncated": truncated, "limit": SNAPSHOT_LIMIT, "namesAvailable": named, "rows": rows}

    def recent_moves(self) -> list[str]:
        """Files an operator moved to the recycle bin (or found gone) in the last 3 hours: hidden until a scan
        drops them. Empty where the actions table doesn't exist (actions off)."""
        try:
            rows = self._rows('SPM_Actions_CL | where TimeGenerated > ago(3h) | where Result in ("Moved", "Gone")'
                              " | distinct DriveId, ItemId")
        except Exception as exc:  # noqa: BLE001: no table, or Log Analytics busy: the in-memory list still applies
            log.warning("recent moves unavailable: %s", exc)
            return []
        return [f"{r['DriveId']}/{r['ItemId']}" for r in rows if r.get("DriveId") and r.get("ItemId")]

    def libraries(self) -> list[dict]:
        return self._rows(latest("SPM_Libraries_CL", "", " | project-away TenantId, Type, _ResourceId"))

    def storage_history(self) -> list[dict]:
        """Every site's storage, one sample a day (the day's last), for the trend charts."""
        return self._rows(
            f"SPM_SiteStorage_CL | where TimeGenerated > ago({HISTORY_DAYS}d)\n"
            "| summarize arg_max(TimeGenerated, StorageUsedBytes, RecycleBinBytes) by SiteId, Day = startofday(TimeGenerated)\n"
            "| project SiteId, Day, StorageUsedBytes, RecycleBinBytes | order by Day asc")

    def duplicates(self, page_no: int) -> dict:
        base = latest(
            "SPM_Findings_CL", ' | where FindingType == "Duplicate" and isempty(ApprovedUntil)',
            " | summarize Copies = count(), SizeBytes = max(SizeBytes),"
            " Files = make_list(bag_pack('SiteId', SiteId, 'DriveId', DriveId, 'ItemId', ItemId,"
            " 'FileName', FileName, 'WebUrl', WebUrl, 'LastModified', LastModified), 20) by DuplicateGroup"
            " | where Copies > 1 | extend ExtraBytes = (Copies - 1) * SizeBytes")
        total = self._rows(base + " | count")
        groups = self._rows(base + f" | order by ExtraBytes desc, DuplicateGroup asc | take {(page_no + 1) * PAGE_SIZE}")
        groups = groups[page_no * PAGE_SIZE:]
        files = [f for g in groups for f in g.get("Files") or [] if isinstance(f, dict)]
        for f in files:
            for col in EMPTY_IS_NONE & f.keys():
                if f[col] == "":
                    f[col] = None
        named = self._add_names(files)
        return {"total": total[0]["Count"] if total else 0, "page": page_no, "pageSize": PAGE_SIZE,
                "namesAvailable": named, "groups": groups}

    def _add_names(self, rows: list[dict]) -> bool:
        """Ids only in Log Analytics: names and links from the findings table. A row with none is a closed finding.
        Returns False when the table couldn't be read: the rows keep their ids, and the page says names are missing."""
        if self._names_in_logs or self._names is None:
            return True
        try:
            found = self._names.lookup([(r.get("DriveId"), r.get("ItemId")) for r in rows])
        except NamesUnavailable as exc:
            log.warning("file names unavailable: %s", exc)
            for row in rows:
                row["StillFlagged"] = None
            return False
        for row in rows:
            hit = found.get((row.get("DriveId"), row.get("ItemId")))
            row["FileName"] = hit["name"] if hit else None
            row["WebUrl"] = hit["webUrl"] if hit else None
            row["UrlAsOf"] = hit["urlAsOf"] if hit else row.get("UrlAsOf")
            row["StillFlagged"] = bool(hit)
        return True

    # -- changes
    def _since(self, w: str) -> str:
        days = kql.WINDOWS[w]
        if days is None:
            return ("RunId == toscalar(SPM_RunLog_CL | where TimeGenerated > ago(2d) and RunType == \"Hourly\""
                    " | top 1 by TimeGenerated desc | project RunId)")
        return f"TimeGenerated > ago({days}d)"

    def _changes_by_site(self, w: str, site_lit: str | None = None) -> list[dict]:
        site = f" and SiteId == {site_lit}" if site_lit else ""
        return self._rows(
            f"SPM_Changes_CL | where TimeGenerated > ago(31d) and {self._since(w)}{site}\n"
            "| summarize CreatedCount = sum(CreatedCount), CreatedBytes = sum(CreatedBytes),"
            " ModifiedCount = sum(ModifiedCount), ModifiedNetBytes = sum(ModifiedNetBytes),"
            " DeletedCount = sum(DeletedCount), DeletedBytes = sum(DeletedBytes) by SiteId")

    def changes(self, w: str) -> dict:
        w = kql.window(w)
        return {
            "window": w,
            "bySite": self._changes_by_site(w),
            "events": self._rows(
                f"SPM_FileEvents_CL | where TimeGenerated > ago(31d) and {self._since(w)}\n"
                "| project TimeGenerated, EventType, SiteId, DriveId, ItemId, FileName, WebUrl, Extension, Category,"
                " SizeBytes, IsLarge | order by TimeGenerated desc | take 200"),
        }

    # -- scanner
    def runs(self) -> list[dict]:
        return self._rows(
            "SPM_RunLog_CL | where TimeGenerated > ago(7d)\n"
            "| project TimeGenerated, RunId, RunType, Status, DurationSec, LibrariesProcessed, LibrariesBaseline,"
            " LibrariesResync, LibrariesFailed, ItemsProcessed, Requests, EstimatedRU, Throttled, Errors, Notes,"
            " ArchiveInventoryCapturedAt=todatetime(Probes.archiveInventoryCapturedAt)"
            " | order by TimeGenerated desc")
