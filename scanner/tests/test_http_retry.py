import pytest

from spm.http import APP, AccessDenied, BudgetExceeded, GoneError, HttpError, NotFoundError

from .conftest import json_response

URL = "https://graph.microsoft.com/v1.0/sites/getAllSites"


def scripted(*responses):
    calls = []

    def handler(request):
        calls.append(request)
        return responses[min(len(calls), len(responses)) - 1]

    return handler, calls


def test_honours_retry_after_on_429(make_client, clock):
    handler, calls = scripted(json_response({}, 429, {"Retry-After": "7"}), json_response({"value": [1]}))
    client = make_client(handler)
    assert client.get(URL) == {"value": [1]}
    assert 7.0 in clock.slept
    assert client.stats.throttled == 1 and client.stats.requests == 2


def test_backs_off_on_503_without_header(make_client, clock):
    handler, _ = scripted(json_response({}, 503), json_response({}, 503), json_response({"ok": True}))
    client = make_client(handler)
    assert client.get(URL) == {"ok": True}
    waits = [s for s in clock.slept if s > 0.5]
    assert len(waits) == 2 and waits[1] > waits[0]


def test_gives_up_after_max_attempts(make_client):
    handler, calls = scripted(json_response({}, 503))
    client = make_client(handler)
    with pytest.raises(HttpError):
        client.get(URL)
    assert len(calls) == 6


def test_410_raises_gone_with_location(make_client):
    fresh = "https://graph.microsoft.com/v1.0/drives/b!a/root/delta?token=fresh"
    handler, _ = scripted(json_response({}, 410, {"Location": fresh}))
    with pytest.raises(GoneError) as error:
        make_client(handler).get("https://graph.microsoft.com/v1.0/drives/b!a/root/delta?token=old")
    assert error.value.location == fresh


@pytest.mark.parametrize("status,exc", [(404, NotFoundError), (403, AccessDenied), (401, AccessDenied), (400, HttpError)])
def test_errors_are_typed(make_client, status, exc):
    handler, _ = scripted(json_response({"error": {}}, status))
    with pytest.raises(exc):
        make_client(handler).get(URL)


def test_retry_after_beyond_budget_stops_the_run(make_client, clock):
    handler, _ = scripted(json_response({}, 429, {"Retry-After": "300"}))
    client = make_client(handler)
    client.deadline = clock.now + 60
    with pytest.raises(BudgetExceeded):
        client.get(URL)


def test_headers_identify_the_app_and_use_the_right_audience(make_client):
    seen = []

    def handler(request):
        seen.append(request)
        return json_response({})

    client = make_client(handler)
    client.get(URL)
    client.get("https://contoso.sharepoint.com/sites/x/_api/web")
    assert all(r.headers["User-Agent"] == APP for r in seen)  # no organisation given
    assert seen[1].headers["Accept"].startswith("application/json;odata=nometadata")
    assert client._tokens.scopes == ["https://graph.microsoft.com/.default", "https://contoso.sharepoint.com/.default"]


def test_rate_limiter_paces_and_never_deadlocks(clock):
    from spm.http import RateLimiter

    limiter = RateLimiter(60, clock=clock, sleep=clock.sleep)   # 1 RU per second, bucket of 5
    for _ in range(5):
        limiter.acquire(1)
    assert clock.slept == []
    limiter.acquire(1)
    assert clock.slept and clock.slept[-1] == pytest.approx(1.0)
    limiter.acquire(20)                                           # dearer than the bucket: waits, then proceeds
    limiter.penalize()
    start = clock.now
    limiter.acquire(5)
    assert clock.now - start == pytest.approx(10.0)              # half rate after a 429


def test_batch_retries_inner_throttling(make_client):
    replies = [
        json_response({"responses": [{"id": "0", "status": 200, "body": {"a": 1}}, {"id": "1", "status": 429, "headers": {"Retry-After": "1"}}]}),
        json_response({"responses": [{"id": "0", "status": 200, "body": {"b": 2}}]}),
    ]
    handler, calls = scripted(*replies)
    client = make_client(handler)
    a, b = (f"/sites/contoso.sharepoint.com,{n}0000000-0000-0000-0000-000000000000,1/drive" for n in (1, 2))
    out = client.batch_get([a, b])
    assert out == {a: {"a": 1}, b: {"b": 2}}
    assert len(calls) == 2 and client.stats.throttled == 1
