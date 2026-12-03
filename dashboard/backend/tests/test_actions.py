import base64
import json
from urllib.parse import parse_qs, urlparse

import pytest

from spmdash import actions
from spmdash.app import create_app
from spmdash.queries import Queries

from test_app import TENANT, FakeLogs

CLIENT = "33333333-3333-3333-3333-333333333333"
OID = "44444444-4444-4444-4444-444444444444"
DRIVE = "b!AbCdEfGhIjKlMnOpQrStUv-wxyz_0123456789"
ITEM1, ITEM2, ITEM3 = "01ABCDEFGHIJKLMNOPQRSTUVWXYZ0001", "01ABCDEFGHIJKLMNOPQRSTUVWXYZ0002", "01ABCDEFGHIJKLMNOPQRSTUVWXYZ0003"


def principal(oid=OID, roles=("SPM.Operator",)):
    claims = [{"typ": "roles", "val": r} for r in roles] + [
        {"typ": "name", "val": "Ada"}, {"typ": "preferred_username", "val": "ada@contoso.com"},
        {"typ": "http://schemas.microsoft.com/identity/claims/tenantid", "val": TENANT},
        {"typ": "http://schemas.microsoft.com/identity/claims/objectidentifier", "val": oid}]
    return base64.b64encode(json.dumps({"claims": claims, "name_typ": "name", "role_typ": "roles"}).encode()).decode()


def jwt(claims):
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
    return f"{enc({'alg': 'RS256'})}.{enc(claims)}.sig"


class Findings:
    def __init__(self, rows):
        self.rows = rows

    def record(self, d, i):
        return self.rows.get((d, i))


class Transport:
    def __init__(self, statuses=None, claims=None, token_answer=None):
        self.statuses = statuses or {}
        self.claims = claims
        self.token_answer = token_answer
        self.forms, self.deletes = [], []

    def token(self, url, form):
        self.forms.append((url, form))
        if self.token_answer is not None:
            return self.token_answer
        return {"access_token": "write-token", "id_token": jwt(self.claims)}

    def delete(self, url, token, etag):
        self.deletes.append((url, token, etag))
        return self.statuses.get(url.rsplit("/", 1)[1], 204)


class Log:
    def __init__(self, fail=False):
        self.batches, self.fail = [], fail

    def __call__(self, rows):
        if self.fail:
            raise RuntimeError("ingestion down")
        self.batches.append(rows)


def make(findings=None, transport=None, log=None, claims_extra=None):
    rows = findings if findings is not None else {
        (DRIVE, ITEM1): {"siteId": "s1", "name": "a.mov", "size": 10, "eTag": '"{1},5"'},
        (DRIVE, ITEM2): {"siteId": "s1", "name": "b.mov", "size": 20, "eTag": '"{2},1"'},
    }
    t = transport or Transport()
    log = log or Log()
    op = actions.Operator(tenant_id=TENANT, client_id=CLIENT, redirect_uri="https://spm.example.org/api/actions/callback",
                          findings=Findings(rows), transport=t, assertion=lambda: "mi-assertion", action_log=log)
    app = create_app(Queries(FakeLogs(), "ws"), {"SPM_TENANT_ID": TENANT}, operator=op).test_client()
    return app, t, log


def start(app, ids, headers=None):
    return app.post("/api/actions/recycle", json={"findingIds": ids, "returnTo": "#/duplicates"},
                    headers={"X-MS-CLIENT-PRINCIPAL": principal(), "X-SPM-Action": "1", **(headers or {})})


def claims_for(url, **over):
    q = parse_qs(urlparse(url).query)
    return {"aud": CLIENT, "tid": TENANT, "oid": OID, "nonce": q["nonce"][0], "roles": ["SPM.Operator"], **over}, q["state"][0]


def callback(app, state, oid=OID, **args):
    return app.get("/api/actions/callback", query_string={"state": state, "code": "the-code", **args},
                   headers={"X-MS-CLIENT-PRINCIPAL": principal(oid=oid)})


def result(app, location):
    action = parse_qs(urlparse(location).query)["action"][0].split("#")[0]
    return app.get(f"/api/actions/{action}", headers={"X-MS-CLIENT-PRINCIPAL": principal()}).json


