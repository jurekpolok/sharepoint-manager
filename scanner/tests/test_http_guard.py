"""Security boundary: the scanner can only read. These tests must never be weakened to make other tests pass."""

import pytest

from spm.http import ReadOnlyViolation, sharepoint_path_allowed

G = "https://graph.microsoft.com/v1.0"
SP = "https://contoso.sharepoint.com"
SITE = "contoso.sharepoint.com,0f3a8c2e-1111-2222-3333-444455556666,5b1d2e3f-aaaa-bbbb-cccc-ddddeeeeffff"
OK = {"id": "0", "method": "GET", "url": f"/sites/{SITE}/drive?$select=quota"}


@pytest.fixture
def client(make_client):
    return make_client(lambda request: None)


@pytest.mark.parametrize("url", [
    f"{G}/sites/getAllSites?$select=id,webUrl,siteCollection",
    f"{G}/sites/{SITE}?$select=siteCollection",
    f"{G}/sites/contoso.sharepoint.com:/sites/pilot?$select=id,webUrl",
    f"{G}/sites/contoso.sharepoint.com:/teams/media%20team",
    f"{G}/sites/contoso.sharepoint.com,1111,2222",
    f"{G}/sites/contoso.sharepoint.com,1111,2222/drives",
    f"{G}/sites/contoso.sharepoint.com,1111,2222/drive?$select=quota",
    f"{G}/sites/contoso.sharepoint.com?$select=id,webUrl,displayName",                # the root site (local test runs)
    f"{G}/sites/{SITE}/sites?$select=id,webUrl,displayName",                          # a site's subsites
    f"{G}/drives/b!abc/root/delta?$select=id,name,size",
    f"{G}/drives/b!abc/root/delta?token=xyz",
    f"{G}/drives/b!abc/root/delta(token='abc123')",
    f"{G}/drives/b!abc/items/01ABC?$select=name,webUrl,eTag",
    f"{G}/drives/b!abc/items/01ABC/versions?$select=id,size,lastModifiedDateTime",   # check C2
    f"{SP}/sites/finance/_api/web?$select=LastItemUserModifiedDate",
    f"{SP}/sites/finance/_api/web/lists?$filter=BaseTemplate eq 101",
    f"{SP}/sites/finance/_api/site/usage",
    f"{SP}/sites/finance/_api/site/VersionPolicyForNewLibrariesTemplate?$expand=VersionPolicies",
    f"{SP}/sites/finance/_api/site/RecycleBin?$select=Size,ItemState",
    f"{SP}/sites/finance/_api/web/lists(guid'0f3a8c2e-1111-2222-3333-444455556666')/rootfolder?$select=StorageMetrics&$expand=StorageMetrics",
    f"{SP}/teams/media/_api/site",
    f"{SP}/_api/web",
    f"{SP}/sites/ContentProduction/_api/site/usage",                                  # a site's name is not an endpoint
    f"{SP}/teams/content-hub/_api/web?$select=Title",
    f"{G}/sites/contoso.sharepoint.com:/sites/content-hub?$select=id,webUrl",
])
def test_allowed_reads(client, url):
    client.check("GET", url)


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "MERGE"])
def test_every_write_method_is_refused(client, method):
    with pytest.raises(ReadOnlyViolation):
        client.check(method, f"{G}/drives/b!abc/items/01ABC")
    with pytest.raises(ReadOnlyViolation):
        client.check(method, f"{SP}/sites/finance/_api/web/lists")


