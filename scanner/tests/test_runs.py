"""Whole runs with fakes: discovery, pilot allow-list, baseline, incremental, daily checks, lease, CLI."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from spm import __main__ as cli
from spm import checks
from spm.config import MIB
from spm.context import RunContext
from spm.delta import READY
from spm.emit import Emitter, MemorySink, schema
from spm.http import HttpError
from spm.runs import Scanner
from spm.links import site_from_link
from spm.state import InMemoryStateStore

from .conftest import NOW
from .fakes import BIG_VIDEO, FakeSharePoint, FakeTenantGraph, file_item, page, root_item

PILOT = "https://contoso.sharepoint.com/sites/pilot"
SITES = [
    {"id": "s1", "webUrl": PILOT, "displayName": "Pilot", "isPersonalSite": False},
    {"id": "s2", "webUrl": "https://contoso.sharepoint.com/sites/other", "displayName": "Other", "isPersonalSite": False},
    {"id": "s3", "webUrl": "https://contoso-my.sharepoint.com/personal/someone", "displayName": "OneDrive", "isPersonalSite": True},
]
DRIVES = {"s1": [{"id": "b!d1", "name": "Documents", "driveType": "documentLibrary"}],
          "s2": [{"id": "b!d2", "name": "Documents", "driveType": "documentLibrary"}]}


@pytest.fixture
def env(settings):
    settings = replace(settings, site_allowlist=(PILOT,), pilot_probes=True)
    graph = FakeTenantGraph(SITES, DRIVES, {
        "start:b!d1": page([root_item(), file_item("v1", "Concert.mov", BIG_VIDEO, hash_seed=1),
                            file_item("d1", "Notes.docx", 2 * MIB)], delta_link="delta:1"),
        "delta:1": page([file_item("n1", "Backup.zip", 80 * MIB, hash_seed=1)], delta_link="delta:2"),
    }, quotas={"s1": {"used": 10 * 1024 * MIB, "total": 25 * 1024**3, "deleted": 5 * MIB}})
    sp = FakeSharePoint(usage={"Storage": 10 * 1024 * MIB},
                        libraries=[{"Id": "L1", "Title": "Documents", "EnableVersioning": True, "MajorVersionLimit": 500, "ItemCount": 3}],
                        recycle={"first": {"items": 3, "bytes": 5 * MIB, "oldestDays": 10},
                                           "second": {"items": 1, "bytes": 2 * MIB, "oldestDays": 40}})
    store, sink = InMemoryStateStore(), MemorySink()
    ticks = iter(range(0, 10_000, 1))
    scanner = Scanner(settings, store, graph, sp, Emitter(sink), clock=lambda: float(next(ticks)), now=lambda: NOW)
    return scanner, store, sink, graph


def all_rows_match_schema(sink):
    for table, rows in sink.rows.items():
        for row in rows:
            assert set(row) <= set(schema()[table]), table


def test_hourly_run_scans_only_the_pilot_site(env):
    scanner, store, sink, graph = env
    row = scanner.hourly()
    assert row["Status"] == "Succeeded"
    assert {d["driveId"] for d in store.list_drives()} == {"b!d1"}           # s2 not in the allow-list, s3 is OneDrive
    assert store.get_drive("b!d1")["status"] == READY
    assert store.get_site("s3") is None                                      # OneDrive: not even stored
    assert row["Probes"]["stats"]["personalSitesSkipped"] == 1
    assert [r["SiteId"] for r in sink.rows["SPM_SiteStorage_CL"]] == ["s1"]
    assert sink.rows["SPM_RunLog_CL"][0]["ItemsProcessed"] == 3
    all_rows_match_schema(sink)


def test_second_hourly_run_is_incremental_and_reports_changes(env):
    scanner, store, sink, graph = env
    scanner.hourly()
    scanner.hourly()
    assert graph.site_listings == 1                                          # discovery is cached for 6 hours
    changes = sink.rows["SPM_Changes_CL"]
    assert changes == [{"TimeGenerated": "2026-10-26T13:05:00Z", "RunId": changes[0]["RunId"], "SiteId": "s1", "DriveId": "b!d1",
                        "Category": "archive", "CreatedCount": 1, "CreatedBytes": 80 * MIB, "ModifiedCount": 0,
                        "ModifiedNetBytes": 0, "DeletedCount": 0, "DeletedBytes": 0}]
    events = sink.rows["SPM_FileEvents_CL"]
    assert len(events) == 1 and events[0]["FileName"] == "Backup.zip" and events[0]["EventType"] == "Created"
    all_rows_match_schema(sink)


def test_daily_run_writes_site_library_recycle_tenant_findings_and_probes(env):
    scanner, store, sink, graph = env
    scanner.hourly()
    scanner.hourly()
    graph.metadata[("b!d1", "n1")] = {"name": "Backup.zip", "webUrl": "u", "size": 80 * MIB}
    row = scanner.daily()
    site = sink.rows["SPM_Sites_CL"][0]
    assert "OwnerCount" not in site and not site["IsGroupConnected"] and site["NonStandardLibraries"] == 1
    assert store.get_site("s1")["storageHistory"] == [[NOW.date().isoformat(), 10 * 1024 * MIB]]   # check C7
    assert site.get("IsGrowthAnomaly") is None                               # no history yet
    assert site["RecycleBinBytes"] == 5 * MIB                                # first stage only counts toward storage
    assert site["VersionOverheadBytes"] == 10 * 1024 * MIB - (BIG_VIDEO + 2 * MIB + 80 * MIB) - 5 * MIB
    library = sink.rows["SPM_Libraries_CL"][0]
    assert library["DriveId"] == "b!d1" and library["IsVersionCompliant"] is False and library["MajorVersionLimit"] == 500
    recycle = sink.rows["SPM_RecycleBins_CL"][0]
    assert recycle["SecondStageBytes"] == 2 * MIB and recycle["Status"] == "ok"
    tenant = sink.rows["SPM_Tenant_CL"][0]
    assert tenant["QuotaSource"] == "unknown" and tenant["RecycleSecondStageBytes"] == 2 * MIB
    findings = {(r["ItemId"], r["FindingType"]) for r in sink.rows["SPM_Findings_CL"]}
    assert ("v1", "Category") in findings and ("v1", "LargeFile") in findings
    assert ("v1", "Duplicate") not in findings                                # 3 GiB video and 80 MiB zip: different sizes
    assert row["Probes"]["sites"][0]["p1_spRestAccess"] is True
    assert row["Probes"]["sites"][0]["p11_recycleBin"]["second"]["items"] == 1
    all_rows_match_schema(sink)


def test_a_site_that_leaves_the_scope_loses_its_file_names(env):
    scanner, store, sink, graph = env
    scanner.hourly()
    assert [i for _, i, _ in store.iter_findings()] == ["v1"]                # the 3 GiB video is flagged
    scanner.settings = replace(scanner.settings, site_exclude=(PILOT,))       # e.g. a sensitive site excluded later
    row = scanner.daily()
    assert list(store.iter_findings()) == [] and row["Probes"]["stats"]["findingsPurged"] == 1
    assert not sink.rows.get("SPM_Findings_CL")                               # never sent to Log Analytics again
    assert "url" not in store.get_site("s1") and "title" not in store.get_site("s1")


def test_without_file_names_log_analytics_gets_ids_only(env):
    scanner, store, sink, graph = env
    scanner.emitter = Emitter(sink, file_names=False)                        # SPM_FILE_NAMES_IN_LOGS=false (DPO choice)
    scanner.hourly()
    scanner.hourly()                                                         # the incremental run writes file events
    scanner.daily()
    events, findings = sink.rows["SPM_FileEvents_CL"], sink.rows["SPM_Findings_CL"]
    assert events and findings and all(r["ItemId"] and r["DriveId"] for r in events + findings)
    for table, rows in sink.rows.items():
        for row in rows:
            assert "FileName" not in row and "WebUrl" not in row, table
    assert store.get_finding("b!d1", "v1")["name"] == "Concert.mov"          # still in the state store, to act on


def test_out_of_scope_sites_keep_no_url_or_title(env):
    scanner, store, sink, graph = env
    scanner.hourly()
    assert store.get_site("s2")["inScope"] is False and "url" not in store.get_site("s2")
    assert store.get_site("s1")["url"] == PILOT


def test_a_denied_check_is_recorded_and_the_rest_still_run(settings):
    sp = FakeSharePoint(deny={"recycle"})
    graph = FakeTenantGraph([], {})
    result = checks.site_checks({"siteId": "s1", "url": PILOT}, [], sp, graph, settings, NOW)
    assert result["site"]["ChecksFailed"] == ["recycle:denied"]
    assert result["site"]["RecycleBinBytes"] is None                          # unknown, not empty
    assert result["recycle"]["Status"] == "denied" and result["recycle"]["FirstStageBytes"] is None


def test_a_denied_recycle_bin_is_sized_from_the_site_quota(settings):
    sp = FakeSharePoint(deny={"recycle"}, usage={"Storage": 10 * GIB})
    graph = FakeTenantGraph([], {})
    quota = {"used": 9 * GIB, "total": 25 * 1024 * GIB, "deleted": 3 * GIB}
    result = checks.site_checks({"siteId": "s1", "url": PILOT}, [], sp, graph, settings, NOW, quota)
    assert result["site"]["RecycleBinBytes"] == 3 * GIB and result["site"]["ChecksFailed"] == ["recycle:denied"]
    assert result["recycle"]["Status"] == "quota" and result["recycle"]["SecondStageBytes"] is None   # stages unknown
    tenant = checks.tenant_row([result["site"]], [result["recycle"]], settings, NOW)
    assert tenant["RecycleFirstStageBytes"] is None and tenant["RecycleSecondStageBytes"] is None


def test_sharepoint_system_libraries_are_not_judged_on_versions(settings):
    sp = FakeSharePoint(libraries=[
        {"Id": "L1", "Title": "Documents", "EntityTypeName": "Shared_x0020_Documents", "EnableVersioning": True, "MajorVersionLimit": 500},
        {"Id": "L2", "Title": "Nettstedsobjekter", "EntityTypeName": "SiteAssets", "EnableVersioning": True, "MajorVersionLimit": 500},
        {"Id": "L3", "Title": "Stilbibliotek", "EntityTypeName": "Style_x0020_Library", "EnableVersioning": False},
    ])
    result = checks.site_checks({"siteId": "s1", "url": PILOT}, [], sp, FakeTenantGraph([], {}), settings, NOW)
    assert result["site"]["NonStandardLibraries"] == 1
    modes = {r["LibraryName"]: (r["VersionPolicyMode"], r["IsVersionCompliant"]) for r in result["libraries"]}
    assert modes == {"Documents": ("manual", False), "Nettstedsobjekter": ("system", None), "Stilbibliotek": ("system", None)}


@pytest.mark.parametrize("library, expected", [
    ({"EnableVersioning": True, "MajorVersionLimit": 10, "VersionPolicies": {"DefaultTrimMode": 0, "DefaultExpireAfterDays": 0}}, (True, "manual")),
    ({"EnableVersioning": True, "MajorVersionLimit": 500, "VersionPolicies": {"DefaultTrimMode": 0, "DefaultExpireAfterDays": 0}}, (False, "manual")),
    ({"EnableVersioning": True, "MajorVersionLimit": 10, "VersionPolicies": {"DefaultTrimMode": 2, "DefaultExpireAfterDays": 0}}, (False, "automatic")),
    ({"EnableVersioning": True, "MajorVersionLimit": 10, "VersionPolicies": {"DefaultTrimMode": 1, "DefaultExpireAfterDays": 180}}, (False, "time")),
    ({"EnableVersioning": True, "MajorVersionLimit": 10, "VersionPolicies": {"DefaultTrimMode": 0, "DefaultExpireAfterDays": 365}}, (False, "time")),
    ({"EnableVersioning": True, "MajorVersionLimit": 10, "VersionPolicies": {"DefaultTrimMode": 7}}, (False, "unknown")),
    ({"EnableVersioning": True, "MajorVersionLimit": 10}, (True, "manual")),                     # policies not readable
    ({"EnableVersioning": False, "VersionPolicies": {"DefaultTrimMode": 2}}, (False, "off")),
])
def test_version_status_reads_the_version_policy_when_it_is_there(library, expected):
    assert checks.version_status(library, 10) == expected


def test_daily_check_flags_automatic_limits_from_the_expanded_query(settings):
    sp = FakeSharePoint(libraries=[
        {"Id": "L1", "Title": "Documents", "EnableVersioning": True, "MajorVersionLimit": 10, "VersionPolicies": {"DefaultTrimMode": 2}},
    ])
    result = checks.site_checks({"siteId": "s1", "url": PILOT}, [], sp, FakeTenantGraph([], {}), settings, NOW)
    assert result["libraries"][0]["VersionPolicyMode"] == "automatic" and result["site"]["NonStandardLibraries"] == 1
    assert result["site"]["ChecksFailed"] is None


@pytest.mark.parametrize("template, expected", [
    ({"MajorVersionLimit": 10, "VersionPolicies": {"DefaultTrimMode": 0, "DefaultExpireAfterDays": 0}}, ("manual", 10, True)),
    ({"MajorVersionLimit": 500, "VersionPolicies": {"DefaultTrimMode": 0, "DefaultExpireAfterDays": 0}}, ("manual", 500, False)),
    ({"MajorVersionLimit": 500, "VersionPolicies": {"DefaultTrimMode": 2, "DefaultExpireAfterDays": 0}}, ("automatic", None, False)),
    ({"MajorVersionLimit": -1, "VersionPolicies": {"DefaultTrimMode": 0, "DefaultExpireAfterDays": 0}}, ("tenant", None, None)),
])
def test_daily_check_reads_the_limit_the_site_gives_new_libraries(settings, template, expected):
    sp = FakeSharePoint(site_policy=template)
    site = checks.site_checks({"siteId": "s1", "url": PILOT}, [], sp, FakeTenantGraph([], {}), settings, NOW)["site"]
    assert (site["SiteVersionPolicyMode"], site["SiteMajorVersionLimit"], site["IsSiteVersionCompliant"]) == expected
    assert site["NonStandardLibraries"] == 0                                  # the site's limit isn't a library


def test_an_unreadable_site_limit_is_unknown_not_off_standard(settings):
    sp = FakeSharePoint(deny={"sitePolicy"})
    site = checks.site_checks({"siteId": "s1", "url": PILOT}, [], sp, FakeTenantGraph([], {}), settings, NOW)["site"]
    assert site["ChecksFailed"] == ["siteVersionPolicy:denied"]
    assert (site["SiteVersionPolicyMode"], site["SiteMajorVersionLimit"], site["IsSiteVersionCompliant"]) == (None, None, None)


def test_daily_check_falls_back_to_count_limits_when_expand_fails(settings):
    sp = FakeSharePoint(deny={"expand"}, libraries=[
        {"Id": "L1", "Title": "Documents", "EnableVersioning": True, "MajorVersionLimit": 10, "VersionPolicies": {"DefaultTrimMode": 2}},
    ])
    result = checks.site_checks({"siteId": "s1", "url": PILOT}, [], sp, FakeTenantGraph([], {}), settings, NOW)
    assert result["site"]["ChecksFailed"] == ["versionPolicies:400"]
    assert (result["libraries"][0]["VersionPolicyMode"], result["libraries"][0]["IsVersionCompliant"]) == ("manual", True)


GIB = 1024**3


@pytest.mark.parametrize("storage, versions, heavy", [
    (200 * GIB, 180 * GIB, True),                                             # most of a large library
    (100 * GIB, 40 * GIB, False),                                             # old versions not the larger part
    (100 * GIB, 50 * GIB, False),                                             # exactly half is not "most"
    (12 * GIB, 9 * GIB, False),                                               # most of a small library: below 10 GiB
])
def test_a_library_is_version_heavy_when_old_versions_take_most_of_a_meaningful_space(settings, storage, versions, heavy):
    assert checks.is_version_heavy(storage, versions, settings) is heavy


def test_daily_check_measures_old_versions_per_library(settings):
    sp = FakeSharePoint(
        libraries=[{"Id": "L1", "Title": "shared", "EnableVersioning": True, "MajorVersionLimit": 10, "ItemCount": 12000},
                   {"Id": "L2", "Title": "Documents", "EnableVersioning": True, "MajorVersionLimit": 10, "ItemCount": 0}],
        metrics={"L1": {"TotalSize": str(200 * GIB), "TotalFileStreamSize": str(20 * GIB)},
                 "L2": AssertionError("an empty library must cost no request")})
    result = checks.site_checks({"siteId": "s1", "url": PILOT}, [], sp, FakeTenantGraph([], {}), settings, NOW)
    rows = {r["LibraryName"]: (r["StorageBytes"], r["VersionBytes"], r["IsVersionHeavy"]) for r in result["libraries"]}
    assert rows == {"shared": (200 * GIB, 180 * GIB, True), "Documents": (0, 0, False)}
    site = result["site"]
    assert (site["VersionOverheadBytes"], site["VersionOverheadSource"], site["VersionHeavyLibraries"]) == (180 * GIB, "storage-metrics", 1)
    assert set(site) <= set(schema()["SPM_Sites_CL"]) and set(result["libraries"][0]) <= set(schema()["SPM_Libraries_CL"])


def test_unreadable_storage_metrics_fall_back_to_the_site_estimate(settings):
    sp = FakeSharePoint(deny={"metrics"}, usage={"Storage": 50 * GIB}, libraries=[
        {"Id": "L1", "Title": "A", "EnableVersioning": True, "MajorVersionLimit": 10, "ItemCount": 5},
        {"Id": "L2", "Title": "B", "EnableVersioning": True, "MajorVersionLimit": 10, "ItemCount": 7}])
    result = checks.site_checks({"siteId": "s1", "url": PILOT}, [], sp, FakeTenantGraph([], {}), settings, NOW)
    assert result["site"]["ChecksFailed"] == ["storageMetrics:denied"]                 # once per site
    assert (result["site"]["VersionOverheadBytes"], result["site"]["VersionOverheadSource"]) == (50 * GIB, "estimate")
    assert all(r["StorageBytes"] is None and r["IsVersionHeavy"] is None for r in result["libraries"])


def test_storage_sample_uses_sharepoints_own_figure_first(env):
    scanner, store, sink, graph = env
    graph.quotas["s1"] = {"used": 290 * GIB}                                  # Graph leaves out lists and pages
    scanner.sp._usage = {"Storage": "312000000000"}                          # REST sends 64-bit numbers as text
    scanner.hourly()
    assert sink.rows["SPM_SiteStorage_CL"] == [{"TimeGenerated": "2026-10-26T13:05:00Z", "RunId": sink.rows["SPM_SiteStorage_CL"][0]["RunId"],
                                                "SiteId": "s1", "StorageUsedBytes": 312000000000, "Source": "sharepoint-site-usage"}]
    all_rows_match_schema(sink)


def test_storage_sample_falls_back_to_the_graph_quota_when_sharepoint_refuses(env):
    scanner, store, sink, graph = env
    scanner.sp._deny.add("usage")
    scanner.hourly()
    row = sink.rows["SPM_SiteStorage_CL"][0]
    assert (row["StorageUsedBytes"], row["StorageQuotaBytes"], row["Source"]) == (10 * 1024 * MIB, 25 * GIB, "graph-drive-quota")


def test_a_site_with_no_storage_figure_is_counted_not_guessed(env):
    scanner, store, sink, graph = env
    graph.quotas["s1"] = {}
    scanner.sp._deny.add("usage")
    row = scanner.hourly()
    assert "SPM_SiteStorage_CL" not in sink.rows and row["Probes"]["stats"]["storageSampleMissing"] == 1


OTHER = "https://contoso.sharepoint.com/sites/other"


def test_tenant_total_counts_every_site_not_only_the_pilot(env):
    scanner, store, sink, graph = env
    scanner.settings = replace(scanner.settings, pilot_probes=False)          # the probes read usage on their own
    scanner.sp.usage_by_url[OTHER] = {"Storage": str(30 * GIB)}
    scanner.daily()
    tenant = sink.rows["SPM_Tenant_CL"][0]
    assert (tenant["UsedBytes"], tenant["InScopeUsedBytes"]) == (40 * GIB, 10 * GIB)
    assert (tenant["UsedSource"], tenant["SitesRead"], tenant["SitesNotRead"], tenant["IsComplete"]) == ("sharepoint-site-usage", 2, 0, True)
    assert [r["SiteId"] for r in sink.rows["SPM_Sites_CL"]] == ["s1"]          # no per-site row for the other site
    assert "url" not in store.get_site("s2")                                  # and its URL isn't kept
    assert scanner.sp.usage_calls.count(PILOT) == 1                           # the site check reuses the figure
    assert not [u for u in scanner.sp.usage_calls if "-my." in u]             # OneDrive is never contacted
    all_rows_match_schema(sink)


def test_excluded_sites_are_not_contacted_for_the_tenant_total(env):
    scanner, store, sink, graph = env
    scanner.settings = replace(scanner.settings, site_exclude=(OTHER,))
    scanner.daily()
    tenant = sink.rows["SPM_Tenant_CL"][0]
    assert OTHER not in scanner.sp.usage_calls
    assert (tenant["UsedBytes"], tenant["SitesExcluded"], tenant["IsComplete"]) == (10 * GIB, 1, True)


def test_an_unreadable_site_makes_the_tenant_total_incomplete(env):
    scanner, store, sink, graph = env
    from spm.http import AccessDenied
    scanner.sp.usage_by_url[OTHER] = AccessDenied(403, OTHER, "denied")
    row = scanner.daily()
    tenant = sink.rows["SPM_Tenant_CL"][0]
    assert (tenant["UsedBytes"], tenant["SitesNotRead"], tenant["IsComplete"]) == (10 * GIB, 1, False)
    assert "1 of 2 sites could not be read" in row["Notes"]


def test_sites_under_other_managed_paths_are_not_asked_for_usage(env):
    scanner, store, sink, graph = env
    search, hub = "https://contoso.sharepoint.com/search", "https://contoso.sharepoint.com/sites/contenttypehub"
    sites = [{"siteId": "contoso.sharepoint.com,c1,w1", "url": PILOT},
             {"siteId": "contoso.sharepoint.com,c3,w4", "url": search},
             {"siteId": "contoso.sharepoint.com,c4,w5", "url": hub}]               # "/content" is a blocked fragment
    ctx = RunContext(run_id="t", run_type="Daily", now=NOW, deadline=1e9, clock=lambda: 0.0)
    found, total = scanner.read_usage(ctx, sites)                             # no ReadOnlyViolation
    assert search not in scanner.sp.usage_calls and hub not in scanner.sp.usage_calls
    assert (total.read, total.not_read) == (1, 2) and set(found) == {"contoso.sharepoint.com,c1,w1"}
    assert any("2 sites are at a path the scanner doesn't read" in n for n in ctx.notes)


def test_a_site_named_like_a_blocked_word_is_asked_for_usage(env):
    scanner, store, sink, graph = env
    production = "https://contoso.sharepoint.com/sites/contentproduction"   # "/content" is in the name, not the endpoint
    sites = [{"siteId": "contoso.sharepoint.com,c1,w1", "url": PILOT},
             {"siteId": "contoso.sharepoint.com,c6,w7", "url": production}]
    ctx = RunContext(run_id="t", run_type="Daily", now=NOW, deadline=1e9, clock=lambda: 0.0)
    scanner.read_usage(ctx, sites)
    assert production in scanner.sp.usage_calls
    assert not any("at a path the scanner doesn't read" in n for n in ctx.notes)


def test_subsites_count_once_with_their_site_collection(env):
    scanner, store, sink, graph = env
    sites = [{"siteId": "contoso.sharepoint.com,C1,w2", "url": PILOT + "/team"},
             {"siteId": "contoso.sharepoint.com,c1,w1", "url": PILOT},
             {"siteId": "contoso.sharepoint.com,c2,w3", "url": OTHER}]
    ctx = RunContext(run_id="t", run_type="Daily", now=NOW, deadline=1e9, clock=lambda: 0.0)
    found, total = scanner.read_usage(ctx, sites)
    assert sorted(scanner.sp.usage_calls) == sorted([PILOT, OTHER])            # the subsite isn't read
    assert (total.read, total.used_bytes) == (2, 20 * GIB) and set(found) == {"contoso.sharepoint.com,c1,w1", "contoso.sharepoint.com,c2,w3"}


def test_percent_used_is_taken_from_every_site(settings):
    settings = replace(settings, tenant_quota_bytes=100 * GIB)
    usage = checks.TenantUsage(used_bytes=80 * GIB, read=3)
    row = checks.tenant_row([{"StorageUsedBytes": 10 * GIB}], [], settings, NOW, usage)
    assert (row["PercentUsed"], row["InScopeUsedBytes"], row["QuotaSource"]) == (80.0, 10 * GIB, "config")
    assert checks.tenant_row([{"StorageUsedBytes": 10 * GIB}], [], settings, NOW)["UsedSource"] == "in-scope-sites"


def test_group_connected_sites_are_marked(settings):
    sp = FakeSharePoint(site={"GroupId": "G1"})
    row = checks.site_checks({"siteId": "s1", "url": PILOT}, [], sp, FakeTenantGraph([], {}), settings, NOW)["site"]
    assert row["IsGroupConnected"] and "OwnerCount" not in row


def test_one_broken_library_does_not_stop_the_run(env):
    scanner, store, sink, graph = env
    graph.script["start:b!d1"] = ValueError("unexpected payload")
    row = scanner.hourly()
    assert row["Status"] == "Partial" and row["LibrariesFailed"] == 1
    assert store.get_drive("b!d1")["failures"] == 1 and "ValueError" in store.get_drive("b!d1")["lastError"]


def test_a_guard_violation_stops_the_whole_run(env):
    from spm.http import ReadOnlyViolation

    scanner, store, sink, graph = env
    graph.script["start:b!d1"] = ReadOnlyViolation("write attempted")
    with pytest.raises(ReadOnlyViolation):
        scanner.hourly()
    assert sink.rows["SPM_RunLog_CL"][-1]["Status"] == "Failed"


def test_only_one_run_at_a_time(env):
    scanner, store, sink, graph = env
    assert store.try_acquire_lease("someone-else", 600)
    row = scanner.hourly()
    assert row["Status"] == "Skipped" and not store.list_drives()


def in_scope_library(store, drive_id="d", site_id="s", in_scope=True):
    store.put_site({"siteId": site_id, "url": PILOT, "inScope": in_scope})
    store.put_drive({"driveId": drive_id, "siteId": site_id, "status": READY})


def test_duplicates_become_findings_with_names_fetched_on_demand(settings):
    store, graph = InMemoryStateStore(), FakeTenantGraph([], {}, metadata={("d", "b"): {"name": "copy.zip", "webUrl": "u2", "size": 60 * MIB}})
    in_scope_library(store)
    for item in ("a", "b"):
        store.upsert_items("d", {item: {"hash": "ff", "size": 60 * MIB, "generation": 1}})
        store.put_hash(f"ff_{60 * MIB}", f"d_{item}", {"siteId": "s", "driveId": "d", "itemId": item})
    store.upsert_finding("d", "a", {"siteId": "s", "name": "orig.zip", "types": ["Category"]})
    assert checks.refresh_duplicates(store, graph, NOW) == 1
    assert store.get_finding("d", "a")["types"] == ["Category", "Duplicate"]
    assert store.get_finding("d", "b")["name"] == "copy.zip"


def test_stale_hash_entries_are_dropped(settings):
    store, graph = InMemoryStateStore(), FakeTenantGraph([], {})
    in_scope_library(store)
    store.upsert_items("d", {"a": {"hash": "ff", "size": 60 * MIB}, "b": {"hash": "ee", "size": 60 * MIB}})
    for item in ("a", "b"):
        store.put_hash(f"ff_{60 * MIB}", f"d_{item}", {"siteId": "s", "driveId": "d", "itemId": item})
    assert checks.refresh_duplicates(store, graph, NOW) == 0
    assert [m for _, m in store.iter_hash_groups()] == [[("d_a", {"siteId": "s", "driveId": "d", "itemId": "a"})]]


def test_duplicates_in_an_out_of_scope_library_are_dropped_not_named(settings):
    store, graph = InMemoryStateStore(), FakeTenantGraph([], {}, metadata={("d", "b"): {"name": "copy.zip", "webUrl": "u2", "size": 60 * MIB}})
    in_scope_library(store, in_scope=False)
    for item in ("a", "b"):
        store.upsert_items("d", {item: {"hash": "ff", "size": 60 * MIB, "generation": 1}})
        store.put_hash(f"ff_{60 * MIB}", f"d_{item}", {"siteId": "s", "driveId": "d", "itemId": item})
    assert checks.refresh_duplicates(store, graph, NOW) == 0
    assert list(store.iter_findings()) == [] and list(store.iter_hash_groups()) == []


def _history(days: int, per_day: int, start: int = 100 * GIB, end=NOW.date()) -> list:
    return [[(end - timedelta(days=days - n)).isoformat(), start + n * per_day] for n in range(days)]


@pytest.mark.parametrize("history, today_growth, expected", [
    (_history(20, 30 * GIB), 32 * GIB, False),                  # a media site: 30 GB a day is its normal
    (_history(20, GIB // 10), 8 * GIB, True),                   # a quiet site: 8 GB in a day is not
    (_history(20, GIB // 10), 3 * GIB, False),                  # unusual, but below SPM_GROWTH_ANOMALY_MIN_BYTES
    (_history(10, GIB // 10), 8 * GIB, None),                   # not enough history yet
])
def test_growth_is_judged_against_the_sites_own_history(settings, history, today_growth, expected):
    result = checks.growth_anomaly(history, NOW.date(), history[-1][1] + today_growth, settings)
    assert result["IsGrowthAnomaly"] is expected and result["Growth1dBytes"] == today_growth


def test_one_odd_day_in_the_history_does_not_hide_the_next_one(settings):
    history = _history(20, GIB // 10)
    history[5][1] += 50 * GIB                                    # a single spike, later reverted
    history[6:] = [[d, b + 50 * GIB] for d, b in history[6:]]
    assert checks.growth_anomaly(history, NOW.date(), history[-1][1] + 8 * GIB, settings)["IsGrowthAnomaly"] is True


def test_growth_needs_yesterday_and_the_history_keeps_five_weeks(settings):
    gap = _history(20, GIB, end=NOW.date() - timedelta(days=2))
    assert checks.growth_anomaly(gap, NOW.date(), 200 * GIB, settings)["Growth1dBytes"] is None
    kept = checks.with_today(_history(40, GIB), NOW.date(), 7)
    assert len(kept) == checks.GROWTH_HISTORY_DAYS and kept[-1] == [NOW.date().isoformat(), 7]
    assert checks.with_today(kept, NOW.date(), 8)[-1] == [NOW.date().isoformat(), 8]          # a re-run replaces today


def _large_files(store, *items):
    in_scope_library(store)
    for item, content in items:
        store.put_hash(f"{content}_{60 * MIB}", f"d_{item}", {"siteId": "s", "driveId": "d", "itemId": item})


def test_files_whose_old_versions_are_heavy_become_findings(settings):
    versions = {("d", "a"): [{"id": "3.0", "size": GIB}] + [{"id": f"{n}.0", "size": GIB} for n in (2, 1)],
                ("d", "b"): [{"id": "2.0", "size": 60 * MIB}, {"id": "1.0", "size": 60 * MIB}]}
    store = InMemoryStateStore()
    graph = FakeTenantGraph([], {}, versions=versions, metadata={("d", "a"): {"name": "deck.pptx", "webUrl": "u", "size": GIB}})
    _large_files(store, ("a", "aa"), ("b", "bb"))
    assert checks.refresh_version_heavy(store, graph, settings, NOW) == 2
    finding = store.get_finding("d", "a")
    assert (finding["types"], finding["versionCount"], finding["versionBytes"]) == (["VersionHeavy"], 3, 2 * GIB)  # the newest is the file
    assert store.get_finding("d", "b") is None
    row = [r for r in checks.findings_rows(store, NOW) if r["FindingType"] == "VersionHeavy"]
    assert [(r["FileName"], r["VersionCount"], r["VersionBytes"]) for r in row] == [("deck.pptx", 3, 2 * GIB)]
    assert set(row[0]) <= set(schema()["SPM_Findings_CL"])


def test_version_checks_read_a_file_again_only_when_needed(settings):
    store = InMemoryStateStore()
    graph = FakeTenantGraph([], {}, versions={("d", "a"): [{"size": GIB}] * 4, ("d", "b"): [{"size": MIB}] * 2},
                            metadata={("d", "a"): {"name": "deck.pptx", "size": GIB}})
    store.upsert_finding("d", "a", {"siteId": "s", "name": "deck.pptx", "types": ["LargeFile"]})
    _large_files(store, ("a", "aa"), ("b", "bb"))
    checks.refresh_version_heavy(store, graph, settings, NOW)
    assert checks.refresh_version_heavy(store, graph, settings, NOW) == 0               # nothing changed
    assert checks.refresh_version_heavy(store, graph, settings, NOW + timedelta(days=8)) == 1   # flagged: weekly
    graph.versions[("d", "a")] = [{"size": GIB}]                                           # trimmed by an admin
    checks.refresh_version_heavy(store, graph, settings, NOW + timedelta(days=16))
    assert store.get_finding("d", "a")["types"] == ["LargeFile"]                           # its other flags stay
    store.put_hash(f"bb2_{60 * MIB}", "d_b", {"siteId": "s", "driveId": "d", "itemId": "b"})  # new content
    store.delete_hash(f"bb_{60 * MIB}", "d_b")
    graph.version_calls.clear()
    checks.refresh_version_heavy(store, graph, settings, NOW + timedelta(days=17))
    assert graph.version_calls == [("d", "b")]


def test_version_checks_are_capped_never_read_first_and_cleaned_up(settings):
    store = InMemoryStateStore()
    graph = FakeTenantGraph([], {}, versions={("d", i): [{"size": MIB}] for i in "abc"})
    _large_files(store, ("a", "aa"), ("b", "bb"), ("c", "cc"))
    capped = replace(settings, version_file_checks=2)
    assert checks.refresh_version_heavy(store, graph, capped, NOW) == 2
    assert checks.refresh_version_heavy(store, graph, capped, NOW) == 1                   # the third one, next day
    store.delete_hash(f"cc_{60 * MIB}", "d_c")                                             # deleted
    store.upsert_finding("d", "c", {"siteId": "s", "types": ["VersionHeavy"], "versionCount": 9, "versionBytes": 9})
    checks.refresh_version_heavy(store, graph, capped, NOW)
    assert "d_c" not in store.version_checks() and store.get_finding("d", "c") is None


def test_reconciliation_spreads_libraries_over_the_cycle():
    store = InMemoryStateStore()
    for i in range(300):
        store.put_drive({"driveId": f"b!{i}", "siteId": "s", "status": READY})
    total = sum(checks.schedule_reconciliation(store, NOW.replace(day=d), 30) for d in range(1, 31))
    assert total == 300                                                       # every library exactly once per cycle


def test_cli_reset_marks_libraries_for_resync(capsys):
    store = InMemoryStateStore()
    store.put_site({"siteId": "s1", "url": PILOT})
    store.put_drive({"driveId": "b!d1", "siteId": "s1", "status": READY})
    store.put_drive({"driveId": "b!d2", "siteId": "s2", "status": READY})
    assert cli.main(["reset-delta", "--site", PILOT + "/"], store=store) == 0
    assert store.get_drive("b!d1")["pendingReset"] == "manual" and "pendingReset" not in store.get_drive("b!d2")
    assert cli.main(["status"], store=store) == 0
    assert "ready 2" in capsys.readouterr().out


# ---------------------------------------------------------------- whole sites: subsites included

MEDIA = "https://contoso.sharepoint.com/teams/media"
WHOLE_SITES = SITES + [
    {"id": "s4", "webUrl": MEDIA, "displayName": "Media", "isPersonalSite": False},
    {"id": "s4a", "webUrl": MEDIA + "/archive", "displayName": "Archive", "isPersonalSite": False},  # a subsite in getAllSites
]
WHOLE_DRIVES = {**DRIVES, "s4": [{"id": "b!d4", "name": "Documents", "driveType": "documentLibrary"}],
                "s4a": [{"id": "b!d4a", "name": "Documents", "driveType": "documentLibrary"}],
                "s4b": [{"id": "b!d4b", "name": "Footage", "driveType": "documentLibrary"}]}
WEBS = {"s4": [{"id": "s4a", "webUrl": MEDIA + "/archive"}], "s4a": [{"id": "s4b", "webUrl": MEDIA + "/archive/2019"}]}


@pytest.fixture
def whole(env):
    scanner, store, sink, _ = env
    scanner.settings = replace(scanner.settings, site_allowlist=(MEDIA,))
    scanner.graph = FakeTenantGraph(WHOLE_SITES, WHOLE_DRIVES, {
        "start:b!d4": page([root_item(), file_item("m1", "Interview.mxf", BIG_VIDEO)], delta_link="delta:d4"),
        "start:b!d4a": page([root_item()], delta_link="delta:d4a"),
        "start:b!d4b": page([root_item(), file_item("m2", "Old.mov", BIG_VIDEO)], delta_link="delta:d4b"),
    }, webs=WEBS)
    return scanner, store, sink, scanner.graph


def test_a_site_in_scope_is_scanned_whole_subsites_included(whole):
    scanner, store, sink, graph = whole
    row = scanner.hourly()
    media = {d["driveId"]: d for d in store.list_drives() if d["siteId"] == "s4"}
    assert set(media) == {"b!d4", "b!d4a", "b!d4b"}                             # every library, subsites included
    assert media["b!d4b"]["web"] == MEDIA + "/archive/2019" and all(d["status"] == READY for d in media.values())
    assert {i for _, i, _ in store.iter_findings()} == {"m1", "m2"}
    assert store.get_site("s4a") is None                                        # the subsite isn't a site of its own
    assert row["Probes"]["stats"]["subsitesInSites"] == 1


def test_subsite_libraries_are_reported_with_their_site(whole):
    scanner, store, sink, graph = whole
    scanner.daily()
    libraries = [r for r in sink.rows["SPM_Libraries_CL"] if r["SiteId"] == "s4"]
    subsite = [r for r in libraries if r.get("SubsiteUrl")]
    assert {r["SubsiteUrl"] for r in subsite} == {MEDIA + "/archive", MEDIA + "/archive/2019"}
    assert all(r["VersionPolicyMode"] == "subsite" for r in subsite)          # version settings: top-level site only
    media = next(r for r in sink.rows["SPM_Sites_CL"] if r["SiteId"] == "s4")
    assert media["LibraryCount"] == 3 and media["VersionOverheadSource"] == "estimate"
    all_rows_match_schema(sink)


def test_an_exclusion_covers_the_whole_site_collection(whole):
    scanner, store, sink, graph = whole
    scanner.settings = replace(scanner.settings, site_allowlist=(), site_exclude=(MEDIA,))
    scanner.hourly()
    assert store.get_site("s4")["inScope"] is False and store.get_site("s4a") is None
    assert not any(d["siteId"] == "s4" for d in store.list_drives())


def test_a_site_with_too_many_subsites_is_scanned_in_part_without_losing_libraries(whole, monkeypatch):
    scanner, store, sink, graph = whole
    from spm import graph as graph_module
    monkeypatch.setattr("spm.runs.site_drives", lambda g, s: graph_module.site_drives(g, s, max_subsites=1))
    store.put_drive({"driveId": "b!d4b", "siteId": "s4", "name": "Footage", "status": READY, "web": MEDIA + "/archive/2019"})
    row = scanner.hourly()
    assert "subsites, the libraries of the rest aren't scanned" in row["Notes"]
    assert store.get_drive("b!d4b")["status"] != "gone"                         # not listed this time, but not gone


def test_the_tenant_total_counts_a_whole_site_once_and_an_exclusion_link_covers_it(env):
    scanner, store, sink, graph = env
    scanner.settings = replace(scanner.settings, pilot_probes=False)
    graph.sites = SITES + [{"id": "contoso.sharepoint.com,c4,w4", "webUrl": MEDIA, "displayName": "Media"},
                           {"id": "contoso.sharepoint.com,c4,w5", "webUrl": MEDIA + "/archive", "displayName": "Archive"}]
    scanner.sp.usage_by_url[MEDIA] = {"Storage": str(5 * GIB)}
    scanner.daily()
    tenant = sink.rows["SPM_Tenant_CL"][-1]
    assert (tenant["UsedBytes"], tenant["SitesRead"]) == (25 * GIB, 3)         # pilot 10 + other 10 + media 5, once
    assert MEDIA + "/archive" not in scanner.sp.usage_calls
    excluded = site_from_link(MEDIA + "/archive/SitePages/Home.aspx", "contoso.sharepoint.com")
    scanner.settings = replace(scanner.settings, site_exclude=(excluded,))
    scanner.sp.usage_calls.clear()
    scanner.daily()
    tenant = sink.rows["SPM_Tenant_CL"][-1]
    assert (tenant["UsedBytes"], tenant["SitesExcluded"]) == (20 * GIB, 1) and MEDIA not in scanner.sp.usage_calls


def test_the_daily_site_row_shows_every_file_by_type(env):
    scanner, store, sink, graph = env
    scanner.hourly()
    scanner.daily()
    row = next(r for r in sink.rows["SPM_Sites_CL"] if r["SiteId"] == "s1")
    assert row["FilesByType"] == {"video": {"files": 1, "bytes": BIG_VIDEO}, "documents": {"files": 1, "bytes": 2 * MIB}}
    assert row["TopExtensions"] == [{"ext": "mov", "type": "video", "files": 1, "bytes": BIG_VIDEO},
                                    {"ext": "docx", "type": "documents", "files": 1, "bytes": 2 * MIB}]
    assert next(r for r in sink.rows["SPM_Libraries_CL"] if r["SiteId"] == "s1")["FileCount"] == 2
    all_rows_match_schema(sink)


def test_file_types_wait_until_every_library_has_them():
    complete = {"types": {"pdf": [1, 5]}, "extensions": {"pdf": [1, 5]}}
    assert checks.file_types([complete, {"files": 3}]) == (None, None)        # one library predates file types
    assert checks.file_types([]) == ({}, [])                                  # an empty site has none


def test_daily_checks_go_to_the_sites_checked_longest_ago_then_the_biggest():
    from spm.runs import check_order
    sites = [{"siteId": "small-new"}, {"siteId": "big-new"},
             {"siteId": "checked-today", "lastChecked": "2026-10-26T02:30:00+00:00"},
             {"siteId": "checked-yesterday", "lastChecked": "2026-10-25T02:30:00+00:00"},
             {"siteId": "unknown-size"}]
    usage = {"small-new": {"Storage": "10"}, "big-new": {"Storage": "9000000000000"},
             "checked-today": {"Storage": "99999999999999"}, "checked-yesterday": {"Storage": "1"}}
    order = [s["siteId"] for s in check_order(sites, usage)]
    assert order == ["big-new", "small-new", "unknown-size", "checked-yesterday", "checked-today"]


def test_the_daily_run_records_when_each_site_was_checked(env):
    scanner, store, sink, graph = env
    scanner.daily()
    assert store.get_site("s1")["lastChecked"] == NOW.isoformat()
    assert "lastChecked" not in store.get_site("s2")                          # out of scope: never checked


def test_a_category_floor_keeps_small_media_files_out_of_the_findings(env):
    scanner, store, sink, graph = env
    scanner.settings = replace(scanner.settings, category_min_bytes=100 * MIB)
    scanner.hourly()
    scanner.hourly()                                                         # Backup.zip, 80 MiB, arrives
    assert [i for _, i, _ in store.iter_findings()] == ["v1"]                # the 3 GiB video only
    assert not sink.rows.get("SPM_FileEvents_CL")                             # nor a file event with its name


def test_raising_the_category_floor_removes_older_small_findings_and_their_names(env):
    scanner, store, sink, graph = env
    scanner.hourly()
    scanner.hourly()
    assert {i for _, i, _ in store.iter_findings()} == {"v1", "n1"}          # flagged before the floor
    store.upsert_finding("b!d1", "x1", {"siteId": "s1", "name": "Take.wav", "size": 60 * MIB,
                                         "types": ["Category", "Duplicate"]})
    scanner.settings = replace(scanner.settings, category_min_bytes=100 * MIB)
    row = scanner.daily()
    assert store.get_finding("b!d1", "n1") is None                           # name and link gone
    assert store.get_finding("b!d1", "x1")["types"] == ["Duplicate"]         # other findings stay
    assert store.get_finding("b!d1", "v1")["types"] == ["Category", "LargeFile"]
    assert row["Probes"]["stats"]["smallCategoryDropped"] == 2


def _with_the_real_guard(sp):
    """The fake SharePoint client, refusing what the real guard refuses, as the real client does."""
    from spm.http import ReadOnlyViolation, sharepoint_path_allowed
    from urllib.parse import urlsplit
    for name, suffix in (("usage", "/_api/site/usage"), ("web", "/_api/web"), ("site", "/_api/site")):
        original = getattr(sp, name)
        def guarded(url, *a, _original=original, _suffix=suffix, **k):
            if not sharepoint_path_allowed(urlsplit(url).path.rstrip("/") + _suffix):
                raise ReadOnlyViolation(f"refused: {url}")
            return _original(url, *a, **k)
        setattr(sp, name, guarded)


HUB = "https://contoso.sharepoint.com/sites/contenttypehub"
SEARCH = "https://contoso.sharepoint.com/search"


def test_scanning_every_site_leaves_out_the_sites_the_guard_never_reads(env):
    scanner, store, sink, graph = env
    graph.sites = SITES + [{"id": "contoso.sharepoint.com,c4,w5", "webUrl": HUB, "displayName": "Content type hub", "isPersonalSite": False},
                           {"id": "contoso.sharepoint.com,c3,w4", "webUrl": SEARCH, "displayName": "Search", "isPersonalSite": False}]
    scanner.settings = replace(scanner.settings, site_allowlist=())                 # every site
    graph.script["start:b!d2"] = page([root_item()], delta_link="delta:d2")
    _with_the_real_guard(scanner.sp)
    assert scanner.hourly()["Status"] == "Succeeded"
    assert scanner.daily()["Status"] == "Succeeded"
    hub = store.get_site("contoso.sharepoint.com,c4,w5")
    assert hub["inScope"] is False and "url" not in hub and "title" not in hub
    assert store.get_site("contoso.sharepoint.com,c3,w4") is None              # /search: read with the root site
    assert store.get_site("s2")["inScope"] is True                            # an ordinary site is scanned
    notes = " ".join(r["Notes"] or "" for r in sink.rows["SPM_RunLog_CL"])
    assert f"the read-only guard never reads it: {HUB}" in notes


def test_a_site_stored_in_scope_before_the_rule_is_taken_out_on_the_next_run(env):
    scanner, store, sink, graph = env
    scanner.hourly()                                                         # discovery is now cached
    store.put_site({"siteId": "hub", "url": HUB, "title": "Content type hub", "inScope": True})
    _with_the_real_guard(scanner.sp)
    assert scanner.hourly()["Status"] == "Succeeded"
    assert store.get_site("hub")["inScope"] is False and "url" not in store.get_site("hub")


def test_a_known_site_that_enters_the_scope_gets_its_libraries_listed_at_once(env):
    scanner, store, sink, graph = env
    graph.script["start:b!d2"] = page([root_item()], delta_link="delta:d2")
    scanner.hourly()                                                         # s2 known, out of scope
    assert store.get_site("s2")["inScope"] is False
    assert {d["driveId"] for d in store.list_drives()} == {"b!d1"}
    scanner.settings = replace(scanner.settings, site_allowlist=())         # every site, as after the pilot
    store.put_site({**store.get_site("s2"), "inScope": True,
                    "url": "https://contoso.sharepoint.com/sites/other"})    # as a discovery would store it
    row = scanner.hourly()                                                   # discovery still cached
    assert row["Status"] == "Succeeded"
    assert "b!d2" in {d["driveId"] for d in store.list_drives()}
    assert store.get_site("s2")["drivesListed"] == NOW.isoformat()
    listings = graph.site_listings
    scanner.hourly()
    assert graph.site_listings == listings                                    # listed once, not every run


def test_file_events_sent_during_a_run_are_not_sent_again_at_its_end(env, monkeypatch):
    scanner, store, sink, graph = env
    scanner.hourly()                                                         # baseline: no file events
    monkeypatch.setattr("spm.context.FILE_EVENT_BUFFER", 1)                  # every event goes out as it is recorded
    scanner.hourly()
    events = sink.rows["SPM_FileEvents_CL"]
    assert [(e["EventType"], e["ItemId"]) for e in events] == [("Created", "n1")]


@pytest.mark.parametrize("status", ["recentlyArchived", "fullyArchived", "reactivating"])
def test_discovery_skips_archived_sites_in_hourly_and_daily_runs(env, status):
    scanner, store, sink, graph = env
    graph.sites = [{**graph.sites[0], "siteCollection": {"archivalDetails": {"archiveStatus": status}}}]
    hourly = scanner.hourly()
    daily = scanner.daily()
    assert graph.calls == [] and scanner.sp.usage_calls == [] and list(store.list_drives()) == []
    for run in (hourly, daily):
        assert run["Status"] == "Succeeded" and run["LibrariesFailed"] == 0
        assert run["Probes"]["stats"]["archivedSitesSkipped"] == 1
    marker = sink.rows["SPM_Sites_CL"][-1]
    assert marker["ArchiveStatus"] == status and marker["SiteUrl"] == PILOT
    assert "SnapshotDate" not in marker
    all_rows_match_schema(sink)


def test_423_for_confirmed_archive_skips_and_reactivation_resumes(env):
    scanner, store, sink, graph = env
    scanner.hourly()
    cursor = store.get_drive("b!d1")["cursor"]
    next_delta = graph.script[cursor]
    graph.script[cursor] = HttpError(423, cursor)
    graph.archive_states["s1"] = "fullyArchived"
    run = scanner.hourly()
    assert run["Status"] == "Succeeded" and run["LibrariesFailed"] == 0
    assert store.get_drive("b!d1")["cursor"] == cursor
    assert graph.archive_calls == ["s1"]
    assert sink.rows["SPM_Sites_CL"][-1]["ArchiveStatus"] == "fullyArchived"

    graph.sites = []  # archived sites need not be in the discovery feed
    graph.archive_states["s1"] = "reactivating"
    scanner.hourly()
    assert graph.calls.count((cursor, False)) == 1
    assert sink.rows["SPM_Sites_CL"][-1]["ArchiveStatus"] == "reactivating"

    graph.archive_states["s1"] = "active"
    graph.script[cursor] = next_delta
    assert scanner.hourly()["LibrariesProcessed"] == 1
    assert sink.rows["SPM_Sites_CL"][-1]["ArchiveStatus"] == "active"


@pytest.mark.parametrize("status", [None, "active", HttpError(403, "site metadata")])
def test_unconfirmed_423_remains_a_library_failure(env, status):
    scanner, store, sink, graph = env
    graph.script["start:b!d1"] = HttpError(423, "library")
    graph.archive_states["s1"] = status
    row = scanner.hourly()
    assert row["Status"] == "Partial" and row["LibrariesFailed"] == 1
    assert store.get_site("s1").get("archiveStatus") is None


def test_daily_discovers_a_known_site_archived_outside_the_feed(env):
    scanner, store, sink, graph = env
    scanner.hourly()
    graph.sites = []
    graph.archive_states["s1"] = "fullyArchived"
    scanner.sp.usage_calls.clear()
    run = scanner.daily()
    assert run["Probes"]["stats"]["archivedSitesSkipped"] == 1
    assert scanner.sp.usage_calls == []
    assert store.get_site("s1")["archiveStatus"] == "fullyArchived"
    assert sink.rows["SPM_Tenant_CL"][-1]["SitesNotRead"] == 1


def test_admin_confirmed_archive_is_skipped_without_graph_confirmation(env):
    scanner, store, sink, graph = env
    scanner.hourly()
    scanner.settings = replace(scanner.settings, site_archived=(PILOT,))
    graph.calls.clear()
    run = scanner.hourly()
    assert run["Status"] == "Succeeded" and run["Probes"]["stats"]["archivedSitesSkipped"] == 1
    assert graph.calls == [] and graph.archive_calls == []
    assert sink.rows["SPM_Sites_CL"][-1]["ArchiveStatus"] == "configuredArchived"
    scanner.settings = replace(scanner.settings, site_archived=())
    graph.archive_states["s1"] = "active"
    assert scanner.hourly()["LibrariesProcessed"] == 1
    assert sink.rows["SPM_Sites_CL"][-1]["ArchiveStatus"] == "active"


def test_archive_inventory_is_read_before_scanning_and_reactivation_resumes(env):
    scanner, store, sink, graph = env
    scanner.settings = replace(scanner.settings, archive_inventory=True)
    store.inventory = {"capturedAt": NOW.isoformat(), "sites": {PILOT: "inventoryArchived"}}
    run = scanner.hourly()
    assert run["Status"] == "Succeeded"
    assert run["Probes"]["stats"]["archivedSitesSkipped"] == 1
    assert graph.calls == []
    assert sink.rows["SPM_Sites_CL"][-1]["ArchiveStatus"] == "inventoryArchived"

    store.inventory["sites"][PILOT] = "inventoryReactivating"
    scanner.hourly()
    assert graph.calls == []
    assert sink.rows["SPM_Sites_CL"][-1]["ArchiveStatus"] == "inventoryReactivating"

    store.inventory = None
    run = scanner.hourly()
    assert graph.calls == []
    assert run["Probes"]["stats"]["archiveInventoryUnhealthy"] == 1
    assert run["Status"] == "Succeeded"

    store.inventory = {"capturedAt": NOW.isoformat(), "sites": {}}
    assert scanner.hourly()["LibrariesProcessed"] == 1
    assert sink.rows["SPM_Sites_CL"][-1]["ArchiveStatus"] == "active"


@pytest.mark.parametrize("scheduled", [False, True], ids=["manual", "scheduled"])
def test_old_archive_inventory_keeps_verified_sites_and_flags_only_scheduled_sync(env, scheduled):
    scanner, store, _, graph = env
    scanner.settings = replace(scanner.settings, archive_inventory=True, archive_inventory_scheduled=scheduled)
    store.inventory = {"capturedAt": (NOW - timedelta(hours=3)).isoformat(), "sites": {PILOT: "inventoryArchived"}}
    run = scanner.hourly()
    assert graph.calls == []
    assert run["Status"] == "Succeeded"
    assert run["Probes"]["archiveInventoryCapturedAt"] == store.inventory["capturedAt"]
    assert run["Probes"]["stats"].get("archiveInventoryUnhealthy", 0) == int(scheduled)
    assert run["Probes"]["stats"]["archivedSitesSkipped"] == 1


@pytest.mark.parametrize("age_days, warned", [(6, False), (8, True)], ids=["recent", "too-old"])
def test_a_manual_inventory_older_than_the_chosen_age_is_flagged(env, age_days, warned):
    scanner, store, _, _ = env
    scanner.settings = replace(scanner.settings, archive_inventory=True, archive_inventory_max_age_days=7)
    store.inventory = {"capturedAt": (NOW - timedelta(days=age_days)).isoformat(), "sites": {PILOT: "inventoryArchived"}}
    run = scanner.hourly()
    assert run["Probes"]["stats"].get("archiveInventoryUnhealthy", 0) == int(warned)
    assert run["Probes"]["stats"]["archivedSitesSkipped"] == 1   # an old inventory still applies


def test_findings_of_a_long_archived_site_are_deleted_and_its_libraries_resync_on_return():
    from spm.checks import purge_long_archived
    from spm.state import InMemoryStateStore

    store = InMemoryStateStore()
    store.put_site({"siteId": "s1", "inScope": True, "archiveStatus": "fullyArchived"})
    store.put_site({"siteId": "s2", "inScope": True, "archiveStatus": "active"})
    store.put_drive({"driveId": "d1", "siteId": "s1", "status": "ready"})
    store.put_drive({"driveId": "d2", "siteId": "s2", "status": "ready"})
    store.upsert_finding("d1", "i1", {"name": "film.mov"})
    store.upsert_finding("d2", "i2", {"name": "kept.mov"})

    assert purge_long_archived(store, NOW, 90) == 0                       # first seen archived: the clock starts
    assert store.get_site("s1")["archivedSince"] == NOW.isoformat()
    assert purge_long_archived(store, NOW + timedelta(days=90), 90) == 0  # not over the limit yet
    assert purge_long_archived(store, NOW + timedelta(days=91), 90) == 1
    assert store.get_finding("d1", "i1") is None and store.get_finding("d2", "i2") is not None
    assert store.get_drive("d1")["pendingReset"] == "archived" and "pendingReset" not in store.get_drive("d2")

    site = store.get_site("s1")
    site["archiveStatus"] = "active"                                      # reactivated: the clock is cleared
    store.put_site(site)
    purge_long_archived(store, NOW + timedelta(days=92), 90)
    assert "archivedSince" not in store.get_site("s1")