def test_the_whole_action_moves_the_files_and_logs_before_and_after():
    app, t, log = make()
    r = start(app, [f"{DRIVE}/{ITEM1}", f"{DRIVE}/{ITEM2}"])
    assert r.status_code == 200
    url = r.json["signInUrl"]
    q = parse_qs(urlparse(url).query)
    assert url.startswith(f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/authorize?")
    assert q["scope"] == ["openid profile https://graph.microsoft.com/Files.ReadWrite.All"]   # profile: oid in the ID token; no offline_access
    assert q["client_id"] == [CLIENT] and q["code_challenge_method"] == ["S256"] and q["login_hint"] == ["ada@contoso.com"]
    t.claims, state = claims_for(url)
    r = callback(app, state)
    assert r.status_code == 303 and r.headers["Location"].endswith("#/duplicates")
    form = t.forms[0][1]
    assert form["client_assertion"] == "mi-assertion" and "client_secret" not in form and form["code"] == "the-code"
    assert [d[2] for d in t.deletes] == ['"{1},5"', '"{2},1"']   # If-Match with the scan's eTag
    assert all(d[0].startswith("https://graph.microsoft.com/v1.0/drives/b!") and "permanentDelete" not in d[0] for d in t.deletes)
    assert [row["Result"] for row in log.batches[0]] == ["Requested", "Requested"]
    assert [row["Result"] for row in log.batches[1]] == ["Moved", "Moved"]
    assert all(row["ActorUpn"] == "ada@contoso.com" and row["FileName"] is None for b in log.batches for row in b)  # ids only (G6)
    # The size comes with the result: a moved file leaves the lists at once, so the page can't look it up there.
    assert result(app, r.headers["Location"])["results"] == [
        {"id": f"{DRIVE}/{ITEM1}", "ok": True, "code": "Moved", "size": 10},
        {"id": f"{DRIVE}/{ITEM2}", "ok": True, "code": "Moved", "size": 20}]


def test_each_refusal_gets_its_reason():
    t = Transport(statuses={ITEM1: 412, ITEM2: 403})
    rows = {(DRIVE, ITEM1): {"eTag": "e1"}, (DRIVE, ITEM2): {"eTag": "e2"}, (DRIVE, ITEM3): {"eTag": None}}
    app, t, _ = make(findings=rows, transport=t)
    url = start(app, [f"{DRIVE}/{i}" for i in (ITEM1, ITEM2, ITEM3, "01ABCDEFGHIJKLMNOPQRSTUVWXYZ0009")]).json["signInUrl"]
    t.claims, state = claims_for(url)
    out = result(app, callback(app, state).headers["Location"])["results"]
    assert [o["code"] for o in out] == ["Changed", "NoAccess", "NoETag", "NotFlagged"]
    assert len(t.deletes) == 2   # nothing sent without an open finding and its eTag


def test_nothing_moves_when_the_action_log_cant_be_written():
    app, t, _ = make(log=Log(fail=True))
    url = start(app, [f"{DRIVE}/{ITEM1}"]).json["signInUrl"]
    t.claims, state = claims_for(url)
    out = result(app, callback(app, state).headers["Location"])
    assert t.deletes == [] and "nothing was moved" in out["error"]


@pytest.mark.parametrize("over, words", [
    ({"roles": []}, "SPM.Operator role"),
    ({"oid": "55555555-5555-5555-5555-555555555555"}, "someone else"),
    ({"aud": "other-app"}, "didn't check out"),
    ({"nonce": "replayed"}, "didn't check out"),
])
def test_the_operator_sign_in_must_be_the_same_person_with_the_role(over, words):
    app, t, _ = make()
    url = start(app, [f"{DRIVE}/{ITEM1}"]).json["signInUrl"]
    t.claims, state = claims_for(url, **over)
    out = result(app, callback(app, state).headers["Location"])
    assert t.deletes == [] and words in out["error"]


def test_a_sign_in_error_from_entra_moves_nothing():
    app, t, _ = make()
    url = start(app, [f"{DRIVE}/{ITEM1}"]).json["signInUrl"]
    _, state = claims_for(url)
    out = result(app, callback(app, state, error="access_denied").headers["Location"])
    assert t.forms == [] and t.deletes == [] and "refused" in out["error"]


def test_an_action_runs_once_and_only_for_whoever_started_it():
    app, t, _ = make()
    url = start(app, [f"{DRIVE}/{ITEM1}"]).json["signInUrl"]
    t.claims, state = claims_for(url)
    other = callback(app, state, oid="55555555-5555-5555-5555-555555555555")
    assert t.deletes == [] and other.status_code == 303
    again = callback(app, state)                     # the state was used up by the first attempt
    assert t.deletes == [] and "expired" in result(app, again.headers["Location"])["error"]


def test_a_reader_is_refused_before_the_operator_sign_in():
    app, t, _ = make()
    reader = {"X-MS-CLIENT-PRINCIPAL": principal(roles=("SPM.Reader",))}
    r = start(app, [f"{DRIVE}/{ITEM1}"], headers=reader)
    assert r.status_code == 403 and "SPM.Operator" in r.json["error"] and "signInUrl" not in r.json
    assert start(app, [f"{DRIVE}/{ITEM1}"]).status_code == 200            # an operator gets the sign-in


def test_the_request_is_checked_before_sign_in():
    app, _, _ = make()
    assert start(app, []).status_code == 400
    assert start(app, [f"{DRIVE}/{ITEM1}"] * 1 + [f"{DRIVE}/x{n:030d}" for n in range(50)]).status_code == 400
    assert start(app, ["../../me/drive/root/x"]).status_code == 400
    assert app.post("/api/actions/recycle", json={"findingIds": [f"{DRIVE}/{ITEM1}"]},
                    headers={"X-MS-CLIENT-PRINCIPAL": principal()}).status_code == 400   # no custom header


def test_results_are_only_for_their_operator():
    app, t, _ = make()
    url = start(app, [f"{DRIVE}/{ITEM1}"]).json["signInUrl"]
    t.claims, state = claims_for(url)
    loc = callback(app, state).headers["Location"]
    action = parse_qs(urlparse(loc).query)["action"][0].split("#")[0]
    other = principal(oid="55555555-5555-5555-5555-555555555555")
    assert app.get(f"/api/actions/{action}", headers={"X-MS-CLIENT-PRINCIPAL": other}).status_code == 404


def test_actions_are_off_without_the_operator_app():
    app = create_app(Queries(FakeLogs(), "ws"), {"SPM_TENANT_ID": TENANT}).test_client()
    r = app.post("/api/actions/recycle", json={"findingIds": []}, headers={"X-MS-CLIENT-PRINCIPAL": principal(), "X-SPM-Action": "1"})
    assert r.status_code == 404
    assert app.get("/api/me", headers={"X-MS-CLIENT-PRINCIPAL": principal()}).json["actions"] is False


def test_the_transport_refuses_anything_but_a_drive_item_delete():
    t = actions.HttpTransport()
    for url in ("https://graph.microsoft.com/v1.0/drives/b!x/items/1/permanentDelete", "https://evil.example/drives/x"):
        with pytest.raises(ValueError):
            t.delete(url, "token", "etag")


class Flaky(Transport):
    """Moves the first file, then SharePoint stops answering, then the process fails outright."""

    def delete(self, url, token, etag):
        self.deletes.append((url, token, etag))
        n = len(self.deletes)
        if n == 1:
            return 204
        if n == 2:
            return 0
        raise RuntimeError("worker crashed")


def test_a_failure_halfway_still_logs_a_result_for_every_file():
    rows = {(DRIVE, i): {"eTag": "e"} for i in (ITEM1, ITEM2, ITEM3)}
    app, t, log = make(findings=rows, transport=Flaky())
    url = start(app, [f"{DRIVE}/{i}" for i in (ITEM1, ITEM2, ITEM3)]).json["signInUrl"]
    t.claims, state = claims_for(url)
    r = callback(app, state)
    assert r.status_code == 303
    assert [row["Result"] for row in log.batches[1]] == ["Moved", "NoAnswer", "NotTried"]
    assert "some may have moved" in result(app, r.headers["Location"])["error"]


def test_files_not_reached_in_time_are_not_tried():
    clock = [1000.0]

    class Slow(Transport):
        def delete(self, url, token, etag):
            clock[0] += 100
            return super().delete(url, token, etag)

    rows = {(DRIVE, i): {"eTag": "e"} for i in (ITEM1, ITEM2, ITEM3)}
    t = Slow()
    op = actions.Operator(tenant_id=TENANT, client_id=CLIENT, redirect_uri="https://x/api/actions/callback",
                          findings=Findings(rows), transport=t, assertion=lambda: "a", action_log=Log(), clock=lambda: clock[0])
    app = create_app(Queries(FakeLogs(), "ws"), {"SPM_TENANT_ID": TENANT}, operator=op).test_client()
    url = start(app, [f"{DRIVE}/{i}" for i in (ITEM1, ITEM2, ITEM3)]).json["signInUrl"]
    t.claims, state = claims_for(url)
    out = result(app, callback(app, state).headers["Location"])["results"]
    assert [o["code"] for o in out] == ["Moved", "Moved", "NotTried"] and len(t.deletes) == 2


@pytest.mark.parametrize("answer, words", [
    ({"error": "invalid_grant"}, "sign-in failed"),
    ({"access_token": "x"}, "sign-in failed"),
])
def test_a_token_answer_without_both_tokens_moves_nothing(answer, words):
    app, t, _ = make(transport=Transport(token_answer=answer))
    url = start(app, [f"{DRIVE}/{ITEM1}"]).json["signInUrl"]
    _, state = claims_for(url)
    assert t.deletes == [] and words in result(app, callback(app, state).headers["Location"])["error"]


def test_another_tenant_or_no_code_moves_nothing():
    app, t, _ = make()
    url = start(app, [f"{DRIVE}/{ITEM1}"]).json["signInUrl"]
    t.claims, state = claims_for(url, tid="99999999-9999-9999-9999-999999999999")
    assert "didn't check out" in result(app, callback(app, state).headers["Location"])["error"]
    url = start(app, [f"{DRIVE}/{ITEM1}"]).json["signInUrl"]
    t.claims, state = claims_for(url)
    r = app.get("/api/actions/callback", query_string={"state": state}, headers={"X-MS-CLIENT-PRINCIPAL": principal()})
    assert t.deletes == [] and "no code" in result(app, r.headers["Location"])["error"]


def test_an_expired_action_moves_nothing():
    clock = [0.0]
    t = Transport()
    op = actions.Operator(tenant_id=TENANT, client_id=CLIENT, redirect_uri="https://x/api/actions/callback",
                          findings=Findings({(DRIVE, ITEM1): {"eTag": "e"}}), transport=t, assertion=lambda: "a",
                          action_log=Log(), clock=lambda: clock[0])
    app = create_app(Queries(FakeLogs(), "ws"), {"SPM_TENANT_ID": TENANT}, operator=op).test_client()
    url = start(app, [f"{DRIVE}/{ITEM1}"]).json["signInUrl"]
    t.claims, state = claims_for(url)
    clock[0] += actions.PENDING_SECONDS + 1
    assert t.deletes == [] and "expired" in result(app, callback(app, state).headers["Location"])["error"]


def test_ids_and_return_addresses_with_a_trailing_newline_are_refused():
    app, _, _ = make()
    assert start(app, [f"{DRIVE}/{ITEM1}\n"]).status_code == 400
    url = app.post("/api/actions/recycle", json={"findingIds": [f"{DRIVE}/{ITEM1}"], "returnTo": "#/files\n"},
                   headers={"X-MS-CLIENT-PRINCIPAL": principal(), "X-SPM-Action": "1"}).json["signInUrl"]
    assert url   # accepted, with the return address replaced by the default


def test_more_than_fifty_distinct_files_are_refused():
    app, _, _ = make()
    ids = [f"{DRIVE}/01ABCDEFGHIJKLMNOPQRSTUV{n:08d}" for n in range(51)]
    assert start(app, ids).status_code == 400


def test_a_person_keeps_at_most_a_few_pending_actions():
    app, t, _ = make()
    urls = [start(app, [f"{DRIVE}/{ITEM1}"]).json["signInUrl"] for _ in range(actions.KEEP_PER_USER + 2)]
    t.claims, oldest = claims_for(urls[0])
    assert "expired" in result(app, callback(app, oldest).headers["Location"])["error"]
    t.claims, newest = claims_for(urls[-1])
    assert result(app, callback(app, newest).headers["Location"])["results"][0]["ok"] is True


def test_moved_and_gone_files_leave_the_snapshot_for_everyone_until_the_next_scan():
    snap = [{"DriveId": DRIVE, "ItemId": i, "SizeBytes": 1, "Types": "[]"} for i in (ITEM1, ITEM2, ITEM3)]
    logs = FakeLogs({"SPM_Findings_CL": snap, "SPM_Actions_CL": [{"DriveId": DRIVE, "ItemId": ITEM3}]})
    t = Transport(statuses={ITEM2: 404})
    op = actions.Operator(tenant_id=TENANT, client_id=CLIENT, redirect_uri="https://spm.example.org/api/actions/callback",
                          findings=Findings({(DRIVE, ITEM1): {"siteId": "s1", "name": "a", "size": 1, "eTag": '"{1},1"'},
                                             (DRIVE, ITEM2): {"siteId": "s1", "name": "b", "size": 1, "eTag": '"{2},1"'}}),
                          transport=t, assertion=lambda: "mi", action_log=Log())
    app = create_app(Queries(logs, "ws"), {"SPM_TENANT_ID": TENANT}, operator=op).test_client()
    reader = {"X-MS-CLIENT-PRINCIPAL": principal(oid="55555555-5555-5555-5555-555555555555")}
    before = app.get("/api/findings/snapshot", headers=reader).json["rows"]
    assert [r["ItemId"] for r in before] == [ITEM1, ITEM2]          # ITEM3 moved earlier, from the action log
    url = start(app, [f"{DRIVE}/{ITEM1}", f"{DRIVE}/{ITEM2}"]).json["signInUrl"]
    t.claims, state = claims_for(url)
    callback(app, state)
    after = app.get("/api/findings/snapshot", headers=reader).json["rows"]
    assert after == []                                                  # moved (ITEM1) and gone (ITEM2), for another user too
