"""The delta engine: baseline, checkpoints, incremental changes, resync with mark-and-sweep, deletes, GDPR."""

from __future__ import annotations

import itertools

import pytest

from spm.config import MIB
from spm.context import RunContext
from spm.delta import BASELINE, GONE, READY, RESYNC, DriveScanner
from spm.http import GoneError, HttpError, NotFoundError
from spm.state import InMemoryStateStore

from .conftest import NOW
from .fakes import BIG_VIDEO, DRIVE, SITE, FakeGraph, deleted, file_item, folder_item, page, root_item


def new_ctx(time_left: float = 1e9) -> RunContext:
    return RunContext(run_id="run1", run_type="Hourly", now=NOW, deadline=time_left, clock=lambda: 0.0)


def scan(store, graph, settings, ctx=None, drive=None):
    drive = drive or store.get_drive(DRIVE) or {"driveId": DRIVE, "siteId": SITE, "status": "new"}
    ctx = ctx or new_ctx()
    result = DriveScanner(drive, graph, store, settings, ctx).run()
    return result, store.get_drive(DRIVE), ctx


@pytest.fixture
def store():
    return InMemoryStateStore()


def baseline(store, settings):
    graph = FakeGraph({
        f"start:{DRIVE}": page([root_item(), folder_item("f1", "Raw"), file_item("v1", "Concert.mov", BIG_VIDEO, parent="f1", hash_seed=7)],
                               next_link="next:1"),
        "next:1": page([file_item("d1", "Budget.xlsx", 2 * MIB), file_item("v2", "Copy of Concert.mov", BIG_VIDEO, hash_seed=7)],
                       delta_link="delta:1"),
    })
    return scan(store, graph, settings)


def test_baseline_builds_index_counters_and_findings(store, settings):
    result, drive, ctx = baseline(store, settings)
    assert result == "done" and drive["status"] == READY and drive["cursor"] == "delta:1"
    counters = drive["counters"]
    assert counters["files"] == 3 and counters["folders"] == 1
    assert counters["bytes"] == 2 * BIG_VIDEO + 2 * MIB
    assert counters["categories"]["video"] == [2, 2 * BIG_VIDEO]
    assert counters["large"] == [2, 2 * BIG_VIDEO]
    assert set(store.findings[DRIVE]) == {"v1", "v2"}
    assert store.findings[DRIVE]["v1"]["types"] == ["Category", "LargeFile"]
    # duplicates: same hash and size in two places
    groups = list(store.iter_hash_groups())
    assert len(groups) == 1 and len(groups[0][1]) == 2
    # a baseline emits no per-file events and no change summaries
    assert ctx.file_events == [] and not ctx.changes


def test_item_index_never_stores_names(store, settings):
    baseline(store, settings)
    for record in store.items[DRIVE].values():
        assert "name" not in record and "webUrl" not in record
    assert "d1" not in store.findings[DRIVE]  # an ordinary spreadsheet is not a finding


def test_pause_saves_the_cursor_and_resumes(store, settings):
    graph = FakeGraph({
        f"start:{DRIVE}": page([file_item("a", "a.docx", 1)], next_link="next:1"),
        "next:1": page([file_item("b", "b.docx", 1)], delta_link="delta:1"),
    })
    ticks = itertools.chain([0.0], itertools.repeat(100.0))  # out of time after the first page
    ctx = RunContext(run_id="r", run_type="Hourly", now=NOW, deadline=50.0, clock=lambda: next(ticks), margin_seconds=10)
    result, drive, _ = scan(store, graph, settings, ctx)
    assert result == "paused" and drive["status"] == BASELINE and drive["cursor"] == "next:1" and drive["pausedAt"]

    result, drive, ctx2 = scan(store, graph, settings)
    assert result == "done" and drive["counters"]["files"] == 2 and "pausedAt" not in drive
    assert ctx2.stats["resumeOk"] == 1


