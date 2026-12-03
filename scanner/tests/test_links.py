"""Any SharePoint link to its site collection: what an admin puts in the allow-list or exclusions, or gives local-run."""

import pytest

from spm.links import LinkError, site_collection_url, site_from_link

T = "contoso.sharepoint.com"
PILOT = "https://contoso.sharepoint.com/sites/pilot"


@pytest.mark.parametrize("link,site", [
    ("https://contoso.sharepoint.com/sites/Pilot", PILOT),
    ("https://contoso.sharepoint.com/sites/pilot/", PILOT),
    ("contoso.sharepoint.com/sites/pilot", PILOT),                                                 # pasted without https://
    ("https://contoso.sharepoint.com/sites/pilot/Shared%20Documents/Forms/AllItems.aspx?id=%2Fsites%2Fpilot", PILOT),
    ("https://contoso.sharepoint.com/sites/pilot/Shared Documents/Video/Concert.mov", PILOT),       # a file
    ("https://contoso.sharepoint.com/sites/pilot/SitePages/Home.aspx", PILOT),                     # a page
    ("https://contoso.sharepoint.com/sites/pilot/Projects/Archive/Lists/Tasks", PILOT),            # a subsite's list
    ("https://contoso.sharepoint.com/sites/pilot/_layouts/15/viewlsts.aspx", PILOT),
    ("https://contoso.sharepoint.com/:f:/s/pilot/EjX8b2wQ?e=abc", PILOT),                          # sharing link to a folder
    ("https://contoso.sharepoint.com/:w:/r/sites/pilot/_layouts/15/Doc.aspx?sourcedoc=%7B1%7D", PILOT),
    ("https://contoso.sharepoint.com/:x:/t/Media/EQ12?e=1", "https://contoso.sharepoint.com/teams/media"),
    ("https://contoso.sharepoint.com/teams/Media/Shared%20Documents", "https://contoso.sharepoint.com/teams/media"),
    ("https://contoso.sharepoint.com/", "https://contoso.sharepoint.com"),                         # the root site
    ("https://contoso.sharepoint.com/Shared%20Documents/x.docx", "https://contoso.sharepoint.com"),
    ("  https://CONTOSO.sharepoint.com/sites/PILOT  ", PILOT),
])
def test_any_link_in_a_site_names_its_site_collection(link, site):
    assert site_from_link(link, T) == site


@pytest.mark.parametrize("link,message", [
    ("", "Paste a link"),
    ("https://contoso-my.sharepoint.com/personal/someone/Documents/x.docx", "OneDrive"),
    ("https://teams.microsoft.com/l/channel/19%3a1/General?groupId=1", "Teams link"),
    ("https://fabrikam.sharepoint.com/sites/pilot", "isn't on contoso.sharepoint.com"),
    ("https://contoso-admin.sharepoint.com/_layouts/15/online/AdminHome.aspx", "isn't on contoso.sharepoint.com"),
    ("https://evil.example/https://contoso.sharepoint.com/sites/pilot", "isn't on contoso.sharepoint.com"),
    ("http://contoso.sharepoint.com/sites/pilot", "https"),
    ("https://someone@contoso.sharepoint.com/sites/pilot", "https"),
    ("https://contoso.sharepoint.com:8443/sites/pilot", "https"),
    ("https://contoso.sharepoint.com/sites/", "names no site"),
    ("https://contoso.sharepoint.com/:f:/g/EjX8b2wQ", "doesn't show its site"),
])
def test_links_that_name_no_site_on_the_tenant_are_refused_with_a_reason(link, message):
    with pytest.raises(LinkError, match=message):
        site_from_link(link, T)


def test_urls_the_scanner_reads_itself_never_raise():
    assert site_collection_url("https://contoso.sharepoint.com/sites/pilot/sub", T) == PILOT
    assert site_collection_url("https://fabrikam.sharepoint.com/sites/x", T) is None
