import base64
import json

import pytest

from spmdash import kql
from spmdash.app import SECURITY_HEADERS, create_app
from spmdash.names import FindingNames, key
from spmdash.queries import Queries

TENANT = "11111111-1111-1111-1111-111111111111"
SITE = "contoso.sharepoint.com,6a2d1c3e-1111-4a5b-9c8d-0123456789ab,7b3e2d4f-2222-4b6c-8d9e-123456789abc"


def principal(roles=("SPM.Reader",), tenant=TENANT, name="ada@contoso.com"):
    claims = [{"typ": "roles", "val": r} for r in roles]
    claims += [{"typ": "name", "val": name}, {"typ": "http://schemas.microsoft.com/identity/claims/tenantid", "val": tenant}]
    return base64.b64encode(json.dumps({"auth_typ": "aad", "claims": claims, "name_typ": "name", "role_typ": "roles"}).encode()).decode()


class FakeLogs:
    def __init__(self, answers=None):
        self.queries = []
        self.answers = answers or {}

    def query(self, workspace, query):
        self.queries.append(query)
        for marker, rows in self.answers.items():
            if marker in query:
                return [dict(r) for r in rows]
        return []


class FakeTable:
    def __init__(self, rows):
        self.rows = rows
        self.reads = []

    def get_entity(self, pk, rk, select=None):
        from azure.core.exceptions import ResourceNotFoundError

        self.reads.append((pk, rk))
        if (pk, rk) not in self.rows:
            raise ResourceNotFoundError("gone")
        return self.rows[(pk, rk)]


@pytest.fixture
def logs():
    return FakeLogs()


def client(logs, names=None, **settings):
    env = {"SPM_TENANT_ID": TENANT, **settings}
    return create_app(Queries(logs, "ws", names=names), env).test_client()


# -- one address

def test_other_host_names_are_sent_to_the_dashboards_own_address(logs):
    app = client(logs, SPM_CANONICAL_HOST="spm.example.org")
    r = app.get("/api/sites?days=7", base_url="https://app-spm.azurewebsites.net")
    assert r.status_code == 301 and r.headers["Location"] == "https://spm.example.org/api/sites?days=7"
    assert app.get("/", base_url="https://app-spm.azurewebsites.net").headers["Location"] == "https://spm.example.org/"
    assert app.get("/.auth/me", base_url="https://app-spm.azurewebsites.net").status_code != 301   # sign-in itself


def test_the_dashboards_own_address_is_served(logs):
    app = client(logs, SPM_CANONICAL_HOST="spm.example.org")
    r = app.get("/api/me", base_url="https://spm.example.org", headers={"X-MS-CLIENT-PRINCIPAL": principal()})
    assert r.status_code == 200
    assert client(logs).get("/api/me", base_url="https://app-spm.azurewebsites.net",
                            headers={"X-MS-CLIENT-PRINCIPAL": principal()}).status_code == 200   # not set: any host


def test_the_address_setting_must_be_a_plain_host_name(logs):
    for bad in ("https://spm.example.org", "spm.example.org/x", "evil.com@spm.example.org", "localhost"):
        with pytest.raises(RuntimeError):
            client(logs, SPM_CANONICAL_HOST=bad)


# -- sign-in and roles

def test_no_principal_header_is_refused(logs):
    assert client(logs).get("/api/me").status_code == 401


def test_a_user_without_a_role_is_refused(logs):
    r = client(logs).get("/api/me", headers={"X-MS-CLIENT-PRINCIPAL": principal(roles=())})
    assert r.status_code == 403


def test_another_tenant_is_refused(logs):
    r = client(logs).get("/api/me", headers={"X-MS-CLIENT-PRINCIPAL": principal(tenant="22222222-2222-2222-2222-222222222222")})
    assert r.status_code == 401


def test_a_garbled_header_is_refused(logs):
    assert client(logs).get("/api/me", headers={"X-MS-CLIENT-PRINCIPAL": "not base64!"}).status_code == 401