@pytest.mark.parametrize("url", [
    f"{G}/sites/contoso.sharepoint.com:/sites/pilot:/drive/root:/secret.docx:/content",
    f"{G}/sites/contoso.sharepoint.com:/sites/pilot:/lists",
    f"{G}/drives/b!abc/items/01ABC/content",
    f"{G}/drives/b!abc/items/01ABC/permanentDelete",
    f"{G}/drives/b!abc/items/01ABC/versions",
    f"{G}/drives/b!abc/root/children",
    f"{G}/users",
    f"{G}/groups/0000-1111/owners?$select=id",                                       # owners are no longer read
    f"{SP}/sites/finance/_api/web/siteusers?$select=Id",
    f"{SP}/sites/finance/_api/web/associatedownergroup/users?$select=Id",
    f"{G}/me/drive",
    f"{G}/reports/getSharePointSiteUsageDetail(period='D7')",
    f"{SP}/sites/finance/_api/web/GetFileByServerRelativeUrl('/x.mp4')/$value",
    f"{SP}/sites/finance/_layouts/15/download.aspx?SourceUrl=/x.mp4",
    f"{SP}/sites/finance/_api/web/lists/getbytitle('Documents')/items",
    f"{SP}/sites/finance/_api/web/lists(guid'0f3a8c2e-1111-2222-3333-444455556666')/rootfolder/files",
    f"{SP}/sites/finance/_api/web/lists(guid'0f3a8c2e-1111-2222-3333-444455556666')/items",
    f"{SP}/sites/finance/_api/web/lists(guid'x')/rootfolder",
    "https://contoso-my.sharepoint.com/personal/someone/_api/web",
    "https://evil.example.com/v1.0/sites/getAllSites",
    "http://graph.microsoft.com/v1.0/sites/getAllSites",
    # A site named "content…" is read like any other, and its content is as unreachable as any other site's.
    f"{G}/sites/contoso.sharepoint.com:/sites/content-hub:/drive/root:/secret.docx:/content",
    f"{SP}/sites/content-hub/_api/web/GetFileByServerRelativeUrl('/x.mp4')/$value",
    f"{SP}/sites/content-hub/_layouts/15/download.aspx?SourceUrl=/x.mp4",
    f"{SP}/sites/content-hub/_api/web/content",
    f"{SP}/sites/pilot/content/_api/web",
    f"{SP}/sites/contenttypehub/_api/site/usage",                                     # a system site, never read
    f"{SP}/sites/ContentTypeHub/_api/web",
    f"{G}/sites/contoso.sharepoint.com:/sites/contenttypehub?$select=id,webUrl",
])
def test_reads_outside_the_allow_list_are_refused(client, url):
    with pytest.raises(ReadOnlyViolation):
        client.check("GET", url)


def test_a_site_name_that_holds_a_blocked_word_is_still_read():
    assert sharepoint_path_allowed("/sites/ContentProduction/_api/site/usage")
    assert sharepoint_path_allowed("/teams/content-hub/_api/site/usage")
    assert not sharepoint_path_allowed("/sites/contenttypehub/_api/site/usage")
    assert not sharepoint_path_allowed("/sites/content-hub/_api/web/content")


def test_batch_of_gets_is_allowed(client):
    client.check("POST", f"{G}/$batch", {"requests": [OK, {"id": "1", "method": "GET", "url": "/drives/b!abc/items/01ABC?$select=name,webUrl"}]})


@pytest.mark.parametrize("inner", [
    {"id": "1", "method": "DELETE", "url": "/drives/b!abc/items/01ABC"},
    {"id": "1", "method": "POST", "url": "/drives/b!abc/items/01ABC/permanentDelete"},
    {"id": "1", "method": "GET", "url": "/drives/b!abc/items/01ABC/content"},
])
def test_batch_cannot_smuggle_writes_or_downloads(client, inner):
    with pytest.raises(ReadOnlyViolation):
        client.check("POST", f"{G}/$batch", {"requests": [OK, inner]})


def test_batch_size_is_capped(client):
    requests = [{**OK, "id": str(i)} for i in range(21)]
    with pytest.raises(ReadOnlyViolation):
        client.check("POST", f"{G}/$batch", {"requests": requests})


# Found in the pre-pilot review (2026-10-26): each of these reached the server before the guard was tightened.
@pytest.mark.parametrize("url", [
    f"{G}/sites/contoso-my.sharepoint.com,1111,2222/drives",                          # OneDrive through Graph
    f"{G}/sites/contoso-my.sharepoint.com,1111,2222/drive",
    f"{G}/sites/contoso-my.sharepoint.com:/personal/someone:",
    f"{G}/sites/fabrikam.sharepoint.com,1111,2222/drives",                            # another tenant
    f"{G}/sites/fabrikam.sharepoint.com",                                             # another tenant's root site
    f"{G}/sites/contoso-my.sharepoint.com",                                           # the OneDrive host's root
    f"{G}/sites/contoso-my.sharepoint.com,1111,2222/sites",                           # OneDrive "subsites"
    f"{G}/sites/{SITE}/sites?$expand=drives",
    f"{G}/sites/{SITE}/sites/{SITE}/drives",                                          # only one level per call
    f"{G}/sites/delta()",
    f"{G}/sites/root",
    f"{G}/drives/b!abc/items/01ABC?$select=@microsoft.graph.downloadUrl",            # pre-authenticated download link
    f"{G}/drives/b!abc/items/01ABC?$expand=thumbnails,permissions,listItem($expand=fields)",
    f"{G}/sites/{SITE}/drives?$expand=root($expand=children)",
    f"{G}/drives/b!abc/items/root:secret.docx:",
    f"{G}/drives/b!abc/items/%2e%2e",                                                 # encoded traversal
    f"{G}/drives/b!abc/items/01ABC%252Fcontent",                                      # double encoding
    f"{G}/drives/b!abc/root/delta(token='/%2e%2e/%2e%2e/items/01ABC/children')",
    f"{G}/sites/{SITE};/drives",
    f"{G}/sites/getAllSites?$select=id&unknown=1",
    f"{G}/sites/getAllSites?/../../users",
    "https://graph.microsoft.com:8443/v1.0/sites/getAllSites",                        # other port
    "https://evil.com@graph.microsoft.com/v1.0/sites/getAllSites",                    # user info
    f"{SP}:444/_api/web",
    f"{SP}/sites/%2e%2e/_api/web",
    f"{SP}/sites/x/_api/web/siteusers?$select=Title,Email,LoginName,UserPrincipalName",  # personal fields
    f"{SP}/sites/x/_api/web?$expand=Lists/RootFolder/Files",
    f"{SP}/sites/x/_api/web/lists?$expand=Items",
    f"{SP}/sites/x/_api/site/recyclebin?$select=Title,LeafName,DeletedByEmail,DirName",
    f"{SP}/sites/x/_api/WEB/SiteUsers",                                                 # no $select: every email
    f"{G}/drives/b!abc/items/01ABC",                                                    # no $select: a download URL
    f"{G}/drives/b!abc/items/01ABC/versions",                                           # no $select: who made each version
    f"{G}/drives/b!abc/items/01ABC/versions?$select=lastModifiedBy",
    f"{G}/drives/b!abc/items/01ABC/versions/1.0/content",                               # an old version's content
    f"{G}/drives/b!abc/items/01ABC/versions/1.0/restoreVersion",
])
def test_review_findings_stay_refused(client, url):
    with pytest.raises(ReadOnlyViolation):
        client.check("GET", url)


