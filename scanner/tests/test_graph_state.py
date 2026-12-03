import os

import pytest

from spm.graph import GraphClient, site_drives
from spm.state import InMemoryStateStore, TableStateStore, _from_entity, _to_entity, _unkey, key

from .conftest import json_response


def routed(routes):
    seen = []

    def handler(request):
        seen.append(request)
        for fragment, body in routes:
            if fragment in str(request.url):
                return json_response(body)
        return json_response({"error": "no route"}, 404)
    return handler, seen


def test_sites_are_paged(make_client):
    handler, _ = routed([
        ("skiptoken=2", {"value": [{"id": "b"}]}),
        ("getAllSites", {"value": [{"id": "a"}], "@odata.nextLink": "https://graph.microsoft.com/v1.0/sites/getAllSites?$skiptoken=2"}),
    ])
    assert [s["id"] for s in GraphClient(make_client(handler)).iter_sites()] == ["a", "b"]


def test_only_document_libraries_are_listed(make_client):
    handler, _ = routed([("/drives", {"value": [{"id": "1", "driveType": "documentLibrary"}, {"id": "2", "driveType": "personal"}]})])
    assert [d["id"] for d in GraphClient(make_client(handler)).list_drives("contoso.sharepoint.com,1,2")] == ["1"]


def test_a_site_collection_lists_every_subsite_library_once_through_the_guard(make_client):
    root, a, b = (f"contoso.sharepoint.com,11111111-1111-1111-1111-111111111111,{w * 8}-{w * 4}-{w * 4}-{w * 4}-{w * 12}"
                  for w in "234")
    lib = lambda i: {"value": [{"id": f"b!{i}", "name": "Documents", "driveType": "documentLibrary"}]}  # noqa: E731
    handler, seen = routed([
        ("skiptoken=2", {"value": [{"id": b, "webUrl": "https://contoso.sharepoint.com/sites/x/a/b"}]}),  # repeated deeper
        (f"{root}/sites", {"value": [{"id": a, "webUrl": "https://contoso.sharepoint.com/sites/x/a"}],
                           "@odata.nextLink": f"https://graph.microsoft.com/v1.0/sites/{root}/sites?$select=id&$skiptoken=2"}),
        (f"{a}/sites", {"value": [{"id": b, "webUrl": "https://contoso.sharepoint.com/sites/x/a/b"}]}),
        (f"{b}/sites", {"value": []}),
        (f"{root}/drives", lib("r")), (f"{a}/drives", lib("a")), (f"{b}/drives", lib("b")),
    ])
    drives, complete = site_drives(GraphClient(make_client(handler)), root)
    assert complete and [(d["id"], d.get("web")) for d in drives] == [
        ("b!r", None), ("b!a", "https://contoso.sharepoint.com/sites/x/a"), ("b!b", "https://contoso.sharepoint.com/sites/x/a/b")]
    assert sum(1 for r in seen if f"{b}/drives" in str(r.url)) == 1       # the repeated subsite is read once


def test_site_quotas_use_one_batch_per_20_sites(make_client):
    def batch(request):
        import json
        body = json.loads(request.content)
        return json_response({"responses": [{"id": r["id"], "status": 200, "body": {"value": [
            {"quota": {"used": int(r["id"]), "deleted": 7}}]}} for r in body["requests"]]})

    client = make_client(batch)
    sites = [f"contoso.sharepoint.com,{i:08x}-0000-0000-0000-000000000000,1" for i in range(25)]
    quotas = GraphClient(client).site_quotas(sites)
    assert len(quotas) == 25 and quotas[sites[0]] == {"used": 0, "deleted": 7} and client.stats.requests == 2


def test_site_quota_comes_from_any_library_and_a_site_without_one_has_none(make_client):
    import json
    bodies = [{"value": [{}, {"quota": {"used": 5, "deleted": 2}}]}, {"value": []}]   # no default library; no library

    def batch(request):
        requests = json.loads(request.content)["requests"]
        assert all("/drives?$select=quota" in r["url"] for r in requests)
        return json_response({"responses": [{"id": r["id"], "status": 200, "body": bodies[int(r["id"])]} for r in requests]})

    sites = [f"contoso.sharepoint.com,{i:08x}-0000-0000-0000-000000000000,1" for i in range(2)]
    assert GraphClient(make_client(batch)).site_quotas(sites) == {sites[0]: {"used": 5, "deleted": 2}}