def test_incremental_changes_events_and_counters(store, settings):
    baseline(store, settings)
    graph = FakeGraph({"delta:1": page([
        file_item("d1", "Budget.xlsx", 5 * MIB, etag="e2"),           # modified, not flagged
        file_item("n1", "Setup.exe", 10 * MIB),                       # new, flagged (executable)
        deleted("v2"),                                                # delete arrives without name or size
    ], delta_link="delta:2")})
    result, drive, ctx = scan(store, graph, settings)
    assert result == "done" and drive["cursor"] == "delta:2"
    c = drive["counters"]
    assert c["files"] == 3 and c["bytes"] == BIG_VIDEO + 5 * MIB + 10 * MIB
    assert c["categories"]["video"] == [1, BIG_VIDEO]

    changes = {k[2]: v for k, v in ctx.changes.items()}
    assert changes["other"][2:4] == [1, 3 * MIB]          # modified, net +3 MB
    assert changes["executable"][0:2] == [1, 10 * MIB]   # created
    assert changes["video"][4:6] == [1, BIG_VIDEO]       # deleted, size from the index

    events = {(e["EventType"], e["ItemId"]): e for e in ctx.file_events}
    assert set(events) == {("Created", "n1"), ("Deleted", "v2")}
    assert events[("Deleted", "v2")]["FileName"] == "Copy of Concert.mov"
    assert "v2" not in store.findings[DRIVE] and "v2" not in store.items[DRIVE]
    assert [len(m) for _, m in store.iter_hash_groups()] == [1]  # the duplicate pair is now a single file


def test_last_occurrence_in_a_page_wins(store, settings):
    graph = FakeGraph({f"start:{DRIVE}": page([file_item("a", "a.docx", 1), file_item("a", "a.docx", 9)], delta_link="d")})
    _, drive, _ = scan(store, graph, settings)
    assert drive["counters"]["bytes"] == 9 and store.items[DRIVE]["a"]["size"] == 9


def test_reprocessing_a_page_does_not_double_count(store, settings):
    baseline(store, settings)
    changes = page([file_item("n1", "Setup.exe", 10 * MIB)], delta_link="delta:2")
    graph = FakeGraph({"delta:1": changes, "delta:2": changes})
    scan(store, graph, settings)
    _, drive, _ = scan(store, graph, settings)  # the same change delivered again (crash before the cursor was saved)
    assert drive["counters"]["files"] == 4


def test_expired_token_resyncs_and_sweeps(store, settings):
    baseline(store, settings)
    graph = FakeGraph({
        "delta:1": GoneError("delta:1", "fresh:1"),
        "fresh:1": page([file_item("v1", "Concert.mov", BIG_VIDEO, parent="f1", hash_seed=7), folder_item("f1", "Raw")],
                        delta_link="delta:9"),
    })
    result, drive, ctx = scan(store, graph, settings)
    assert result == "done" and drive["status"] == READY and drive["generation"] == 2 and drive["cursor"] == "delta:9"
    assert set(store.items[DRIVE]) == {"v1", "f1"}            # d1 and v2 were not seen again: swept
    assert set(store.findings[DRIVE]) == {"v1"}
    assert [len(m) for _, m in store.iter_hash_groups()] == [1]
    assert drive["counters"]["files"] == 1 and drive["counters"]["bytes"] == BIG_VIDEO
    assert ctx.stats["resyncs"] == 1 and any("resynced" in n for n in ctx.notes)
    # the finding keeps its original first-seen date across the resync
    assert store.findings[DRIVE]["v1"]["firstSeen"] == NOW.isoformat()


def test_reports_keep_the_last_complete_counters_during_a_resync(store, settings):
    baseline(store, settings)
    before = store.get_drive(DRIVE)["counters"]
    graph = FakeGraph({"delta:1": GoneError("delta:1", "fresh:1"),
                       "fresh:1": page([file_item("v1", "Concert.mov", BIG_VIDEO, hash_seed=7)], next_link="fresh:2")})
    ticks = itertools.chain([0.0, 0.0], itertools.repeat(100.0))
    ctx = RunContext(run_id="r", run_type="Hourly", now=NOW, deadline=50.0, clock=lambda: next(ticks), margin_seconds=10)
    result, drive, _ = scan(store, graph, settings, ctx)
    assert result == "paused" and drive["status"] == RESYNC
    assert drive["counters"] == before and drive["building"]["files"] == 1


def test_a_file_deleted_during_a_full_enumeration_leaves_no_finding(store, settings):
    baseline(store, settings)
    graph = FakeGraph({"delta:1": GoneError("delta:1", "fresh:1"),
                       "fresh:1": page([deleted("v2"), file_item("v1", "Concert.mov", BIG_VIDEO, parent="f1", hash_seed=7)], delta_link="d9")})
    scan(store, graph, settings)
    assert "v2" not in store.findings[DRIVE] and "v2" not in store.items[DRIVE]
    assert all("v2" not in m for _, members in store.iter_hash_groups() for m, _ in members)


