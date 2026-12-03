import json

import pytest
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

from azure.core.exceptions import ResourceModifiedError, ResourceNotFoundError
from azure.data.tables import TableEntity

from spmdash import actions, archive, auth
from spmdash.actions import ActionError
from spmdash.app import create_app
from spmdash.queries import Queries

from test_actions import CLIENT, OID, Transport, claims_for, principal
from test_app import TENANT, FakeLogs

NOW = datetime(2026, 11, 19, 15, tzinfo=timezone.utc)
SITE = "https://contoso.sharepoint.com/sites/finance"
SCOPE = "openid profile https://contoso-admin.sharepoint.com/AllSites.FullControl"
# An admin who runs the sync holds SPM.Reader too: SPM.ArchiveSync alone opens nothing (see the test below).
ADMIN = {"X-MS-CLIENT-PRINCIPAL": principal(roles=(auth.READER, auth.ARCHIVE_SYNC))}


class Inventory:
    def __init__(self, row=None):
        self.row = row
        self.on_conflict = None

    def get_entity(self, partition, key):
        assert (partition, key) == ("archive", "current")
        if self.row is None:
            raise ResourceNotFoundError()
        entity = TableEntity(self.row)
        entity.metadata["etag"] = 'W/"1"'
        return entity

    def create_entity(self, row):
        assert self.row is None
        self.row = row

    def update_entity(self, row, *, mode, etag, match_condition):
        assert etag == 'W/"1"' and mode == "replace" and match_condition.name == "IfNotModified"
        if self.on_conflict:
            self.row = self.on_conflict
            raise ResourceModifiedError()
        self.row = row


# The scanner's in-scope sites, as SPM_Sites_CL reports them (with the trailing slash and case SharePoint may use).
IN_SCOPE = [{"SiteId": "contoso.sharepoint.com,1,2", "SiteUrl": "https://contoso.sharepoint.com/sites/Finance/"}]


def make(table, read, sites=IN_SCOPE):
    transport = Transport()
    sign_in = actions.DelegatedSignIn(
        tenant_id=TENANT, client_id=CLIENT, redirect_uri="https://spm.example.org/api/archive-sync/callback",
        scope=SCOPE, role=auth.ARCHIVE_SYNC, transport=transport, assertion=lambda: "assertion")
    sync = archive.ArchiveSync(sign_in, read, table, clock=lambda: NOW)
    logs = FakeLogs({"SPM_Sites_CL": sites})
    app = create_app(Queries(logs, "ws"), {"SPM_TENANT_ID": TENANT}, archive_sync=sync).test_client()
    return app, transport


def start(app, transport):
    response = app.post("/api/archive-sync", json={}, headers={**ADMIN, "X-SPM-Action": "1"})
    url = response.json["signInUrl"]
    assert parse_qs(urlsplit(url).query)["scope"] == [SCOPE]
    transport.claims, state = claims_for(url, roles=[auth.ARCHIVE_SYNC])
    return state


def finish(app, state):
    response = app.get("/api/archive-sync/callback", query_string={"state": state, "code": "code"}, headers=ADMIN)
    assert response.status_code == 303 and urlsplit(response.location).fragment == "/archive"
    return parse_qs(urlsplit(response.location).query)["archiveSync"][0]


def test_archive_sync_checks_role_and_request_before_sign_in():
    table = Inventory()
    app, transport = make(table, lambda _: {})
    reader = {"X-MS-CLIENT-PRINCIPAL": principal(roles=(auth.READER,)), "X-SPM-Action": "1"}
    assert not app.get("/api/me", headers=reader).json["archiveSync"]
    assert app.get("/api/me", headers=ADMIN).json["archiveSync"]
    assert app.post("/api/archive-sync", json={}, headers=reader).status_code == 403
    assert app.post("/api/archive-sync", json={}, headers=ADMIN).status_code == 400
    assert transport.forms == [] and table.row is None


def test_the_sync_role_alone_opens_neither_the_dashboard_nor_the_sync():
    table = Inventory()
    app, transport = make(table, lambda _: {})
    sync_only = {"X-MS-CLIENT-PRINCIPAL": principal(roles=(auth.ARCHIVE_SYNC,)), "X-SPM-Action": "1"}
    for path in ("/api/me", "/api/sites", "/api/findings", "/api/findings/snapshot"):
        assert app.get(path, headers=sync_only).status_code == 403
    assert app.post("/api/archive-sync", json={}, headers=sync_only).status_code == 403
    assert transport.forms == [] and table.row is None


