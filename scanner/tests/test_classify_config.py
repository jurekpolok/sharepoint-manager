from datetime import timedelta

import pytest

from spm.classify import category_of, classify, counted_extension, extension, file_type, hash_hex
from spm.config import GIB, MIB, Settings
from spm.http import user_agent

from .conftest import NOW


@pytest.mark.parametrize("name,category", [
    ("Conference_master.MXF", "video"), ("clip.mp4", "video"), ("take.aiff", "audio"), ("win.iso", "diskimage"),
    ("backup.tar.gz", "archive"), ("old.pst", "mailbox"), ("setup.exe", "executable"),
    ("report.docx", "other"), ("README", "other"), (None, "other"),
])
def test_category_by_extension(name, category):
    assert category_of(name) == category


def test_extension_is_lower_case_and_bounded():
    assert extension("A.B.C.Mp4") == "mp4"
    assert len(extension("x." + "a" * 100)) == 16


@pytest.mark.parametrize("name", ["Q3 report v1.2 Acme takeover", "notes.final draft", "minutes.board-only", "a.", "x.é"])
def test_text_after_the_last_dot_that_is_no_extension_is_not_one(name):
    assert extension(name) == ""


def test_large_threshold_is_inclusive(settings):
    assert classify("a.docx", 2 * GIB, NOW, NOW, settings).is_large
    assert not classify("a.docx", 2 * GIB - 1, NOW, NOW, settings).is_large


def test_cold_needs_size_and_age(settings):
    old = NOW - timedelta(days=731)
    assert classify("a.docx", 100 * MIB, old, NOW, settings).is_cold
    assert not classify("a.docx", 99 * MIB, old, NOW, settings).is_cold
    assert not classify("a.docx", 500 * MIB, NOW - timedelta(days=700), NOW, settings).is_cold


def test_only_flagged_files_are_flagged(settings):
    assert not classify("notes.docx", 10 * MIB, NOW, NOW, settings).flagged
    c = classify("clip.mp4", 3 * GIB, NOW, NOW, settings)
    assert c.flagged and c.finding_types == ["Category", "LargeFile"]


def test_media_files_are_flagged_only_from_the_category_floor(settings):
    from dataclasses import replace
    floored = replace(settings, category_min_bytes=100 * MIB)
    song = classify("take.wav", 5 * MIB, NOW, NOW, floored)
    assert song.category == "audio" and not song.flagged and song.finding_types == []   # still counted as audio
    assert classify("concert.mov", 100 * MIB, NOW, NOW, floored).finding_types == ["Category"]   # inclusive
    assert classify("take.wav", 5 * MIB, NOW, NOW, settings).finding_types == ["Category"]      # default: every one
    assert Settings.from_env({"SPM_TENANT_HOST": "contoso.sharepoint.com", "SPM_SCAN_ALL_SITES": "true",
                              "SPM_ORGANISATION": "Contoso", "SPM_CATEGORY_MIN_BYTES": "104857600"}).category_min_bytes == 100 * MIB


def test_hash_hex_is_key_safe():
    assert hash_hex("AAEC/w==") == "000102ff"
    assert hash_hex(None) is None and hash_hex("not base64!") is None


def test_settings_from_env_and_scope():
    s = Settings.from_env({
        "SPM_TENANT_HOST": "Contoso.SharePoint.com",
        "SPM_ORGANISATION": "Contoso",
        "SPM_SITE_ALLOWLIST": "https://contoso.sharepoint.com/sites/A/, https://contoso.sharepoint.com/sites/b",
        "SPM_SITE_EXCLUDE": "https://contoso.sharepoint.com/sites/b",
        "SPM_PILOT_PROBES": "true",
        "SPM_TENANT_QUOTA_CONFIRMED": "2026-09-12",
    })
    assert s.tenant_host == "contoso.sharepoint.com" and s.pilot_probes and s.file_names_in_logs
    assert not Settings.from_env({"SPM_TENANT_HOST": "contoso.sharepoint.com", "SPM_SCAN_ALL_SITES": "true",
                                  "SPM_ORGANISATION": "Contoso", "SPM_FILE_NAMES_IN_LOGS": "false"}).file_names_in_logs
    assert s.site_in_scope("https://contoso.sharepoint.com/sites/a")
    assert not s.site_in_scope("https://contoso.sharepoint.com/sites/b")          # excluded wins
    assert not s.site_in_scope("https://contoso.sharepoint.com/sites/c")          # not in the pilot allow-list
    assert not s.site_in_scope("https://contoso-my.sharepoint.com/personal/x")    # OneDrive never


def test_settings_require_a_tenant_host():
    with pytest.raises(ValueError):
        Settings.from_env({})