@pytest.mark.parametrize("body", [
    {"requests": [{"id": "1", "method": "GET", "url": "/drives/b!abc/items/01ABC/content/../../01ABC"}]},
    {"requests": [{"id": "1", "method": "GET", "url": "/drives/b!abc/items/%2e%2e"}]},
    {"requests": [{"id": "1", "method": "GET", "url": "/drives/b!abc/items/01ABC#/content"}]},
    {"requests": [{"id": "1", "method": "GET", "url": "/../beta/../v1.0/sites/getAllSites"}]},
    {"requests": [{"id": "1", "method": "GET", "url": "/sites/getAllSites /drives"}]},
    {"requests": [{"id": "1", "method": "GET", "url": "/sites/x\\..\\users"}]},
    {"requests": [{"id": "1", "method": "get", "url": OK["url"]}]},
    {"requests": [{**OK, "Method": "DELETE"}]},
    {"requests": [{**OK, "URL": "/drives/b!abc/items/01ABC/content"}]},
    {"requests": [OK], "Requests": [{"id": "1", "method": "DELETE", "url": "/drives/b!abc/items/01ABC"}]},
    {"requests": [{**OK, "headers": {"X-HTTP-Method-Override": "DELETE"}}]},
    {"requests": [{**OK, "body": {"a": 1}}]},
    {"requests": [{**OK, "dependsOn": ["1"]}]},
    {"requests": [OK, dict(OK)]},                                                       # duplicate ids
    {"requests": [{"id": "1", "method": "GET", "url": "https://graph.microsoft.com/v1.0/users"}]},
])
def test_batch_is_checked_as_sent(client, body):
    with pytest.raises(ReadOnlyViolation):
        client.check("POST", f"{G}/$batch", body)


def test_onedrive_or_bad_tenant_hosts_are_refused_at_start(make_client):
    from spm.http import RateLimiter, ReadOnlyClient
    for host in ("contoso-my.sharepoint.com", "contoso.sharepoint.com/sites/x", "evil.com"):
        with pytest.raises(ValueError):
            ReadOnlyClient(None, host, RateLimiter(60))


def test_guard_runs_before_anything_is_sent(make_client):
    sent = []
    client = make_client(lambda request: sent.append(request))
    with pytest.raises(ReadOnlyViolation):
        client.get(f"{G}/drives/b!abc/items/01ABC/content")
    assert sent == []


@pytest.mark.parametrize("path", [
    "/_api/site/usage", "/sites/pilot/_api/site/usage", "/teams/media/_api/site/usage",
    "/search/_api/site/usage", "/portals/hub/_api/site/usage", "/sites/contenttypehub/_api/site/usage",
    "/sites/a/_api/web/getfilebyserverrelativeurl",
])
def test_path_pre_check_agrees_with_the_guard(client, path):
    try:
        client.check("GET", SP + path)
        allowed = True
    except ReadOnlyViolation:
        allowed = False
    assert sharepoint_path_allowed(path) == allowed


@pytest.mark.parametrize("url", [
    f"{G}/sites/{SITE}/drives?$select=siteCollection",
    f"{G}/sites/{SITE}?$expand=siteCollection",
    f"{SP}/sites/pilot/_api/web?$select=siteCollection",
])
def test_archive_metadata_select_is_limited_to_graph_site_discovery(client, url):
    with pytest.raises(ReadOnlyViolation):
        client.check("GET", url)