def test_archive_sync_publishes_verified_inventory_after_same_admin_sign_in():
    table = Inventory()
    reads = []

    def read(token):
        reads.append(token)
        return {SITE: "inventoryArchived"}

    app, transport = make(table, read)
    state = start(app, transport)
    assert finish(app, state) == "saved"
    assert json.loads(table.row["sitesJson"]) == {SITE: "inventoryArchived"}
    assert table.row["syncedBy"] == OID
    assert finish(app, state) == "expired"
    assert len(reads) == 1


def test_archive_sync_keeps_only_sites_the_scanner_has_in_scope():
    table = Inventory()
    elsewhere = "https://contoso.sharepoint.com/sites/board"
    app, transport = make(table, lambda _: {SITE: "inventoryArchived", elsewhere: "inventoryReactivating"})
    assert finish(app, start(app, transport)) == "saved"
    assert json.loads(table.row["sitesJson"]) == {SITE: "inventoryArchived"}


def test_archive_sync_publishes_nothing_without_the_scanners_site_list():
    old = {"capturedAt": (NOW - timedelta(days=1)).isoformat(), "sitesJson": json.dumps({SITE: "inventoryArchived"})}
    table = Inventory(old)
    app, transport = make(table, lambda _: {}, sites=[])
    assert finish(app, start(app, transport)) == "failed"
    assert table.row is old


def test_archive_sync_preserves_inventory_after_refused_sign_in_or_read_failure():
    old = {"capturedAt": (NOW - timedelta(days=1)).isoformat(), "sitesJson": "{}"}
    table = Inventory(old)

    def read(_):
        raise actions.ActionError(502, "The second read failed")

    app, transport = make(table, read)
    state = start(app, transport)
    transport.claims["oid"] = CLIENT
    assert finish(app, state) == "denied"
    assert table.row is old
    assert finish(app, start(app, transport)) == "failed"
    assert table.row is old


def test_archive_sync_uses_conditional_write_and_keeps_newer_inventory():
    old = {"capturedAt": (NOW - timedelta(days=1)).isoformat(), "sitesJson": "{}"}
    table = Inventory(old)
    newer = {"capturedAt": (NOW + timedelta(seconds=1)).isoformat(), "sitesJson": "{}"}
    table.on_conflict = newer
    app, transport = make(table, lambda _: {SITE: "inventoryArchived"})
    assert finish(app, start(app, transport)) == "conflict"
    assert table.row is newer


def test_archive_reader_logs_exit_code_and_exception_type_only(tmp_path, caplog):
    from spmdash.archive import ArchiveReader
    reader = tmp_path / "reader"
    reader.write_text("#!/bin/sh\necho 'https://contoso.sharepoint.com/sites/secret' >&2\necho ServerUnauthorizedAccessException >&2\nexit 1\n")
    reader.chmod(0o755)
    with caplog.at_level("WARNING"), pytest.raises(ActionError) as refused:
        ArchiveReader(reader, "contoso")("token")
    assert refused.value.status == 502
    assert "exit 1, ServerUnauthorizedAccessException" in caplog.text
    assert "secret" not in caplog.text


def test_archive_reader_drops_unrecognised_stderr(tmp_path, caplog):
    from spmdash.archive import ArchiveReader
    reader = tmp_path / "reader"
    reader.write_text("#!/bin/sh\necho 'https://contoso.sharepoint.com/sites/secret' >&2\nexit 134\n")
    reader.chmod(0o755)
    with caplog.at_level("WARNING"), pytest.raises(ActionError):
        ArchiveReader(reader, "contoso")("token")
    assert "exit 134, unrecognised output" in caplog.text
    assert "secret" not in caplog.text


def test_archive_reader_logs_sharepoint_error_code(tmp_path, caplog):
    from spmdash.archive import ArchiveReader
    reader = tmp_path / "reader"
    reader.write_text("#!/bin/sh\necho 'ServerException|Microsoft.SharePoint.SPException|-2146232832|Unknown filter <url>' >&2\nexit 1\n")
    reader.chmod(0o755)
    with caplog.at_level("WARNING"), pytest.raises(ActionError):
        ArchiveReader(reader, "contoso")("token")
    assert "exit 1, ServerException|Microsoft.SharePoint.SPException|-2146232832|Unknown filter <url>" in caplog.text


def test_a_misconfigured_archive_sync_leaves_the_dashboard_running(caplog):
    # No dashboard host and no packaged reader: the sync is off, the dashboard still starts.
    env = {"SPM_TENANT_ID": TENANT, "SPM_ARCHIVE_SYNC_CLIENT_ID": CLIENT, "SPM_SHAREPOINT_TENANT": "contoso"}
    app = create_app(Queries(FakeLogs(), "ws"), env).test_client()
    assert app.post("/api/archive-sync", json={}, headers={**ADMIN, "X-SPM-Action": "1"}).status_code == 404
    assert "Archive sync is off" in caplog.text