def test_an_empty_allow_list_scans_everything_only_when_asked():
    with pytest.raises(ValueError, match="SPM_SCAN_ALL_SITES"):
        Settings.from_env({"SPM_TENANT_HOST": "contoso.sharepoint.com"})
    everything = Settings.from_env({"SPM_TENANT_HOST": "contoso.sharepoint.com", "SPM_SCAN_ALL_SITES": "true",
                                    "SPM_ORGANISATION": "Contoso"})
    assert everything.site_in_scope("https://contoso.sharepoint.com/sites/any")


def test_scope_is_the_whole_site_collection_and_settings_take_any_link():
    s = Settings.from_env({
        "SPM_TENANT_HOST": "contoso.sharepoint.com",
        "SPM_ORGANISATION": "Contoso",
        "SPM_SITE_ALLOWLIST": "https://contoso.sharepoint.com/sites/a/Shared%20Documents/Forms/AllItems.aspx, "
                              "https://contoso.sharepoint.com/:f:/s/b/EjX8b2wQ, https://contoso.sharepoint.com/sites/A",
        "SPM_SITE_EXCLUDE": "https://contoso.sharepoint.com/sites/b/Secret/Lists/x",
    })
    assert s.site_allowlist == ("https://contoso.sharepoint.com/sites/a", "https://contoso.sharepoint.com/sites/b")
    assert s.site_in_scope("https://contoso.sharepoint.com/sites/a/projects/archive")           # a subsite follows its site
    assert not s.site_in_scope("https://contoso.sharepoint.com/sites/b")                        # the exclusion covers all of b
    assert not s.site_in_scope("https://contoso.sharepoint.com/sites/c")                        # not in the pilot allow-list


@pytest.mark.parametrize("name", ["", "Contoso|ISV", "Contøso", "x" * 65])
def test_settings_need_a_plain_organisation_name_for_the_user_agent(name):
    with pytest.raises(ValueError, match="SPM_ORGANISATION"):
        Settings.from_env({"SPM_TENANT_HOST": "contoso.sharepoint.com", "SPM_SCAN_ALL_SITES": "true",
                           "SPM_ORGANISATION": name})


def test_the_user_agent_names_the_organisation_when_there_is_one():
    s = Settings.from_env({"SPM_TENANT_HOST": "contoso.sharepoint.com", "SPM_SCAN_ALL_SITES": "true",
                           "SPM_ORGANISATION": " Contoso Ltd. ", "SPM_EXCEPTIONS_FILE": "config/exceptions.json"})
    assert user_agent(s.organisation) == "NONISV|Contoso Ltd.|SharePointManager/0.3"
    assert user_agent() == "SharePointManager/0.3"
    assert s.exceptions_file == "config/exceptions.json"


def test_a_setting_with_a_link_that_names_no_site_stops_the_scanner():
    with pytest.raises(ValueError, match="SPM_SITE_ALLOWLIST: .*OneDrive"):
        Settings.from_env({"SPM_TENANT_HOST": "contoso.sharepoint.com",
                           "SPM_SITE_ALLOWLIST": "https://contoso-my.sharepoint.com/personal/x"})


@pytest.mark.parametrize("host", ["contoso-my.sharepoint.com", "contoso.sharepoint.com/sites/x", "evil.com"])
def test_settings_refuse_hosts_other_than_a_sharepoint_tenant(host):
    with pytest.raises(ValueError):
        Settings.from_env({"SPM_TENANT_HOST": host, "SPM_SCAN_ALL_SITES": "true"})


@pytest.mark.parametrize("ext,kind", [
    ("docx", "documents"), ("xlsx", "spreadsheets"), ("pptx", "presentations"), ("pdf", "pdf"), ("jpg", "images"),
    ("psd", "design"), ("mp4", "video"), ("mxf", "video"), ("mp3", "audio"), ("wav", "audio"), ("zip", "archives"),
    ("iso", "diskimages"), ("pst", "email"), ("msg", "email"), ("exe", "executables"), ("json", "code"),
    ("one", "onenote"), ("weird", "other"), ("", "other"),
])
def test_every_extension_has_one_file_type(ext, kind):
    assert file_type(ext) == kind


def test_file_types_cover_every_flagged_category_and_never_overlap():
    from spm.classify import CATEGORIES, FILE_TYPES
    assert sum(len(exts) for exts in FILE_TYPES.values()) == len(set().union(*FILE_TYPES.values()))
    assert all(ext in set().union(*FILE_TYPES.values()) for exts in CATEGORIES.values() for ext in exts)
    assert counted_extension("docx") == "docx" and counted_extension("2019-01-02") == "other"
