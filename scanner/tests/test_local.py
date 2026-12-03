"""The local test runner: real engine, in-memory state, a terminal report, nothing emitted."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from azure.core.exceptions import ClientAuthenticationError

from spm.config import MIB, Settings
from spm.http import GRAPH_SCOPE, AccessDenied
from spm.local import DelegatedTokens, _old_versions_note, _storage_lines, format_report, local_run
from spm.probes import _policy_sample, storage_by_library

from .conftest import NOW
from .fakes import BIG_VIDEO, FakeSharePoint, FakeTenantGraph, file_item, page, root_item

URL = "https://contoso.sharepoint.com/sites/pilot"


class LocalGraph(FakeTenantGraph):
    def site_by_url(self, url):
        if url.endswith("/nope"):
            raise AccessDenied(403, url, "denied")
        return {"id": "s1", "webUrl": URL, "displayName": "Pilot"}


@pytest.fixture
def run():
    graph = LocalGraph([], {"s1": [{"id": "b!d1", "name": "Documents", "driveType": "documentLibrary"}]}, {
        "start:b!d1": page([root_item(), file_item("v1", "Concert.mov", BIG_VIDEO), file_item("d1", "Notes.docx", 2 * MIB)],
                           delta_link="delta:1"),
        "delta:1": page([], delta_link="delta:2"),
    }, quotas={"s1": {"used": 4 * 1024**3}})
    sp = FakeSharePoint(usage={"Storage": str(4 * 1024**3)},
                        libraries=[{"Id": "L", "Title": "Documents", "EnableVersioning": True, "MajorVersionLimit": 10, "ItemCount": 2}],
                        metrics={"L": {"TotalSize": str(4 * 1024**3), "TotalFileStreamSize": str(3 * 1024**3)}})
    settings = Settings(tenant_host="contoso.sharepoint.com", site_allowlist=(URL,), pilot_probes=True)
    ticks = iter(range(0, 100_000, 6))
    return local_run([URL, "https://contoso.sharepoint.com/sites/nope"], settings, graph, sp, now=NOW,
                     clock=lambda: float(next(ticks)))


def test_local_run_reports_sites_findings_and_probes(run):
    assert len(run["sites"]) == 1 and run["errors"] == ["https://contoso.sharepoint.com/sites/nope: no access (403). Are you a member of this site?"]
    site = run["sites"][0]
    assert site["row"]["FileCount"] == 2 and "OwnerCount" not in site["row"]
    assert site["libraries"][0]["IsVersionCompliant"] is True
    assert [f["name"] for f in site["findings"]] == ["Concert.mov"]
    assert run["probes"]["sites"][0]["p1_spRestAccess"] is True
    assert run["run"]["items"] == 3 and run["run"]["outcomes"] == {"done": 1}
    assert run["run"]["incremental"] == {"done": 1}                          # the saved delta link was followed once
    assert "Incremental    1 done (each finished library re-read once with its saved delta link)" in format_report(run)


def test_report_is_readable_and_lists_files_only_when_asked(run):
    text = format_report(run)
    assert "Pilot (" in text and "type video: 1 file, 3.0 GB" in text and "Concert.mov" not in text
    assert "Nothing was written to disk or sent anywhere." in text
    assert "Concert.mov" in format_report(run, show_files=5)


def test_report_shows_control_characters_in_names_as_question_marks(run):
    finding = run["sites"][0]["findings"][0]
    finding["name"] = "Concert\x1b]0;owned\x07\x1b[2J\u202egpj.exe\r\nfake line.mov"
    text = format_report(run, show_files=5)
    assert "\x1b" not in text and "\x07" not in text and "\u202e" not in text and "\r" not in text
    assert "Concert?]0;owned??[2J?gpj.exe??fake line.mov" in text


def test_storage_by_library_includes_hidden_libraries_and_survives_one_failure():
    sp = FakeSharePoint(
        all_libraries=[{"Id": "L1", "Title": "Documents", "EntityTypeName": "Shared_x0020_Documents", "Hidden": False},
                       {"Id": "L2", "Title": "Preservation Hold Library", "EntityTypeName": "PreservationHoldLibrary", "Hidden": True},
                       {"Id": "L3", "Title": "Locked", "EntityTypeName": "Locked", "Hidden": False}],
        metrics={"L1": {"TotalSize": "300", "TotalFileStreamSize": "100", "TotalFileCount": "5", "AdditionalFileStreamSize": "0"},
                 "L2": {"TotalSize": "900", "TotalFileStreamSize": "900", "TotalFileCount": "40"},
                 "L3": AccessDenied(403, "L3", "denied")})
    rows = storage_by_library(sp, URL)
    assert [(r["title"], r["totalBytes"], r["error"]) for r in rows] == [
        ("Preservation Hold Library", 900, None), ("Documents", 300, None), ("Locked", None, "denied (403)")]
    assert rows[0]["hidden"] and rows[0]["preservationHold"] and rows[0]["system"]
    text = "\n".join(_storage_lines({"ok": True, "value": rows}, 1200))
    assert "[hidden, Preservation Hold Library]" in text and "Locked" in text and "not readable (denied (403))" in text
    assert _storage_lines({"ok": False, "error": "denied (403)"}, None) == ["  By library     not readable (denied (403))"]


def test_old_versions_note_skips_near_empty_libraries():
    gib = 1024**3
    assert _old_versions_note({"StorageBytes": 4096, "VersionBytes": 4096}) == ""         # a near-empty library
    assert _old_versions_note({"StorageBytes": None, "VersionBytes": None}) == ""
    assert _old_versions_note({"StorageBytes": 200 * gib, "VersionBytes": 180 * gib, "IsVersionHeavy": True}) == \
        "   old versions 180.0 GB of 200.0 GB (90%)  ⚠ most of the space"


def test_version_policy_sample_prefers_an_ordinary_library():
    libraries = [{"EntityTypeName": "SiteAssets", "VersionPolicies": {"DefaultTrimMode": 1}},
                 {"EntityTypeName": "Shared_x0020_Documents", "VersionPolicies": {"DefaultTrimMode": 0}}]
    assert _policy_sample({"ok": True, "value": libraries}) == "{'DefaultTrimMode': 0}"
    assert _policy_sample({"ok": True, "value": [{"EntityTypeName": "Shared_x0020_Documents"}]}) == "not returned"
    assert _policy_sample({"ok": False, "error": "http 400"}) is None


def test_report_formats_rest_numbers_and_the_recycle_bin(run):
    assert run["probes"]["sites"][0]["p5_restUsageStorage"] == 4 * 1024**3   # text from REST, a number in the report
    text = format_report(run)
    assert "4.0 GB vs 4.0 GB" in text
    assert "Owners" not in text
    assert "Recycle bins   first stage 0.0 GB (0 items), second stage 0.0 GB (0 items)" in text
    assert "Old versions   1.0 GB (SharePoint's storage figures per library)   0 libraries flagged" in text
    assert "Documents: manual 10 (ok)   old versions 1.0 GB of 4.0 GB (25%)" in text


def test_delegated_tokens_map_audiences_and_remember_refusals():
    calls = []

    class Credential:
        def get_token(self, *scopes):
            calls.append(scopes)
            if scopes[0].startswith("https://contoso.sharepoint.com"):
                raise ClientAuthenticationError("AADSTS65002: consent between first party apps not configured")
            return SimpleNamespace(token="t", expires_on=9_999_999_999)

    tokens = DelegatedTokens(Credential(), "contoso.sharepoint.com")
    assert tokens.token(GRAPH_SCOPE) == "t"
    assert calls[0] == ("https://graph.microsoft.com/Sites.Read.All",)
    for _ in range(2):
        with pytest.raises(AccessDenied):
            tokens.token("https://contoso.sharepoint.com/.default")
    assert len(calls) == 2                                   # refused once, not prompted again
    assert "AADSTS65002" in tokens.failed["sharepoint"]


def test_cli_rejects_onedrive_and_mixed_tenants(capsys):
    from spm import __main__ as cli

    assert cli.main(["local-run", "--site", "https://contoso-my.sharepoint.com/personal/x"]) == 2
    assert cli.main(["local-run", "--site", "https://a.sharepoint.com/sites/x", "--site", "https://b.sharepoint.com/sites/y"]) == 2


def test_app_only_run_needs_the_test_app_and_tenant(capsys):
    from spm import __main__ as cli

    assert cli.main(["local-run", "--site", URL, "--app-certificate", "test.pem"]) == 2
    assert cli.main(["local-run", "--site", URL, "--app-certificate", "test.pem", "--client-id", "app"]) == 2
    assert "--client-id" in capsys.readouterr().err


def test_app_only_run_signs_in_with_the_certificate_and_says_so(monkeypatch, capsys):
    import azure.identity

    from spm import __main__ as cli
    from spm import local

    made = []

    class FakeCertificate:
        def __init__(self, tenant_id, client_id, certificate_path=None):
            made.append((tenant_id, client_id, certificate_path))

        def get_token(self, scope):
            return SimpleNamespace(token=f"t:{scope}", expires_on=9_999_999_999)

    seen = {}

    def fake_run(urls, settings, graph, sp, *, now, http):
        seen["token"] = http._tokens.token(GRAPH_SCOPE)
        return {"sites": [], "errors": []}

    monkeypatch.setattr(azure.identity, "CertificateCredential", FakeCertificate)
    monkeypatch.setattr(local, "local_run", fake_run)
    monkeypatch.setattr(local, "format_report", lambda report, *, show_files, app_only: f"app_only={app_only}")
    cli.main(["local-run", "--site", URL, "--app-certificate", "test.pem", "--client-id", "app",
              "--tenant-id", "contoso.onmicrosoft.com"])

    assert made == [("contoso.onmicrosoft.com", "app", "test.pem")]
    assert seen["token"] == f"t:{GRAPH_SCOPE}"                  # the scanner's own .default scope, not delegated ones
    assert "app_only=True" in capsys.readouterr().out


def test_app_only_sign_in_failure_stops_the_run(monkeypatch, capsys):
    import azure.identity

    from spm import __main__ as cli

    class BrokenCertificate:
        def __init__(self, *args, **kwargs):
            raise ValueError("Failed to load certificate")

    monkeypatch.setattr(azure.identity, "CertificateCredential", BrokenCertificate)
    assert cli.main(["local-run", "--site", URL, "--app-certificate", "x.pem", "--client-id", "app", "--tenant-id", "t"]) == 2
    assert "App-only sign-in failed" in capsys.readouterr().err


def test_report_says_which_access_the_run_used(run):
    assert "your own access" in format_report(run)
    assert "app-only access as the test app" in format_report(run, app_only=True)


def test_local_run_reads_the_libraries_of_subsites_too():
    graph = LocalGraph([], {"s1": [{"id": "b!d1", "name": "Documents", "driveType": "documentLibrary"}],
                            "w1": [{"id": "b!w1", "name": "Documents", "driveType": "documentLibrary"}]}, {
        "start:b!d1": page([root_item()], delta_link="delta:1"), "delta:1": page([], delta_link="delta:2"),
        "start:b!w1": page([root_item(), file_item("v9", "Raw.mxf", BIG_VIDEO)], delta_link="delta:w1"),
        "delta:w1": page([], delta_link="delta:w2"),
    }, webs={"s1": [{"id": "w1", "webUrl": URL + "/Archive"}]})
    sp = FakeSharePoint(libraries=[{"Id": "L", "Title": "Documents", "EnableVersioning": True, "MajorVersionLimit": 10}])
    settings = Settings(tenant_host="contoso.sharepoint.com", site_allowlist=(URL,), pilot_probes=True)
    ticks = iter(range(0, 100_000, 6))
    report = local_run([URL], settings, graph, sp, now=NOW, clock=lambda: float(next(ticks)))
    site = report["sites"][0]
    assert [f["name"] for f in site["findings"]] == ["Raw.mxf"]                 # found in the subsite's library
    assert site["row"]["LibraryCount"] == 2
    assert "Documents in subsite https://contoso.sharepoint.com/sites/pilot/archive: files scanned" in format_report(report)
