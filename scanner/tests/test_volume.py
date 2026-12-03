"""Many flagged files must not make a run hold every row in memory at once (audit lead
scanner-flagged-file-volume-unbounded-run-buffers): rows go out in batches, the findings snapshot is produced one
row at a time, and file events are sent during the run instead of piling up until its end."""

from spm import checks, context
from spm.context import RunContext
from spm.emit import EMIT_BATCH, Emitter, MemorySink
from spm.state import InMemoryStateStore

from .conftest import NOW


class CountingSink:
    def __init__(self):
        self.sends: list[int] = []

    def send(self, table, rows):
        self.sends.append(len(rows))


def test_emit_sends_rows_in_batches_and_never_holds_more_than_one_batch():
    sink, pulled = CountingSink(), []

    def records():
        for n in range(2 * EMIT_BATCH + 1):
            pulled.append((n, len(sink.sends)))   # how many batches were already sent when this record was read
            yield {"ItemId": str(n)}

    assert Emitter(sink).emit("SPM_Findings_CL", records(), NOW) == 2 * EMIT_BATCH + 1
    assert sink.sends == [EMIT_BATCH, EMIT_BATCH, 1]
    assert pulled[EMIT_BATCH] == (EMIT_BATCH, 1)  # the first batch had gone out before the next record was read


def test_emit_without_file_names_still_drops_them_in_every_batch():
    sink = MemorySink()
    rows = [{"ItemId": str(n), "FileName": "a.zip", "WebUrl": "https://contoso.sharepoint.com/a.zip"} for n in range(EMIT_BATCH + 2)]
    assert Emitter(sink, file_names=False).emit("SPM_Findings_CL", rows, NOW) == EMIT_BATCH + 2
    assert all("FileName" not in r and "WebUrl" not in r for r in sink.rows["SPM_Findings_CL"])


def test_emit_of_nothing_sends_nothing():
    sink = CountingSink()
    assert Emitter(sink).emit("SPM_Findings_CL", [], NOW) == 0
    assert sink.sends == []


def test_findings_rows_are_produced_one_at_a_time():
    store = InMemoryStateStore()
    for n in range(3):
        store.upsert_finding("b!d1", f"i{n}", {"siteId": "s1", "name": f"f{n}.zip", "types": ["Category"], "category": "archive"})
    rows = checks.findings_rows(store, NOW)
    assert iter(rows) is rows                     # a generator, not a list of every finding in the tenant
    assert [r["ItemId"] for r in rows] == ["i0", "i1", "i2"]


def _ctx(sink=None):
    ctx = RunContext(run_id="r", run_type="Hourly", now=NOW, deadline=1e9)
    ctx.event_sink = sink
    return ctx


def test_file_events_are_sent_during_the_run_once_the_buffer_is_full(monkeypatch):
    monkeypatch.setattr(context, "FILE_EVENT_BUFFER", 3)
    sent: list[list[dict]] = []
    ctx = _ctx(sent.append)
    for n in range(7):
        ctx.add_file_event({"ItemId": str(n)})
    assert [[e["ItemId"] for e in batch] for batch in sent] == [["0", "1", "2"], ["3", "4", "5"]]
    assert [e["ItemId"] for e in ctx.file_events] == ["6"]   # the rest goes out at the end of the run


def test_file_events_stay_in_the_run_when_nothing_sends_them(monkeypatch):
    monkeypatch.setattr(context, "FILE_EVENT_BUFFER", 3)
    ctx = _ctx()
    for n in range(7):
        ctx.add_file_event({"ItemId": str(n)})
    assert len(ctx.file_events) == 7


def test_a_failed_send_keeps_the_events_for_the_end_of_the_run(monkeypatch):
    monkeypatch.setattr(context, "FILE_EVENT_BUFFER", 2)
    calls = []

    def failing(rows):
        calls.append(len(rows))
        raise RuntimeError("Logs ingestion failed for SPM_FileEvents_CL")

    ctx = _ctx(failing)
    for n in range(5):
        ctx.add_file_event({"ItemId": str(n)})    # must not raise: a library scan would be marked failed for it
    assert calls == [2]                            # tried once, then left to the end of the run
    assert [e["ItemId"] for e in ctx.file_events] == ["0", "1", "2", "3", "4"]
    assert any("file events" in note for note in ctx.notes)
