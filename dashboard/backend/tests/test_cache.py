import threading

import pytest

from spmdash.app import _cache_from, create_app
from spmdash.cache import Busy, Cache
from spmdash.queries import Queries

from test_app import SITE, TENANT, FakeLogs, principal


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_an_answer_is_built_once_and_then_served_from_memory():
    calls = []
    cache = Cache()
    assert cache.get(("sites",), lambda: calls.append(1) or ["a"]) == ["a"]
    assert cache.get(("sites",), lambda: calls.append(1) or ["b"]) == ["a"]
    assert len(calls) == 1


def test_refresh_rebuilds_and_a_failed_rebuild_keeps_the_last_answer():
    cache = Cache()
    answers = iter([["old"], ["new"]])
    cache.get(("sites",), lambda: next(answers))
    cache.refresh()
    assert cache.get(("sites",), lambda: ["unused"]) == ["new"]

    def boom():
        raise RuntimeError("Log Analytics down")
    cache._computes[("sites",)] = boom
    cache.refresh()
    assert cache.get(("sites",), lambda: ["unused"]) == ["new"]


def test_an_answer_too_old_is_built_again_while_the_request_waits():
    clock = Clock()
    cache = Cache(max_age=3600, clock=clock)
    cache.get(("sites",), lambda: ["old"])
    clock.now = 3601
    assert cache.get(("sites",), lambda: ["fresh"]) == ["fresh"]


def test_answers_nobody_asked_for_in_an_hour_are_dropped_not_rebuilt():
    clock = Clock()
    cache = Cache(max_age=3600, clock=clock)
    rebuilt = []
    cache.get(("findings", 7), lambda: rebuilt.append("page 7") or [])
    clock.now = 4000
    cache.refresh()
    assert rebuilt == ["page 7"]  # only the first build
    assert ("findings", 7) not in cache._entries


def test_two_requests_for_the_same_new_answer_build_it_once():
    started, release, calls = threading.Event(), threading.Event(), []

    def slow():
        calls.append(1)
        started.set()
        release.wait(5)
        return ["x"]

    cache = Cache()
    results = []
    first = threading.Thread(target=lambda: results.append(cache.get(("snap",), slow)))
    first.start()
    started.wait(5)
    second = threading.Thread(target=lambda: results.append(cache.get(("snap",), slow)))
    second.start()
    release.set()
    first.join(5)
    second.join(5)
    assert results == [["x"], ["x"]] and len(calls) == 1


def test_a_request_waiting_for_someone_elses_build_gives_up_after_a_while():
    started, release = threading.Event(), threading.Event()

    def slow():
        started.set()
        release.wait(5)
        return ["x"]

    cache = Cache(wait=0.05)
    first = threading.Thread(target=lambda: cache.get(("snap",), slow))
    first.start()
    started.wait(5)
    with pytest.raises(Busy):                                    # not held for as long as the build takes
        cache.get(("snap",), slow)
    release.set()
    first.join(5)
    assert cache.get(("snap",), lambda: ["unused"]) == ["x"]     # the build went on and the next request gets it


def test_a_request_that_gave_up_waiting_is_told_to_come_back():
    class BusyCache:
        def get(self, key, compute):
            raise Busy("still building")

    app = create_app(Queries(FakeLogs(), "ws"), {"SPM_TENANT_ID": TENANT}, cache=BusyCache()).test_client()
    r = app.get("/api/sites", headers={"X-MS-CLIENT-PRINCIPAL": principal()})
    assert r.status_code == 503 and "still building" not in r.get_data(as_text=True)


def test_a_site_page_is_kept_once_whatever_the_case_of_its_id():
    logs = FakeLogs({"SPM_Sites_CL": [{"SiteId": SITE}]})
    app = create_app(Queries(logs, "ws"), {"SPM_TENANT_ID": TENANT}, cache=Cache()).test_client()
    h = {"X-MS-CLIENT-PRINCIPAL": principal()}
    assert app.get(f"/api/sites/{SITE}", headers=h).status_code == 200
    asked = len(logs.queries)
    assert app.get(f"/api/sites/{SITE.upper()}", headers=h).status_code == 200
    assert len(logs.queries) == asked                            # one answer, not one for each way of writing the id


def test_the_api_serves_kept_answers_and_still_checks_the_role():
    logs = FakeLogs({"SPM_RunLog_CL": [{"RunId": "r1"}]})
    app = create_app(Queries(logs, "ws"), {"SPM_TENANT_ID": TENANT}, cache=Cache()).test_client()
    h = {"X-MS-CLIENT-PRINCIPAL": principal()}
    assert app.get("/api/runs", headers=h).json == [{"RunId": "r1"}]
    asked = len(logs.queries)
    assert app.get("/api/runs", headers=h).json == [{"RunId": "r1"}]
    assert len(logs.queries) == asked  # from memory
    assert app.get("/api/runs").status_code == 401  # the cache never skips sign-in
    assert app.get("/api/runs", headers={"X-MS-CLIENT-PRINCIPAL": principal(roles=())}).status_code == 403


def test_the_warm_up_keys_match_the_routes_keys():
    logs = FakeLogs()
    cache = _cache_from({"SPM_CACHE_SECONDS": "600"}, Queries(logs, "ws"))
    try:
        for _ in range(100):
            if ("changes", ("d30",), ()) in cache._entries:
                break
            threading.Event().wait(0.05)
        app = create_app(Queries(logs, "ws"), {"SPM_TENANT_ID": TENANT}, cache=cache).test_client()
        asked = len(logs.queries)
        app.get("/api/changes?window=d30", headers={"X-MS-CLIENT-PRINCIPAL": principal()})
        app.get("/api/sites", headers={"X-MS-CLIENT-PRINCIPAL": principal()})
        assert len(logs.queries) == asked  # both built at startup
    finally:
        cache.stop()


def test_cache_seconds_zero_turns_it_off():
    from spmdash.app import NoCache
    assert isinstance(_cache_from({"SPM_CACHE_SECONDS": "0"}, Queries(FakeLogs(), "ws")), NoCache)
