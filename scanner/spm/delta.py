"""Per-library delta processing (architecture §4).

States: new → baseline → ready ⇄ resync, and gone. A full enumeration (baseline or resync) stamps every item with a
new generation; at the end, items still on an older generation are swept. Incremental runs adjust per-library
counters by (new − old) using the item index, which is also how deleted items (delivered without a name) get a size.

Data minimisation: the item index never holds names. Names and URLs are stored only in `findings`, for flagged files.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from datetime import datetime

from .classify import OTHER, classify, counted_extension, extension, file_type, hash_hex
from .config import Settings
from .context import RunContext, event_id
from .graph import GraphClient
from .http import AccessDenied, BudgetExceeded, GoneError, HttpError, NotFoundError
from .state import StateStore

NEW, BASELINE, READY, RESYNC, GONE = "new", "baseline", "ready", "resync", "gone"


def empty_counters() -> dict:
    return {"files": 0, "bytes": 0, "folders": 0, "large": [0, 0], "cold": [0, 0], "categories": {}, "types": {},
            "extensions": {}, "maxLastModified": None}


def _count(bucket: dict, key: str, sign: int, size: int) -> None:
    entry = bucket.setdefault(key, [0, 0])
    entry[0] += sign
    entry[1] += sign * size
    if entry == [0, 0]:
        del bucket[key]


def apply(counters: dict, record: dict, sign: int) -> None:
    if record.get("isFolder"):
        counters["folders"] += sign
        return
    size = int(record.get("size") or 0)
    counters["files"] += sign
    counters["bytes"] += sign * size
    category = counters["categories"].setdefault(record.get("category") or OTHER, [0, 0])
    category[0] += sign
    category[1] += sign * size
    if "types" in counters:  # counters from before file types were counted get them at their next full rebuild
        ext = record.get("ext") or ""
        _count(counters["types"], file_type(ext), sign, size)
        _count(counters["extensions"], counted_extension(ext), sign, size)
    for flag, bucket in (("isLarge", "large"), ("isCold", "cold")):
        if record.get(flag):
            counters[bucket][0] += sign
            counters[bucket][1] += sign * size
    modified = record.get("lastModified")
    if sign > 0 and modified and (counters["maxLastModified"] is None or modified > counters["maxLastModified"]):
        counters["maxLastModified"] = modified


def hash_key(record: dict) -> str | None:
    return f"{record['hash']}_{record['size']}" if record.get("hash") else None


def _parse_time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


class DriveScanner:
    def __init__(self, drive: dict, graph: GraphClient, store: StateStore, settings: Settings, ctx: RunContext,
                 *, archived: Callable[[str], bool] | None = None) -> None:
        self.drive = drive
        self.graph = graph
        self.store = store
        self.settings = settings
        self.ctx = ctx
        self.archived = archived
        self.drive_id = drive["driveId"]
        self.site_id = drive["siteId"]

    # ------------------------------------------------------------------ run loop

    def run(self) -> str:
        d = self.drive
        resumed = bool(d.get("pausedAt"))
        pages = 0
        if self.ctx.out_of_time():
            return "skipped"
        try:
            if d.get("pendingReset"):  # manual reset (CLI) or the rolling 30-day reconciliation
                self._start_full(d.pop("pendingReset"))
                resumed = False
            elif d.get("status") in (None, NEW) or not d.get("cursor"):
                self._start_full("baseline")
            while True:
                if pages and self.ctx.out_of_time():
                    return self._pause()
                pages += 1
                full = d["status"] in (BASELINE, RESYNC)
                try:
                    page = self.graph.delta_page(d["cursor"], full=full)
                except GoneError as gone:
                    if resumed:
                        self.ctx.bump("resumeExpired")
                        self._probe("resumeExpired")
                    self.ctx.bump("resyncs")
                    self.ctx.note(f"Library {self.drive_id}: delta token expired (410), full resync started")
                    self._start_full("expired", gone.location)
                    resumed = False
                    continue
                if resumed:
                    self.ctx.bump("resumeOk")
                    self._probe("resumeOk")
                    resumed = False
                items = page.get("value", [])
                self.ctx.bump("itemsProcessed", len(items))
                self.ctx.observe_page(len(items))
                d["maxPageSize"] = max(int(d.get("maxPageSize") or 0), len(items))
                self._process(items, full)
                if page.get("@odata.nextLink"):
                    d["cursor"] = page["@odata.nextLink"]
                    self._save()
                    continue
                d["cursor"] = page.get("@odata.deltaLink") or d["cursor"]
                if full:
                    self._finish_full()
                d["status"] = READY
                d["lastSuccess"] = self.ctx.now.isoformat()
                d["failures"] = 0
                d.pop("pausedAt", None)
                self._save()
                return "done"
        except NotFoundError:
            return self._gone()
        except BudgetExceeded:
            return self._pause()
        except (AccessDenied, HttpError) as error:
            if error.status == 423 and self.archived and self.archived(self.site_id):
                return "archived"
            d["failures"] = int(d.get("failures") or 0) + 1
            d["lastError"] = str(error)[:300]
            self._save()
            self.ctx.note(f"Library {self.drive_id} failed: {getattr(error, 'status', '?')}")
            return "failed"

    def _start_full(self, reason: str, location: str | None = None) -> None:
        d = self.drive
        previous = d.get("counters") or empty_counters()
        d["before"] = {"files": previous["files"], "bytes": previous["bytes"]}
        d["generation"] = int(d.get("generation") or 0) + 1
        d["status"] = BASELINE if reason == "baseline" and d["generation"] == 1 else RESYNC
        d["resyncReason"] = reason
        d["cursor"] = location or self.graph.initial_delta_url(self.drive_id)
        # Counters for the new enumeration build up separately; reports keep the last complete ones until it ends.
        d["building"] = empty_counters()
        d.setdefault("counters", empty_counters())
        d["fullStarted"] = self.ctx.now.isoformat()
        self.ctx.bump("baselines" if d["status"] == BASELINE else "resyncStarted")
        self._save()

    def _probe(self, name: str, amount: int = 1) -> None:
        """Pilot evidence kept on the library itself, so the daily run can report it (SPM_RunLog_CL.Probes)."""
        probe = self.drive.setdefault("probe", {})
        probe[name] = int(probe.get(name) or 0) + amount

    def _pause(self) -> str:
        self.drive["pausedAt"] = self.ctx.now.isoformat()
        self._save()
        return "paused"

    def _save(self) -> None:
        self.store.put_drive(self.drive)

    def _gone(self) -> str:
        d = self.drive
        d["status"] = GONE
        d["counters"] = empty_counters()
        for _, item_id, _f in list(self.store.iter_findings(self.drive_id)):
            self.store.delete_finding(self.drive_id, item_id)
        self._save()
        self.ctx.note(f"Library {self.drive_id} no longer exists")
        return "gone"

    # ------------------------------------------------------------------ pages

    def _record(self, item: dict, generation: int) -> dict:
        file = item.get("file") or {}
        return {
            "isFolder": "folder" in item or "package" in item,
            "parentId": (item.get("parentReference") or {}).get("id"),
            "size": int(item.get("size") or 0),
            "ext": extension(item.get("name")),
            "hash": hash_hex((file.get("hashes") or {}).get("quickXorHash")),
            "lastModified": item.get("lastModifiedDateTime"),
            "eTag": item.get("eTag"),
            "generation": generation,
        }

    def _process(self, items: list[dict], full: bool) -> None:
        d = self.drive
        generation = int(d["generation"])
        counters = d["building"] if full else d["counters"]
        latest: OrderedDict[str, dict] = OrderedDict()
        for item in items:  # the same item can appear more than once; the last occurrence wins
            latest.pop(item["id"], None)
            latest[item["id"]] = item
        ids = [i for i, it in latest.items() if "root" not in it]
        old = {} if full else self.store.get_items(self.drive_id, ids)
        upserts: dict[str, dict] = {}
        deletes: list[str] = []
        deleted_folders: list[str] = []

        for item_id in ids:
            item = latest[item_id]
            previous = old.get(item_id)
            if "deleted" in item:
                if full:
                    deletes.append(item_id)
                    continue
                if previous is None:
                    continue
                deletes.append(item_id)
                self._remove(item_id, previous, counters)
                if previous.get("isFolder"):
                    deleted_folders.append(item_id)
                continue

            record = self._record(item, generation)
            if not record["isFolder"]:
                verdict = classify(item.get("name"), record["size"], _parse_time(record["lastModified"]), self.ctx.now, self.settings)
                record.update(category=verdict.category, isLarge=verdict.is_large, isCold=verdict.is_cold, flagged=verdict.flagged)
            else:
                verdict = None
            if previous is not None:
                apply(counters, previous, -1)
            apply(counters, record, +1)

            if not full and not record["isFolder"]:
                if previous is None:
                    self.ctx.add_change(self.site_id, self.drive_id, record["category"], "created", record["size"])
                else:
                    self.ctx.add_change(self.site_id, self.drive_id, record["category"], "modified", record["size"] - int(previous.get("size") or 0))

            if verdict is not None:
                self._finding(item_id, item, record, previous, verdict, full)
                self._hash(item_id, record, previous)
            upserts[item_id] = record

        if full and deletes:
            # Deleted during the enumeration: drop its finding and duplicate entry too, not only the index row.
            for item_id, gone in self.store.get_items(self.drive_id, deletes).items():
                key = hash_key(gone)
                if key:
                    self.store.delete_hash(key, f"{self.drive_id}_{item_id}")
                self.store.delete_finding(self.drive_id, item_id)
        if upserts:
            self.store.upsert_items(self.drive_id, upserts)
        if deletes:
            self.store.delete_items(self.drive_id, deletes)
        for folder_id in deleted_folders:
            self._cascade(folder_id, counters)

    def _finding(self, item_id: str, item: dict, record: dict, previous: dict | None, verdict, full: bool) -> None:
        if not verdict.flagged:
            if previous is not None and previous.get("flagged"):
                self.store.delete_finding(self.drive_id, item_id)
            return
        if full:
            prior = self.store.get_finding(self.drive_id, item_id) if int(self.drive["generation"]) > 1 else None
            first_seen = (prior or {}).get("firstSeen") or self.ctx.now.isoformat()
        else:
            first_seen = (previous or {}).get("firstFlagged") or self.ctx.now.isoformat()
        record["firstFlagged"] = first_seen
        self.store.upsert_finding(self.drive_id, item_id, {
            "siteId": self.site_id, "name": item.get("name"), "webUrl": item.get("webUrl"), "size": record["size"],
            "ext": record["ext"], "category": record["category"], "isLarge": record["isLarge"], "isCold": record["isCold"],
            "lastModified": record["lastModified"], "eTag": record["eTag"], "firstSeen": first_seen,
            "urlAsOf": self.ctx.now.isoformat(), "types": verdict.finding_types,
        })
        if not full:
            self._event("Created" if previous is None else "Modified", item_id, item.get("name"), item.get("webUrl"), record)

    def _hash(self, item_id: str, record: dict, previous: dict | None) -> None:
        member = f"{self.drive_id}_{item_id}"
        new_key = hash_key(record) if record["size"] >= self.settings.duplicate_min_bytes else None
        old_key = hash_key(previous) if previous and int(previous.get("size") or 0) >= self.settings.duplicate_min_bytes else None
        if old_key and old_key != new_key:
            self.store.delete_hash(old_key, member)
        if new_key:
            self.store.put_hash(new_key, member, {"siteId": self.site_id, "driveId": self.drive_id, "itemId": item_id})

    def _remove(self, item_id: str, previous: dict, counters: dict) -> None:
        apply(counters, previous, -1)
        if previous.get("isFolder"):
            return
        self.ctx.add_change(self.site_id, self.drive_id, previous.get("category") or OTHER, "deleted", int(previous.get("size") or 0))
        if previous.get("flagged"):
            finding = self.store.get_finding(self.drive_id, item_id) or {}
            self._event("Deleted", item_id, finding.get("name"), finding.get("webUrl"), previous)
            self.store.delete_finding(self.drive_id, item_id)
        elif int(previous.get("size") or 0) >= self.settings.duplicate_min_bytes and self.store.get_finding(self.drive_id, item_id):
            self.store.delete_finding(self.drive_id, item_id)  # a duplicate or version-heavy file that was deleted
        key = hash_key(previous)
        if key:
            self.store.delete_hash(key, f"{self.drive_id}_{item_id}")

    def _cascade(self, folder_id: str, counters: dict) -> None:
        """⚠ pilot: whether deleting a folder reports each child is undocumented. Children still in the index are
        orphans; remove them here. `orphansRemoved` > 0 in the run log means SharePoint did not report them."""
        stack = [folder_id]
        while stack:
            parent = stack.pop()
            for child_id, child in self.store.children_of(self.drive_id, parent):
                self._remove(child_id, child, counters)
                self.store.delete_items(self.drive_id, [child_id])
                self.ctx.bump("orphansRemoved")
                self._probe("orphansRemoved")
                if child.get("isFolder"):
                    stack.append(child_id)

    def _finish_full(self) -> None:
        """Mark-and-sweep after a full enumeration: anything not seen in this generation is gone."""
        d = self.drive
        generation = int(d["generation"])
        d["counters"] = d.pop("building", None) or empty_counters()
        if generation == 1:
            return  # first baseline: nothing older to sweep
        stale, current_flagged = [], set()
        for item_id, record in self.store.iter_items(self.drive_id):
            if int(record.get("generation") or 0) < generation:
                stale.append((item_id, record))
            elif record.get("flagged"):
                current_flagged.add(item_id)
        for item_id, record in stale:
            key = hash_key(record)
            if key:
                self.store.delete_hash(key, f"{self.drive_id}_{item_id}")
        self.store.delete_items(self.drive_id, [i for i, _ in stale])
        stale_ids = {i for i, _ in stale}
        for _, item_id, finding in list(self.store.iter_findings(self.drive_id)):
            # Duplicate and VersionHeavy come from the daily refresh, not from ingest: keep them while the file exists.
            keep_refreshed = {"Duplicate", "VersionHeavy"} & set(finding.get("types") or []) and item_id not in stale_ids
            if item_id not in current_flagged and not keep_refreshed:
                self.store.delete_finding(self.drive_id, item_id)
        before = d.get("before") or {}
        after = d["counters"]
        if d["status"] == RESYNC:
            self.ctx.note(
                f"Library {self.drive_id} resynced ({d.get('resyncReason')}): files {before.get('files', 0)} → {after['files']}, "
                f"swept {len(stale)} items no longer present"
            )
        self.ctx.bump("swept", len(stale))

    def _event(self, kind: str, item_id: str, name: str | None, url: str | None, record: dict) -> None:
        self.ctx.add_file_event({
            "RunId": self.ctx.run_id,
            "EventId": event_id(self.drive_id, item_id, record.get("eTag"), kind),
            "EventType": kind,
            "SiteId": self.site_id,
            "DriveId": self.drive_id,
            "ItemId": item_id,
            "FileName": name,
            "WebUrl": url,
            "Extension": record.get("ext"),
            "Category": record.get("category"),
            "SizeBytes": int(record.get("size") or 0),
            "IsLarge": bool(record.get("isLarge")),
        })