def test_a_reader_gets_their_name_and_roles(logs):
    r = client(logs).get("/api/me", headers={"X-MS-CLIENT-PRINCIPAL": principal()})
    assert r.status_code == 200
    assert r.json == {"name": "ada@contoso.com", "roles": ["SPM.Reader"], "actions": False, "namesInLogs": False}


def test_the_frontend_also_needs_a_role(logs):
    assert client(logs).get("/").status_code == 401


def test_dev_mode_is_refused_in_app_service(logs):
    with pytest.raises(RuntimeError):
        create_app(Queries(logs, "ws"), {"SPM_AUTH_MODE": "dev", "WEBSITE_SITE_NAME": "app-spm-dashboard"})


def test_easyauth_mode_needs_the_tenant_id(logs):
    with pytest.raises(RuntimeError):
        create_app(Queries(logs, "ws"), {})


# -- read-only API and headers

def test_the_api_takes_get_only(logs):
    r = client(logs).post("/api/sites", headers={"X-MS-CLIENT-PRINCIPAL": principal()})
    assert r.status_code == 405


def test_every_response_carries_the_security_headers(logs):
    r = client(logs).get("/api/me", headers={"X-MS-CLIENT-PRINCIPAL": principal()})
    for name, value in SECURITY_HEADERS.items():
        assert r.headers[name] == value
    assert r.headers["Cache-Control"] == "no-store"


def test_a_query_failure_shows_no_details(logs):
    def boom(ws, q):
        raise RuntimeError("secret detail")
    logs.query = boom
    r = client(logs).get("/api/sites", headers={"X-MS-CLIENT-PRINCIPAL": principal()})
    assert r.status_code == 502
    assert "secret" not in r.get_data(as_text=True)


# -- request values never reach a query unchecked

@pytest.mark.parametrize("bad", ['x" | union *', "contoso.sharepoint.com", SITE + "'", "../etc"])
def test_a_bad_site_id_is_refused_before_any_query(logs, bad):
    r = client(logs).get("/api/findings", query_string={"site": bad}, headers={"X-MS-CLIENT-PRINCIPAL": principal()})
    assert r.status_code == 400
    assert logs.queries == []


@pytest.mark.parametrize("arg", [{"type": "Anything"}, {"page": "-1"}, {"page": "9999"}, {"page": "x"}])
def test_other_bad_values_are_refused(logs, arg):
    r = client(logs).get("/api/findings", query_string=arg, headers={"X-MS-CLIENT-PRINCIPAL": principal()})
    assert r.status_code == 400


def test_a_bad_window_is_refused(logs):
    r = client(logs).get("/api/changes", query_string={"window": "d365"}, headers={"X-MS-CLIENT-PRINCIPAL": principal()})
    assert r.status_code == 400


def test_queries_read_only_spm_tables(logs):
    c = client(logs)
    h = {"X-MS-CLIENT-PRINCIPAL": principal()}
    for path in ["/api/tenant", "/api/sites", f"/api/sites/{SITE}", "/api/recycle-bins", "/api/findings/summary",
                 "/api/findings", "/api/duplicates", "/api/changes?window=d7", "/api/runs"]:
        c.get(path, headers=h)
    import re
    tables = {t for q in logs.queries for t in re.findall(r"\b([A-Za-z_]+_CL)\b", q)}
    assert tables and all(t.startswith("SPM_") for t in tables)
    assert not any(word in q for q in logs.queries for word in ("union", "workspace(", "app("))


def test_literal_escapes_quotes_and_backslashes():
    assert kql.literal('a"b\\c') == '"a\\"b\\\\c"'


# -- names from the findings table

