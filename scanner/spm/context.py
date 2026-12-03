"""Everything one run collects: the time budget, change summaries, flagged-file events, counters and notes."""

from __future__ import annotations

import hashlib
import threading
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

# File events waiting to be sent. At this many, the run sends them instead of holding every event until its end.
FILE_EVENT_BUFFER = 2000

CHANGE_FIELDS = ("CreatedCount", "CreatedBytes", "ModifiedCount", "ModifiedNetBytes", "DeletedCount", "DeletedBytes")


@dataclass
class RunContext:
    run_id: str
    run_type: str
    now: datetime
    deadline: float
    clock: Callable[[], float] = time.monotonic
    margin_seconds: float = 30.0
    changes: dict[tuple[str, str, str], list[int]] = field(default_factory=lambda: defaultdict(lambda: [0] * 6))
    file_events: list[dict] = field(default_factory=list)
    stats: Counter = field(default_factory=Counter)
    notes: list[str] = field(default_factory=list)
    max_page_size: int = 0
    archive_inventory: dict[str, str] | None = None
    archive_inventory_captured_at: datetime | None = None
    # Sends a batch of file events during the run (the scanner sets it). None: every event waits for the run's end.
    event_sink: Callable[[list[dict]], object] | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def time_left(self) -> float:
        return self.deadline - self.clock()

    def out_of_time(self) -> bool:
        return self.time_left() < self.margin_seconds

    def bump(self, name: str, amount: int = 1) -> None:
        with self._lock:
            self.stats[name] += amount

    def note(self, text: str) -> None:
        with self._lock:
            if len(self.notes) < 50:
                self.notes.append(text[:300])

    def observe_page(self, size: int) -> None:
        with self._lock:
            self.max_page_size = max(self.max_page_size, size)

    def add_change(self, site_id: str, drive_id: str, category: str, kind: str, size: int) -> None:
        with self._lock:
            row = self.changes[(site_id, drive_id, category)]
            if kind == "created":
                row[0] += 1
                row[1] += size
            elif kind == "modified":
                row[2] += 1
                row[3] += size  # net bytes, may be negative
            elif kind == "deleted":
                row[4] += 1
                row[5] += size

    def add_file_event(self, event: dict) -> None:
        with self._lock:
            self.file_events.append(event)
            if self.event_sink is None or len(self.file_events) < FILE_EVENT_BUFFER:
                return
            batch, self.file_events = self.file_events, []
        try:
            self.event_sink(batch)
        except Exception as error:  # noqa: BLE001: the library being scanned must not fail for a send
            # Keep the events and stop sending during this run: the end of the run sends them all, and fails
            # the run if that doesn't work either.
            with self._lock:
                self.file_events = batch + self.file_events
                self.event_sink = None
            self.note(f"Sending file events during the run failed ({type(error).__name__}); they go out at its end")


def event_id(*parts: object) -> str:
    """Deterministic, so a page processed twice after a crash produces the same id (de-duplicated in KQL)."""
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:32]