def test_item_versions_are_batched_and_follow_paging_through_the_guard(make_client):
    import json
    more = "https://graph.microsoft.com/v1.0/drives/b!abc/items/01A/versions?$select=id,size,lastModifiedDateTime&$skiptoken=2"

    def handler(request):
        if request.method == "POST":
            body = json.loads(request.content)
            return json_response({"responses": [
                {"id": r["id"], "status": 200, "body": {"value": [{"id": "3.0", "size": 5}], "@odata.nextLink": more}}
                if "01A" in r["url"] else {"id": r["id"], "status": 404, "body": {}} for r in body["requests"]]})
        return json_response({"value": [{"id": "2.0", "size": 4}, {"id": "1.0", "size": 3}]})

    found = GraphClient(make_client(handler)).item_versions([("b!abc", "01A"), ("b!abc", "01B")])
    assert found == {("b!abc", "01A"): [{"id": "3.0", "size": 5}, {"id": "2.0", "size": 4}, {"id": "1.0", "size": 3}]}


def test_delta_cost_reflects_enumeration_vs_changes(make_client):
    handler, _ = routed([("delta", {"value": []})])
    client = make_client(handler)
    graph = GraphClient(client)
    graph.delta_page(graph.initial_delta_url("b!x"), full=True)
    graph.delta_page("https://graph.microsoft.com/v1.0/drives/b!x/root/delta?token=t", full=False)
    assert client.stats.estimated_ru == 3


@pytest.mark.parametrize("raw", ["b!abc/def", "x#y?z", "100%", "plain-id_01!"])
def test_table_keys_are_safe_and_reversible(raw):
    encoded = key(raw)
    assert not set("/\\#?") & set(encoded)
    assert _unkey(encoded) == raw


def test_entities_round_trip_nested_values():
    data = {"status": "ready", "counters": {"files": 3, "categories": {"video": [1, 5]}}, "cursor": None, "failures": 0}
    entity = _to_entity("drive", "b!x/y", data)
    assert entity["RowKey"] == "b!x%2Fy" and "cursor" not in entity and "countersJson" in entity
    assert _from_entity(entity) == {"status": "ready", "counters": data["counters"], "failures": 0}


def test_sizes_beyond_int32_serialise_for_table_storage():
    from azure.data.tables._serialize import _add_entity_properties

    entity = _to_entity("b!d", "item", {"size": 3 * 1024**3, "small": 5, "flag": True, "expires": 1.5})
    wire = _add_entity_properties(entity)  # the SDK's own serialiser: raises TypeError for an unmarked big int
    assert wire["size@odata.type"] == "Edm.Int64" and wire["size"] == str(3 * 1024**3)
    assert _from_entity(entity)["size"] == 3 * 1024**3


def test_in_memory_lease_expires():
    now = [0.0]
    store = InMemoryStateStore(clock=lambda: now[0])
    assert store.try_acquire_lease("a", 10) and not store.try_acquire_lease("b", 10)
    now[0] = 11
    assert store.try_acquire_lease("b", 10)


AZURITE = os.environ.get("SPM_TEST_AZURITE")


@pytest.mark.skipif(not AZURITE, reason="set SPM_TEST_AZURITE to an Azurite connection string to run")
def test_table_store_against_azurite():
    store = TableStateStore.from_connection_string(AZURITE)
    store.put_drive({"driveId": "b!it/1", "siteId": "s", "status": "ready", "counters": {"files": 1}})
    assert store.get_drive("b!it/1")["counters"] == {"files": 1}
    store.upsert_items("b!it/1", {f"i{n}": {"parentId": "root", "size": 2**40 + n} for n in range(150)})  # > 1 batch, int64
    assert len(store.get_items("b!it/1", ["i0", "i149", "missing"])) == 2
    assert len(store.children_of("b!it/1", "root")) == 150
    store.delete_items("b!it/1", [f"i{n}" for n in range(150)])
    assert list(store.iter_items("b!it/1")) == []
    store.put_hash("ff_1", "a", {"x": 1})
    store.put_hash("ff_1", "b", {"x": 2})
    assert [len(m) for k, m in store.iter_hash_groups() if k == "ff_1"] == [2]
    store.put_version_check("b!it/1_i1", {"hashKey": "ff_1", "count": 3, "bytes": 2**40})
    assert store.version_checks()["b!it/1_i1"]["bytes"] == 2**40
    store.delete_version_check("b!it/1_i1")
    assert "b!it/1_i1" not in store.version_checks()
    assert store.try_acquire_lease("me", 60) and not store.try_acquire_lease("other", 60)
    store.release_lease("me")
    assert store.try_acquire_lease("other", 60)
    store.release_lease("other")


@pytest.mark.parametrize(("body", "expected"), [
    ({"siteCollection": {"archivalDetails": {"archiveStatus": "fullyArchived"}}}, "fullyArchived"),
    ({"siteCollection": {}}, "active"),
    ({"siteCollection": {"archivalDetails": {"archiveStatus": "unknownFutureValue"}}}, None),
    ({}, None),
])
def test_archive_status_reads_only_site_collection_metadata(make_client, body, expected):
    handler, seen = routed([("?$select=siteCollection", body)])
    graph = GraphClient(make_client(handler))
    assert graph.archive_status("contoso.sharepoint.com,1111,2222") == expected
    assert [request.method for request in seen] == ["GET"]