def test_findings_get_names_from_the_table_and_closed_ones_say_so():
    logs = FakeLogs({"| count": [{"Count": 2}], "take": [
        {"DriveId": "b!abc/def", "ItemId": "01ITEM", "SizeBytes": 10, "FileName": None},
        {"DriveId": "b!abc/def", "ItemId": "02GONE", "SizeBytes": 5, "FileName": None},
    ]})
    table = FakeTable({(key("b!abc/def"), "01ITEM"): {"name": "film.mov", "webUrl": "https://x/film.mov", "urlAsOf": "2026-11-05"}})
    r = client(logs, names=FindingNames(table)).get("/api/findings", headers={"X-MS-CLIENT-PRINCIPAL": principal()})
    rows = r.json["rows"]
    assert r.json["total"] == 2
    assert rows[0]["FileName"] == "film.mov" and rows[0]["StillFlagged"] is True
    assert rows[1]["FileName"] is None and rows[1]["StillFlagged"] is False
    assert ("b!abc%2Fdef", "01ITEM") in table.reads  # the scanner's key encoding


def test_key_matches_the_scanner():
    assert key("a/b\\c#d?e%f") == "a%2Fb%5Cc%23d%3Fe%25f"


# -- shaping

def test_json_columns_are_parsed_and_growth_is_added():
    logs = FakeLogs({
        "SPM_SiteStorage_CL": [
            {"SiteId": SITE, "Day": "2026-11-01T00:00:00Z", "StorageUsedBytes": 100},
            {"SiteId": SITE, "Day": "2026-11-08T00:00:00Z", "StorageUsedBytes": 160},
        ],
        "SPM_Sites_CL": [{"SiteId": SITE, "ChecksFailed": '["recycle:denied"]', "FilesByType": '{"video":{"files":1}}'}],
    })
    r = client(logs).get("/api/sites", headers={"X-MS-CLIENT-PRINCIPAL": principal()})
    row = r.json[0]
    assert row["ChecksFailed"] == ["recycle:denied"]
    assert row["FilesByType"]["video"]["files"] == 1
    assert row["Growth7dBytes"] == 60 and row["Growth30dBytes"] is None and row["HistoryDays"] == 2


def test_a_site_id_not_in_the_site_list_gets_no_query_of_its_own():
    logs = FakeLogs({"SPM_Sites_CL": [{"SiteId": SITE}]})
    app, h = client(logs), {"X-MS-CLIENT-PRINCIPAL": principal()}
    made_up = SITE.replace("0123456789ab", "0123456789ac")
    assert app.get(f"/api/sites/{made_up}", headers=h).status_code == 404
    r = app.get("/api/findings", query_string={"site": made_up}, headers=h)
    assert r.status_code == 200 and r.json["total"] == 0 and r.json["rows"] == []
    assert not any(made_up in q for q in logs.queries)
    assert app.get(f"/api/sites/{SITE.upper()}", headers=h).status_code == 200    # a known site, in any case
    assert any(SITE in q for q in logs.queries)


def test_an_unreadable_findings_table_leaves_ids_and_says_so():
    from azure.core.exceptions import HttpResponseError

    class Denied:
        def get_entity(self, *a, **k):
            raise HttpResponseError("Forbidden")

    logs = FakeLogs({"| count": [{"Count": 1}], "take": [{"DriveId": "d", "ItemId": "i", "SizeBytes": 1}]})
    r = client(logs, names=FindingNames(Denied())).get("/api/findings", headers={"X-MS-CLIENT-PRINCIPAL": principal()})
    assert r.status_code == 200
    assert r.json["namesAvailable"] is False
    assert r.json["rows"][0]["ItemId"] == "i" and r.json["rows"][0]["StillFlagged"] is None


def test_dynamic_columns_arrive_as_lists_and_empty_names_as_none():
    logs = FakeLogs({"| count": [{"Count": 1}], "take": [
        {"DuplicateGroup": "h1", "Copies": 2, "SizeBytes": 5, "ExtraBytes": 5,
         "Files": '[{"DriveId": "d", "ItemId": "i", "FileName": ""}, {"DriveId": "d", "ItemId": "j", "FileName": ""}]'},
    ]})
    r = client(logs).get("/api/duplicates", headers={"X-MS-CLIENT-PRINCIPAL": principal()})
    assert r.status_code == 200
    assert [f["FileName"] for f in r.json["groups"][0]["Files"]] == [None, None]