def test_a_deleted_file_loses_the_finding_the_daily_refresh_gave_it(store, settings):
    graph = FakeGraph({f"start:{DRIVE}": page([root_item(), file_item("p", "Deck.pptx", 60 * MIB, hash_seed=3)], delta_link="delta:1"),
                       "delta:1": page([deleted("p")], delta_link="delta:2")})
    scan(store, graph, settings)                                             # not flagged at ingest
    store.upsert_finding(DRIVE, "p", {"siteId": SITE, "types": ["VersionHeavy"], "versionCount": 9, "versionBytes": 3 * 1024 * MIB})
    scan(store, graph, settings)
    assert store.get_finding(DRIVE, "p") is None


def test_folder_delete_cascades_to_unreported_children(store, settings):
    baseline(store, settings)
    graph = FakeGraph({"delta:1": page([deleted("f1")], delta_link="delta:2")})
    _, drive, ctx = scan(store, graph, settings)
    assert "v1" not in store.items[DRIVE] and "v1" not in store.findings[DRIVE]
    assert ctx.stats["orphansRemoved"] == 1
    assert drive["counters"]["folders"] == 0 and drive["counters"]["files"] == 2


def test_deleted_library_is_marked_gone(store, settings):
    baseline(store, settings)
    _, drive, _ = scan(store, FakeGraph({"delta:1": NotFoundError(404, "delta:1")}), settings)
    assert drive["status"] == GONE and not store.findings[DRIVE]


def test_errors_are_counted_and_the_cursor_is_kept(store, settings):
    baseline(store, settings)
    result, drive, ctx = scan(store, FakeGraph({"delta:1": HttpError(500, "delta:1")}), settings)
    assert result == "failed" and drive["failures"] == 1 and drive["cursor"] == "delta:1"
    assert ctx.notes


def test_resume_after_expiry_is_reported_for_the_pilot(store, settings):
    graph = FakeGraph({f"start:{DRIVE}": page([file_item("a", "a.docx", 1)], next_link="next:1"),
                       "next:1": GoneError("next:1", None), })
    ticks = itertools.chain([0.0], itertools.repeat(100.0))
    ctx = RunContext(run_id="r", run_type="Hourly", now=NOW, deadline=50.0, clock=lambda: next(ticks), margin_seconds=10)
    scan(store, graph, settings, ctx)
    graph.script[f"start:{DRIVE}"] = page([file_item("a", "a.docx", 1)], delta_link="d")
    result, drive, ctx2 = scan(store, graph, settings)
    assert result == "done" and drive["status"] == READY and ctx2.stats["resumeExpired"] == 1
    assert drive["status"] != RESYNC


def test_every_file_is_counted_by_type_and_extension_and_deletes_are_taken_off(store, settings):
    baseline(store, settings)
    c = store.get_drive(DRIVE)["counters"]
    assert c["types"] == {"video": [2, 2 * BIG_VIDEO], "spreadsheets": [1, 2 * MIB]}
    assert c["extensions"] == {"mov": [2, 2 * BIG_VIDEO], "xlsx": [1, 2 * MIB]}
    graph = FakeGraph({"delta:1": page([deleted("v1"), deleted("v2"), file_item("n1", "notes.weird", 1 * MIB)], delta_link="delta:2")})
    _, drive, _ = scan(store, graph, settings)
    c = drive["counters"]
    assert c["types"] == {"spreadsheets": [1, 2 * MIB], "other": [1, 1 * MIB]}  # the emptied video entry is dropped
    assert c["extensions"] == {"xlsx": [1, 2 * MIB], "other": [1, 1 * MIB]}     # unlisted extensions stay "other"


def test_counters_from_before_file_types_are_never_partly_counted(store, settings):
    baseline(store, settings)
    drive = store.get_drive(DRIVE)
    for key in ("types", "extensions"):
        drive["counters"].pop(key)
    store.put_drive(drive)
    graph = FakeGraph({"delta:1": page([file_item("n1", "Report.pdf", 1 * MIB)], delta_link="delta:2")})
    _, drive, _ = scan(store, graph, settings)
    assert "types" not in drive["counters"] and drive["counters"]["files"] == 4
