"""Who is signed in, from the header App Service Authentication (Easy Auth) adds after a sign-in.

App Service removes any X-MS-CLIENT-PRINCIPAL header a client sends, so the header can be trusted only behind Easy
Auth. "Assignment required" on the enterprise app keeps unassigned users out, but Global Administrators bypass it,
so the role is checked here as well, on every request (architecture section 8, ADR-003)."""

import base64
import json
from dataclasses import dataclass

READER, OPERATOR, ARCHIVE_SYNC = "SPM.Reader", "SPM.Operator", "SPM.ArchiveSync"
TENANT_CLAIM = "http://schemas.microsoft.com/identity/claims/tenantid"
OID_CLAIM = "http://schemas.microsoft.com/identity/claims/objectidentifier"


@dataclass(frozen=True)
class User:
    name: str
    roles: frozenset
    oid: str = ""  # Entra object id: an operator action is tied to the person who signed in to the dashboard
    upn: str = ""

    @property
    def can_read(self) -> bool:
        # SPM.ArchiveSync only allows the sync. It opens nothing on its own: the dashboard shows file names, so a
        # SharePoint admin who runs the sync needs SPM.Reader as well to see it.
        return bool(self.roles & {READER, OPERATOR})


class Unauthorized(Exception):
    pass


def from_header(header: str | None, tenant_id: str) -> User:
    if not header:
        raise Unauthorized("not signed in")
    try:
        principal = json.loads(base64.b64decode(header, validate=True))
        claims = principal["claims"]
        role_typ = principal.get("role_typ") or "roles"
        name_typ = principal.get("name_typ") or "name"
    except (ValueError, KeyError, TypeError) as exc:
        raise Unauthorized("unreadable principal") from exc
    values = {}
    for claim in claims:
        if isinstance(claim, dict) and isinstance(claim.get("typ"), str) and isinstance(claim.get("val"), str):
            values.setdefault(claim["typ"], []).append(claim["val"])
    tid = (values.get(TENANT_CLAIM) or values.get("tid") or [None])[0]
    if tenant_id and (tid or "").lower() != tenant_id.lower():
        raise Unauthorized("another tenant")
    roles = frozenset(values.get(role_typ, []) + values.get("roles", []))
    name = (values.get(name_typ) or values.get("preferred_username") or values.get("name") or ["unknown"])[0]
    oid = (values.get(OID_CLAIM) or values.get("oid") or [""])[0]
    upn = (values.get("preferred_username") or values.get("http://schemas.xmlsoap.org/ws/2005/05/identity/claims/upn") or [""])[0]
    return User(name=name, roles=roles, oid=oid.lower(), upn=upn)