def test_large_answers_are_gzipped_when_the_browser_accepts_it():
    import gzip as gz
    logs = FakeLogs({"SPM_RunLog_CL": [{"RunId": "r" * 40, "Notes": "x" * 100}] * 50})
    c = client(logs)
    r = c.get("/api/runs", headers={"X-MS-CLIENT-PRINCIPAL": principal(), "Accept-Encoding": "gzip"})
    assert r.headers["Content-Encoding"] == "gzip"
    assert len(json.loads(gz.decompress(r.data))) == 50
    plain = c.get("/api/runs", headers={"X-MS-CLIENT-PRINCIPAL": principal()})
    assert "Content-Encoding" not in plain.headers


def test_the_snapshot_reads_names_per_library_and_combines_a_files_rows():
    class PartitionTable:
        def __init__(self):
            self.queries = []

        def query_entities(self, flt, parameters, select):
            self.queries.append(parameters["pk"])
            if parameters["pk"] == key("b!d/1"):
                return [{"RowKey": "i1", "name": "a.mov", "webUrl": "https://x/a.mov"}]
            return []

    logs = FakeLogs({"SPM_Findings_CL": [
        {"DriveId": "b!d/1", "ItemId": "i1", "Types": '["Category","Duplicate"]', "DuplicateGroup": "h", "FileName": ""},
        {"DriveId": "b!d/2", "ItemId": "i2", "Types": '["LargeFile"]', "FileName": ""},
    ]})
    table = PartitionTable()
    r = client(logs, names=FindingNames(table)).get("/api/findings/snapshot", headers={"X-MS-CLIENT-PRINCIPAL": principal()})
    j = r.json
    assert sorted(table.queries) == sorted([key("b!d/1"), key("b!d/2")])  # one query per library
    assert j["rows"][0]["FileName"] == "a.mov" and j["rows"][0]["Types"] == ["Category", "Duplicate"]
    assert j["rows"][1]["StillFlagged"] is False and j["truncated"] is False
    # Each reason's own columns survive: combined per file, not one row picked.
    assert "take_anyif(DuplicateGroup" in logs.queries[0] and "arg_max" not in logs.queries[0]


def test_the_short_tenant_claim_is_accepted_too():
    claims = [{"typ": "roles", "val": "SPM.Reader"}, {"typ": "tid", "val": TENANT.upper()}, {"typ": "name", "val": "ada"}]
    header = base64.b64encode(json.dumps({"claims": claims}).encode()).decode()
    assert client(FakeLogs()).get("/api/me", headers={"X-MS-CLIENT-PRINCIPAL": header}).status_code == 200


def test_sites_overlay_archive_state_without_replacing_daily_snapshots():
    logs = FakeLogs({"SPM_Sites_CL": [
        {"SiteId": SITE, "StorageUsedBytes": 42},
        {"SiteId": SITE, "ArchiveMarker": True, "ArchiveStatus": "fullyArchived",
         "LastScannedAt": "2026-11-18T02:30:00Z"},
        {"SiteId": "new", "ArchiveMarker": True, "ArchiveStatus": "recentlyArchived", "SiteTitle": "New site"},
    ]})
    r = client(logs).get("/api/sites", headers={"X-MS-CLIENT-PRINCIPAL": principal()})
    rows = {s["SiteId"]: s for s in r.json}
    assert rows[SITE]["StorageUsedBytes"] == 42
    assert rows[SITE]["ArchiveStatus"] == "fullyArchived"
    assert rows[SITE]["LastScannedAt"] == "2026-11-18T02:30:00Z"
    assert rows["new"]["SiteTitle"] == "New site" and "ArchiveMarker" not in rows["new"]
