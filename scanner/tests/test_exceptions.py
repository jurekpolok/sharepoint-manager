"""Approved exceptions (check C4): loading is strict, and only covered findings are marked approved."""

from __future__ import annotations

import json
from datetime import date

import pytest

from spm import checks, exceptions
from spm.state import InMemoryStateStore

from .conftest import NOW

HOST = "contoso.sharepoint.com"
MEDIA = f"https://{HOST}/sites/media"
TODAY = NOW.date()
RAW_VIDEO = {"site": f"{MEDIA}/Raw%20footage/Forms/AllItems.aspx", "library": "Raw footage", "findings": ["Category"],
             "categories": ["video"], "reason": "Camera masters until the season is edited", "change": "CHG0012345",
             "expires": "2027-06-30"}


def load(tmp_path, *entries):
    path = tmp_path / "exceptions.json"
    path.write_text(json.dumps({"exceptions": list(entries)}))
    return exceptions.load(HOST, TODAY, path)


def test_no_file_set_means_no_exceptions_and_a_missing_file_stops_the_run(tmp_path):
    assert exceptions.load(HOST, TODAY) == () and exceptions.load(HOST, TODAY, "  ") == ()
    with pytest.raises(FileNotFoundError):
        exceptions.load(HOST, TODAY, tmp_path / "missing.json")


def test_only_covered_findings_are_marked_approved(tmp_path):
    approvals = load(tmp_path, RAW_VIDEO)
    store = InMemoryStateStore()
    store.put_site({"siteId": "s", "url": MEDIA, "inScope": True})
    store.put_drive({"driveId": "raw", "siteId": "s", "name": "Raw footage", "status": "ready"})
    store.put_drive({"driveId": "docs", "siteId": "s", "name": "Documents", "status": "ready"})
    store.upsert_finding("raw", "v", {"siteId": "s", "category": "video", "types": ["Category", "LargeFile"]})
    store.upsert_finding("raw", "z", {"siteId": "s", "category": "archive", "types": ["Category"]})
    store.upsert_finding("docs", "v", {"siteId": "s", "category": "video", "types": ["Category"]})
    rows = {(r["DriveId"], r["ItemId"], r["FindingType"]): r for r in checks.findings_rows(store, NOW, approvals)}
    assert rows[("raw", "v", "Category")]["ApprovalRef"] == "CHG0012345"
    assert rows[("raw", "v", "Category")]["ApprovedUntil"].date() == date(2027, 6, 30)
    assert rows[("raw", "v", "LargeFile")]["ApprovedUntil"] is None          # another finding type
    assert rows[("raw", "z", "Category")]["ApprovedUntil"] is None           # another category
    assert rows[("docs", "v", "Category")]["ApprovedUntil"] is None          # another library


def test_an_expired_exception_covers_nothing(tmp_path):
    approval = load(tmp_path, {**RAW_VIDEO, "expires": "2026-01-31"})[0]
    assert exceptions.approval_for((approval,), TODAY, MEDIA, "Raw footage", "Category", "video") is None


def test_an_exception_without_a_library_covers_the_whole_site(tmp_path):
    approval = load(tmp_path, {k: v for k, v in RAW_VIDEO.items() if k != "library"})[0]
    assert exceptions.approval_for((approval,), TODAY, MEDIA, "Documents", "Category", "video") is approval


@pytest.mark.parametrize("change, message", [
    ({"approvedBy": "a.person@contoso.com"}, "only these keys"),                    # no names: the change record says who
    ({"site": "https://contoso-my.sharepoint.com/personal/someone"}, "site"),
    ({"site": "https://fabrikam.sharepoint.com/sites/media"}, "site"),
    ({"findings": ["Everything"]}, "findings"),
    ({"findings": ["LargeFile"]}, "categories"),                                     # categories without Category
    ({"categories": ["music"]}, "categories"),
    ({"change": ""}, "change"),
    ({"reason": " "}, "reason"),
    ({"expires": "next year"}, "expires"),
    ({"expires": "2029-01-01"}, "two years"),
])
def test_an_invalid_entry_stops_the_run(tmp_path, change, message):
    with pytest.raises(ValueError, match=message):
        load(tmp_path, RAW_VIDEO, {**RAW_VIDEO, **change})
