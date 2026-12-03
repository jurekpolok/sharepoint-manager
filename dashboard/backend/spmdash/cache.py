"""Answers kept in memory and refreshed in the background, so a page loads in about a second.

The scanner writes once an hour, and the findings snapshot takes up to a minute to build (file names are read per
library from the findings table). So every answer is kept, and a background thread rebuilds each one every
`interval` seconds. A request never waits for a rebuild, only for the first build of an answer nobody has asked
for yet. The front page's answers are built at startup.

Every reader gets the same answers: nothing here depends on who is signed in (the role is checked before the
cache is asked). The cache lives in one process: run gunicorn with one worker and several threads."""

import logging
import threading
import time

log = logging.getLogger("spmdash")


class Busy(RuntimeError):
    """An answer another request is still building. The request gives its thread back instead of waiting on."""


class Cache:
    def __init__(self, interval: float = 600, max_age: float = 3600, max_keys: int = 256, wait: float = 90,
                 clock=time.monotonic):
        self._interval = interval  # how often each answer is rebuilt
        self._max_age = max_age  # older than this (rebuilds failing): build again while the request waits
        self._max_keys = max_keys
        self._wait = wait  # how long a request waits for another request's build: there are only a few threads
        self._clock = clock
        self._lock = threading.Lock()
        self._entries = {}  # key -> (built at, value)
        self._computes = {}  # key -> function that builds the answer
        self._building = {}  # key -> Event, while a first build runs
        self._used = {}  # key -> last asked for; answers unused for max_age are dropped, not rebuilt
        self._warm = set()  # keys always kept: the front page's
        self._stop = threading.Event()

    def get(self, key, compute):
        with self._lock:
            self._used[key] = self._clock()
            entry = self._entries.get(key)
            if entry and self._clock() - entry[0] < self._max_age:
                return entry[1]
            waiting = self._building.get(key)
            if waiting is None:
                waiting = self._building[key] = threading.Event()
                builder = True
            else:
                builder = False
        if not builder:  # another request is building the same answer: wait for it
            if not waiting.wait(self._wait):
                raise Busy(f"{key[0]} is still being built")
            with self._lock:
                entry = self._entries.get(key)
            if entry:
                return entry[1]
            return self.get(key, compute)  # that build failed: try once more ourselves
        try:
            value = compute()
            self._store(key, compute, value)
            return value
        finally:
            with self._lock:
                self._building.pop(key, None)
            waiting.set()

    def refresh(self) -> None:
        """Rebuild every answer once. A failed rebuild keeps the previous answer."""
        with self._lock:
            now = self._clock()
            for key in [k for k in self._computes if k not in self._warm and now - self._used.get(k, 0) > self._max_age]:
                self._forget(key)
            jobs = list(self._computes.items())
        for key, compute in jobs:
            if self._stop.is_set():
                return
            try:
                self._store(key, compute, compute())
            except Exception:  # noqa: BLE001 - keep serving the last good answer
                log.exception("background refresh failed for %s", key[0])

    def start(self, warm: list) -> threading.Thread:
        """Build `warm` [(key, compute)] now, then rebuild everything every interval, in a daemon thread."""

        self._warm.update(key for key, _ in warm)

        def run():
            for key, compute in warm:
                try:
                    self.get(key, compute)
                except Exception:  # noqa: BLE001 - the first request will try again
                    log.exception("warm-up failed for %s", key[0])
            while not self._stop.wait(self._interval):
                self.refresh()

        thread = threading.Thread(target=run, name="spm-cache", daemon=True)
        thread.start()
        return thread

    def stop(self) -> None:
        self._stop.set()

    def _store(self, key, compute, value) -> None:
        with self._lock:
            self._entries[key] = (self._clock(), value)
            self._computes[key] = compute
            while len(self._entries) > self._max_keys:  # the answer asked for longest ago goes first
                candidates = [k for k in self._entries if k not in self._warm] or list(self._entries)
                self._forget(min(candidates, key=lambda k: self._used.get(k, 0)))

    def _forget(self, key) -> None:  # with the lock held
        self._entries.pop(key, None)
        self._computes.pop(key, None)
        self._used.pop(key, None)
