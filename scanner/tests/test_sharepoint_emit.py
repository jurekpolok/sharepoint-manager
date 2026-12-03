import json
from pathlib import Path

import pytest

from spm.emit import Emitter, MemorySink, SchemaError, schema, to_row
from spm.sharepoint import SharePointClient

from .conftest import NOW, json_response

ROOT = Path(__file__).resolve().parents[2]


def test_without_file_names_an_extension_off_the_list_is_counted_as_other():
    finding = {"ItemId": "01A", "FileName": "Merger.Acme", "WebUrl": "https://contoso.sharepoint.com/x", "Extension": "acme"}
    video = {"ItemId": "01B", "FileName": "clip.mp4", "WebUrl": "https://contoso.sharepoint.com/y", "Extension": "mp4"}
    sink = MemorySink()
    Emitter(sink, file_names=False).emit("SPM_Findings_CL", [finding, video], NOW)
    rows = sink.rows["SPM_Findings_CL"]
    assert [r["Extension"] for r in rows] == ["other", "mp4"]              # a word of the name is not an extension
    assert all("FileName" not in r and "WebUrl" not in r for r in rows)
    named = MemorySink()
    Emitter(named).emit("SPM_Findings_CL", [finding], NOW)                    # with names, the row is sent as it is
    assert named.rows["SPM_Findings_CL"][0]["Extension"] == "acme"


def routed(routes):
    def handler(request):
        for fragment, body in routes:
            if fragment in str(request.url):
                return json_response(body)
        return json_response({"error": "no route"}, 404)
    return handler


def test_library_query_can_expand_a_linked_property(make_client):
    seen = []
    def handler(request):
        seen.append(str(request.url))
        return json_response({"value": []})
    sp = SharePointClient(make_client(handler), "contoso.sharepoint.com")
    sp.libraries("https://contoso.sharepoint.com/sites/a", extra_select=",VersionPolicies", expand="VersionPolicies")
    sp.libraries("https://contoso.sharepoint.com/sites/a")
    assert seen[0].endswith(",VersionPolicies&$expand=VersionPolicies") and "$expand" not in seen[1]


def test_storage_metrics_come_from_the_library_root_folder(make_client):
    seen = []
    def handler(request):
        seen.append(str(request.url))
        return json_response({"StorageMetrics": {"TotalSize": "312000000000", "TotalFileStreamSize": "25000000000"}})
    sp = SharePointClient(make_client(handler), "contoso.sharepoint.com")
    list_id = "0f3a8c2e-1111-2222-3333-444455556666"
    assert sp.storage_metrics("https://contoso.sharepoint.com/sites/a", list_id)["TotalSize"] == "312000000000"
    assert f"/_api/web/lists(guid'{list_id}')/rootfolder?$select=StorageMetrics&$expand=StorageMetrics" in seen[0]
    with pytest.raises(ValueError):
        sp.storage_metrics("https://contoso.sharepoint.com/sites/a", "x')/items?(")
    assert len(seen) == 1                                                     # the bad id never left the process


def test_recycle_bin_sums_each_stage_and_follows_paging(make_client):
    page1 = {"value": [{"Size": 100, "ItemState": 1, "DeletedDate": "2026-10-20T00:00:00Z"},
                       {"Size": 50, "ItemState": 2, "DeletedDate": "2026-08-01T00:00:00Z"}],
             "odata.nextLink": "https://contoso.sharepoint.com/sites/a/_api/site/RecycleBin?$skiptoken=p2"}
    page2 = {"value": [{"Size": 7, "ItemState": "FirstStageRecycleBin", "DeletedDate": "2026-09-01T00:00:00Z"}]}
    sp = SharePointClient(make_client(routed([("skiptoken=p2", page2), ("RecycleBin", page1)])), "contoso.sharepoint.com")
    stats = sp.recycle_bin("https://contoso.sharepoint.com/sites/a", NOW)
    assert stats["first"] == {"items": 2, "bytes": 107, "oldestDays": 55}
    assert stats["second"] == {"items": 1, "bytes": 50, "oldestDays": 86}


def test_sharepoint_client_refuses_other_hosts(make_client):
    sp = SharePointClient(make_client(routed([])), "contoso.sharepoint.com")
    with pytest.raises(ValueError):
        sp.web("https://contoso-my.sharepoint.com/personal/x")


def test_scanner_schema_copy_matches_the_canonical_schema():
    canonical = json.loads((ROOT / "schemas" / "tables.json").read_text())
    copy = json.loads((ROOT / "scanner" / "spm" / "tables.json").read_text())
    assert copy == canonical, "Run: cp schemas/tables.json scanner/spm/tables.json"


def test_rows_are_validated_against_the_schema():
    row = to_row("SPM_RunLog_CL", {"RunId": "r", "DurationSec": 3, "Probes": {"a": 1}}, NOW)
    assert row["TimeGenerated"] == "2026-10-26T13:05:00Z" and row["DurationSec"] == 3.0
    with pytest.raises(SchemaError):
        to_row("SPM_RunLog_CL", {"FileName": "secret.docx"}, NOW)
    with pytest.raises(SchemaError):
        to_row("SPM_Nope_CL", {}, NOW)


def test_only_tables_meant_for_file_names_have_a_file_name_column():
    with_names = {name for name, columns in schema().items() if "FileName" in columns}
    assert with_names == {"SPM_FileEvents_CL", "SPM_Findings_CL", "SPM_Actions_CL"}


def test_no_table_uses_a_column_name_log_analytics_reserves():
    reserved = {"id", "tenantid", "type", "title", "sourcesystem", "mg", "managementgroupname", "computer", "rawdata"}
    for table, columns in schema().items():
        bad = {c for c in columns if c.lower() in reserved or c.startswith("_")}
        assert not bad, f"{table} uses reserved column name(s) {bad}; the table deployment would fail"
        assert "TimeGenerated" in columns, table


def test_emitter_skips_empty_batches():
    sink = MemorySink()
    assert Emitter(sink).emit("SPM_Changes_CL", [], NOW) == 0 and sink.rows == {}
