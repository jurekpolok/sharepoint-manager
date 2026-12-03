"""Read a SharePoint admin's archive inventory and atomically publish it for the scanner."""

import json
import logging
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlsplit

from azure.core import MatchConditions
from azure.core.exceptions import ResourceExistsError, ResourceModifiedError, ResourceNotFoundError
from azure.data.tables import UpdateMode

from .actions import ActionError, DelegatedSignIn, HttpTransport, managed_identity_assertion
from .auth import ARCHIVE_SYNC

log = logging.getLogger(__name__)
TABLE = "spmarchiveinventory"
STATES = {"inventoryArchived", "inventoryReactivating"}


class ArchiveSync:
    def __init__(self, sign_in, enumerate_sites, table, clock=lambda: datetime.now(timezone.utc)):
        self._sign_in = sign_in
        self._enumerate = enumerate_sites
        self._table = table
        self._clock = clock

    def start(self, user):
        return self._sign_in.begin(user)

    def finish(self, user, args, in_scope):
        """`in_scope` holds the site URLs the scanner reported in scope (SPM_Sites_CL). Only those are kept: the
        inventory holds no URL of a site the scanner may not read (architecture section 6). With no list, nothing is
        published, so a failed query can't replace a good inventory with an empty one."""
        scope = {_site_key(url) for url in in_scope or () if url}
        if not scope:
            raise ActionError(503, "The scanner's site list couldn't be read, so the inventory wasn't replaced.")
        _, token = self._sign_in.complete(user, args)
        captured = self._clock()
        try:
            found = self._enumerate(token)
        finally:
            del token
        sites = {url: status for url, status in found.items() if url in scope}
        encoded = json.dumps(sites, separators=(",", ":"))
        if len(encoded.encode("utf-16-le")) > 64_000:
            raise ActionError(502, "The archive inventory exceeds the storage limit.")
        row = {"PartitionKey": "archive", "RowKey": "current", "capturedAt": captured.isoformat(),
               "sitesJson": encoded, "syncedBy": user.oid}
        for _ in range(3):
            try:
                current = self._table.get_entity("archive", "current")
            except ResourceNotFoundError:
                try:
                    self._table.create_entity(row)
                    break
                except ResourceExistsError:
                    continue
            if datetime.fromisoformat(current["capturedAt"]) >= captured:
                raise ActionError(409, "A newer archive sync has already published an inventory.")
            try:
                self._table.update_entity(row, mode=UpdateMode.REPLACE, etag=current.metadata["etag"],
                                          match_condition=MatchConditions.IfNotModified)
                break
            except ResourceModifiedError:
                continue
        else:
            raise ActionError(409, "Another archive sync is in progress. Try again.")
        log.info("Archive inventory published by %s, %d sites in scope (%d archived in the tenant)", user.oid, len(sites),
                 len(found))


def _site_key(url: str) -> str:
    """The form the reader's URLs take: lower case, decoded, no trailing slash."""
    return unquote(url.strip()).rstrip("/").lower()


class ArchiveReader:
    def __init__(self, executable: Path, tenant: str):
        self._executable = executable
        self._tenant = tenant
        self._host = f"{tenant}.sharepoint.com"

    def __call__(self, token: str) -> dict[str, str]:
        try:
            result = subprocess.run([self._executable, self._tenant], input=token + "\n", text=True,
                                    capture_output=True, timeout=75, check=True)
            sites = json.loads(result.stdout)
            if not isinstance(sites, dict):
                raise ValueError("invalid inventory")
            normalized = {}
            for url, status in sites.items():
                parsed = urlsplit(url)
                path = parsed.path.rstrip("/")
                if (parsed.scheme != "https" or parsed.netloc.lower() != self._host or parsed.query or parsed.fragment
                        or (path and not re.fullmatch(r"/(?:sites|teams)/[^/]+", path, re.IGNORECASE))
                        or not isinstance(status, str) or status not in STATES):
                    raise ValueError("unexpected site or archive status")
                key = f"https://{self._host}{path}".lower()
                if key in normalized:
                    raise ValueError("duplicate site")
                normalized[key] = status
            return normalized
        except subprocess.CalledProcessError as error:
            # The reader prints only an exception type name; keep only that shape so no site data reaches the log.
            detail = (error.stderr or "").strip().splitlines()[-1:] or [""]
            detail = detail[0] if re.fullmatch(r"[A-Za-z][A-Za-z0-9_.]{0,80}(\|[A-Za-z0-9 .,:;'()<>_|-]{0,320})?", detail[0]) \
                else "unrecognised output"
            log.warning("Archive inventory read failed (exit %s, %s)", error.returncode, detail)
            raise ActionError(502, "SharePoint archive status couldn't be read. Check your SharePoint Administrator access and try again.") from None
        except (OSError, subprocess.SubprocessError, ValueError) as error:
            log.warning("Archive inventory read failed (%s)", type(error).__name__)
            raise ActionError(502, "SharePoint archive status couldn't be read. Check your SharePoint Administrator access and try again.") from None


def from_settings(env, canonical_host):
    from azure.data.tables import TableClient
    from azure.identity import ManagedIdentityCredential

    tenant = env.get("SPM_SHAREPOINT_TENANT", "")
    endpoint = env.get("SPM_TABLE_ENDPOINT", "")
    identity = env.get("SPM_ARCHIVE_SYNC_IDENTITY_CLIENT_ID", "")
    executable = Path(__file__).resolve().parent.parent / "archive-reader" / "ArchiveReader"
    if not (re.fullmatch(r"[a-z0-9][a-z0-9-]*", tenant) and endpoint and identity and canonical_host
            and executable.is_file()):
        raise RuntimeError("Archive sync requires its packaged reader, a SharePoint tenant, identity, table, and dashboard host")
    sign_in = DelegatedSignIn(
        tenant_id=env["SPM_TENANT_ID"], client_id=env["SPM_ARCHIVE_SYNC_CLIENT_ID"].strip(),
        redirect_uri=f"https://{canonical_host}/api/archive-sync/callback", role=ARCHIVE_SYNC,
        scope=f"openid profile https://{tenant}-admin.sharepoint.com/AllSites.FullControl",
        transport=HttpTransport(), assertion=managed_identity_assertion(identity))
    # The inventory is written as the archive sync identity, the only one with write access to that table. The
    # dashboard's own identity stays read-only (architecture section 8).
    writer = ManagedIdentityCredential(client_id=identity)
    return ArchiveSync(sign_in, ArchiveReader(executable, tenant), TableClient(endpoint=endpoint, table_name=TABLE, credential=writer))
