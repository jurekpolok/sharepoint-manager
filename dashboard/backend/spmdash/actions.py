"""Operator actions (v0.3): move flagged files to their site's recycle bin, as the operator, with a write token that
is used for one action and never stored (architecture section 16, review finding H2).

1. The operator confirms in the dashboard. `start` checks the files against the open findings, keeps the request for
   ten minutes and answers with a sign-in address for the separate operator app registration ("assignment
   required": only SPM.Operator can sign in, and Conditional Access applies to it).
2. Entra signs the operator in (silently when the session allows) and sends them back to `finish` with a code.
3. `finish` swaps the code for a delegated Microsoft Graph token (Files.ReadWrite.All, no offline_access, so no
   refresh token), checks the ID token is the same person with the SPM.Operator role, and runs only
   DELETE /drives/{drive-id}/items/{item-id} with If-Match on the eTag from the scan. The token is then dropped.
4. Every file is written to SPM_Actions_CL before anything is moved (if that fails, nothing is moved) and again with
   its result.

The client credential is the web app's managed identity, through a federated identity credential on the operator
app: no secret exists. Permanent delete (POST .../permanentDelete) needs the same permission and is never sent:
the only write call in this module is the DELETE above, built from ids the scanner recorded.
"""

import base64
import hashlib
import json
import logging
import re
import secrets
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import quote, urlencode

log = logging.getLogger("spmdash")

MAX_FILES = 50                # per action; the dialog says the same
PENDING_SECONDS = 600         # a confirmed action waits this long for the operator's sign-in
RESULT_SECONDS = 1800         # results stay readable this long after the action
BATCH_SECONDS = 150           # moving stops after this, well inside App Service's 230-second request limit
KEEP_PER_USER = 5             # pending actions and results kept per person; older ones are dropped
MOVED_SECONDS = 3 * 3600   # hidden from the lists this long; hourly scans drop moved files well before
OPERATOR_ROLE = "SPM.Operator"
# profile: without it the ID token has no oid, and the same-person check fails. No offline_access: no refresh token
WRITE_SCOPE = "openid profile https://graph.microsoft.com/Files.ReadWrite.All"
GRAPH = "https://graph.microsoft.com/v1.0"
DRIVE_ID = re.compile(r"^b![A-Za-z0-9_-]{10,200}$")
ITEM_ID = re.compile(r"^[A-Za-z0-9]{10,100}$")
RETURN_TO = re.compile(r"^#/[A-Za-z0-9/_-]{0,80}$")
RESULT_ID = re.compile(r"^[0-9a-f]{32}$")

MOVED = "Moved"
REASONS = {
    "NotFlagged": "No longer flagged. It changed or was removed after the last scan.",
    "NoETag": "Skipped. The scan has no version stamp for this file yet. Try again after the next scan.",
    "Changed": "Skipped. The file changed after the last scan. Check it and try again.",
    "Gone": "Not found. It was moved or deleted after the last scan.",
    "NoAccess": "No access. You can’t edit files in this site. Ask a site owner, or get added as a site admin in the SharePoint admin center.",
    "Locked": "Locked. The file is checked out, open for editing, or kept as a record.",
    "Busy": "SharePoint was busy. Try again in a few minutes.",
    "NoAnswer": "No answer from SharePoint. Check the site’s recycle bin before you try again.",
    "NotTried": "Not tried: the action took too long. Select these files again.",
    "Failed": "Not moved. SharePoint refused the request.",
}


class ActionError(Exception):
    """Shown to the operator as is."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


@dataclass
class _Pending:
    oid: str
    upn: str
    payload: object
    verifier: str
    nonce: str
    created: float


class DelegatedSignIn:
    """One-use authorization code flow bound to the dashboard user and a dedicated Entra app role."""

    def __init__(self, *, tenant_id, client_id, redirect_uri, scope, role, transport, assertion,
                 clock=time.time, authority="https://login.microsoftonline.com"):
        self._tenant = tenant_id.lower()
        self._client = client_id
        self._redirect = redirect_uri
        self._scope = scope
        self._role = role
        self._http = transport
        self._assertion = assertion
        self._clock = clock
        self._authority = f"{authority}/{tenant_id}/oauth2/v2.0"
        self._pending: dict[str, _Pending] = {}
        self._lock = threading.Lock()

    def begin(self, user, payload=None) -> str:
        if not user.oid or self._role not in user.roles:
            raise ActionError(403, f"You need the {self._role} role and an identified account.")
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        nonce = secrets.token_urlsafe(16)
        with self._lock:
            self._expire_pending()
            mine = sorted((p.created, s) for s, p in self._pending.items() if p.oid == user.oid)
            for _, old in mine[: max(len(mine) - KEEP_PER_USER + 1, 0)]:
                del self._pending[old]
            self._pending[state] = _Pending(user.oid, user.upn, payload, verifier, nonce, self._clock())
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        params = {"client_id": self._client, "response_type": "code", "redirect_uri": self._redirect,
                  "response_mode": "query", "scope": self._scope, "state": state, "nonce": nonce,
                  "code_challenge": challenge, "code_challenge_method": "S256"}
        if user.upn:
            params["login_hint"] = user.upn
        return f"{self._authority}/authorize?{urlencode(params)}"

    def complete(self, user, args):
        if self._role not in user.roles or not user.oid:
            raise ActionError(403, f"You need the {self._role} role and an identified account.")
        state = args.get("state") or ""
        with self._lock:
            self._expire_pending()
            pending = self._pending.pop(state, None)  # one use
        if pending is None:
            raise ActionError(400, "This action expired or was already run. Start it again.")
        if pending.oid != user.oid:
            raise ActionError(403, "The action was started by someone else.")
        if args.get("error"):
            log.warning("operator sign-in refused: %s", args.get("error"))
            raise ActionError(403, f"Sign-in was refused. You need the {self._role} role and must meet the app’s Conditional Access policy.")
        token = self._redeem(args.get("code") or "", pending)
        return pending, token

    def _expire_pending(self):
        now = self._clock()
        for state in [s for s, p in self._pending.items() if now - p.created > PENDING_SECONDS]:
            del self._pending[state]

    def _redeem(self, code: str, pending: _Pending) -> str:
        if not code:
            raise ActionError(400, "Action sign-in returned no code.")
        answer = self._http.token(f"{self._authority}/token", {
            "client_id": self._client, "grant_type": "authorization_code", "code": code,
            "redirect_uri": self._redirect, "code_verifier": pending.verifier, "scope": self._scope,
            "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
            "client_assertion": self._assertion(),
        })
        token, id_token = answer.get("access_token"), answer.get("id_token")
        if not token or not id_token:
            log.warning("operator token refused: %s", answer.get("error"))
            raise ActionError(403, "Action sign-in failed. Try again, or ask an administrator to check the action app.")
        # The ID token came straight from Entra's token endpoint over TLS, in answer to this app's own credential,
        # so its claims are read without checking the signature (OpenID Connect Core 3.1.3.7).
        claims = _payload(id_token)
        if (claims.get("aud") != self._client or (claims.get("tid") or "").lower() != self._tenant
                or claims.get("nonce") != pending.nonce):
            raise ActionError(403, "Action sign-in didn't check out. Try again.")
        if (claims.get("oid") or "").lower() != pending.oid:
            raise ActionError(403, "You signed in to the action app as someone else. Use the same account as for the dashboard.")
        if self._role not in (claims.get("roles") or []):
            raise ActionError(403, f"You don't have the {self._role} role.")
        return token


class Operator:
    """The actions, with everything outside the process injected: `findings` (spmfindings rows), `transport` (HTTP
    to Entra and Graph), `assertion` (the managed identity's token for the federated credential) and `action_log`
    (rows to SPM_Actions_CL)."""

    def __init__(self, *, tenant_id: str, client_id: str, redirect_uri: str, findings, transport, assertion,
                 action_log, names_in_logs: bool = False, clock=time.time, authority: str = "https://login.microsoftonline.com"):
        self._sign_in = DelegatedSignIn(
            tenant_id=tenant_id, client_id=client_id, redirect_uri=redirect_uri, scope=WRITE_SCOPE,
            role=OPERATOR_ROLE, transport=transport, assertion=assertion, clock=clock, authority=authority)
        self._findings = findings
        self._http = transport
        self._log = action_log
        self._names_in_logs = names_in_logs
        self._clock = clock
        self._results: dict[str, dict] = {}
        self._moved: dict[str, float] = {}  # finding id -> when it was moved or found gone, for every user
        self._lock = threading.Lock()

    # -- 1. confirm
    def start(self, user, finding_ids, return_to: str = "#/files") -> str:
        if not user.oid:
            raise ActionError(403, "Your sign-in has no object id, so the action can't be tied to you.")
        if not isinstance(finding_ids, list) or not finding_ids:
            raise ActionError(400, "Select at least one file.")
        if len(finding_ids) > MAX_FILES:
            raise ActionError(400, f"You can move up to {MAX_FILES} files at a time.")
        files = []
        for fid in finding_ids:
            drive_id, _, item_id = str(fid).partition("/")
            if not DRIVE_ID.fullmatch(drive_id) or not ITEM_ID.fullmatch(item_id):
                raise ActionError(400, "Unknown file.")
            if (drive_id, item_id) not in files:
                files.append((drive_id, item_id))
        if not RETURN_TO.fullmatch(return_to or ""):
            return_to = "#/files"
        return self._sign_in.begin(user, (files, return_to))

    def finish(self, user, args) -> tuple[str, str]:
        pending, token = self._sign_in.complete(user, args)
        files, return_to = pending.payload
        action_id = uuid.uuid4().hex
        records = [(d, i, self._findings.record(d, i)) for d, i in files]
        self._write_log(action_id, pending.upn, records, None)  # before anything moves; raises if it can't
        results = []
        deadline = self._clock() + BATCH_SECONDS
        try:
            for drive_id, item_id, record in records:
                results.append(self._recycle(token, drive_id, item_id, record) if self._clock() < deadline
                               else _outcome("NotTried"))
        finally:
            # Whatever happened, every file gets a result row: the ones not reached are "not tried".
            del token
            results += [_outcome("NotTried")] * (len(records) - len(results))
            self._write_log(action_id, pending.upn, records, results)
            # With its size: a moved file leaves the lists at once, so the page can't look the size up there.
            self._keep(pending.oid, action_id, {"results": [
                {"id": f"{d}/{i}", **r, **({"size": record["size"]} if record and record.get("size") is not None else {})}
                for (d, i, record), r in zip(records, results)]})
            log.warning("operator action %s: %s", action_id, ", ".join(r["code"] for r in results))  # codes only, no names
            with self._lock:
                for (d, i, _), r in zip(records, results):
                    if r["code"] in (MOVED, "Gone"):
                        self._moved[f"{d}/{i}"] = self._clock()
        return action_id, return_to

    def recently_moved(self) -> set[str]:
        """Finding ids moved or found gone in the last MOVED_SECONDS, so the lists can hide them before the next scan."""
        with self._lock:
            self._expire()
            return set(self._moved)

    def failed(self, user, message: str) -> str:
        """Keeps a refusal from `finish` under an id, so the page can show it without putting text in the URL."""
        action_id = uuid.uuid4().hex
        self._keep(user.oid, action_id, {"error": message})
        return action_id

    def _keep(self, oid: str, action_id: str, answer: dict) -> None:
        with self._lock:
            self._expire()
            mine = sorted((r["at"], a) for a, r in self._results.items() if r["oid"] == oid)
            for _, old in mine[: max(len(mine) - KEEP_PER_USER + 1, 0)]:
                del self._results[old]
            self._results[action_id] = {"oid": oid, "at": self._clock(), **answer}

    def result(self, user, action_id: str) -> dict:
        if not RESULT_ID.fullmatch(action_id or ""):
            raise ActionError(404, "No such action.")
        with self._lock:
            self._expire()
            found = self._results.get(action_id)
        if not found or found["oid"] != user.oid:
            raise ActionError(404, "No such action.")
        return {"error": found["error"]} if "error" in found else {"results": found["results"]}

    # -- the pieces
    def _recycle(self, token: str, drive_id: str, item_id: str, record: dict | None) -> dict:
        if record is None:
            return _outcome("NotFlagged")
        etag = record.get("eTag")
        if not etag:
            return _outcome("NoETag")
        status = self._http.delete(f"{GRAPH}/drives/{quote(drive_id, safe='!')}/items/{quote(item_id, safe='')}", token, etag)
        if status == 204:
            return {"ok": True, "code": MOVED}
        code = {0: "NoAnswer", 412: "Changed", 404: "Gone", 403: "NoAccess", 401: "NoAccess", 423: "Locked", 429: "Busy"}.get(
            status, "Busy" if status >= 500 else "Failed")
        return _outcome(code, status)

    def _write_log(self, action_id: str, upn: str, records, results) -> None:
        now = datetime.now(timezone.utc).isoformat()
        rows = []
        for n, (drive_id, item_id, record) in enumerate(records):
            r = results[n] if results else None
            rows.append({
                "TimeGenerated": now, "ActionId": action_id, "ActorUpn": upn, "Action": "Recycle",
                "SiteId": (record or {}).get("siteId"), "DriveId": drive_id, "ItemId": item_id,
                "FileName": (record or {}).get("name") if self._names_in_logs else None,
                "SizeBytes": (record or {}).get("size"),
                "Result": (r["code"] if r else "Requested"), "ErrorCode": (str(r["status"]) if r and r.get("status") else None),
            })
        try:
            self._log(rows)
        except Exception as exc:  # noqa: BLE001: any failure to log is reported the same way
            log.error("action log %s not written (%s): %s", action_id, "results" if results else "request", exc)
            if not results:
                raise ActionError(503, "The action log couldn't be written, so nothing was moved. Try again later.") from exc

    def _expire(self) -> None:
        now = self._clock()
        for aid in [a for a, r in self._results.items() if now - r["at"] > RESULT_SECONDS]:
            del self._results[aid]
        for fid in [f for f, at in self._moved.items() if now - at > MOVED_SECONDS]:
            del self._moved[fid]


def _outcome(code: str, status: int | None = None) -> dict:
    out = {"ok": False, "code": code, "reason": REASONS[code]}
    if status:
        out["status"] = status
    return out


def _payload(jwt: str) -> dict:
    try:
        part = jwt.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (IndexError, ValueError):
        return {}


# -- the real outside world


class FindingRecords:
    """An open finding's row in spmfindings, or None when it was closed since the snapshot."""

    def __init__(self, table):
        self._table = table

    def record(self, drive_id: str, item_id: str) -> dict | None:
        from azure.core.exceptions import ResourceNotFoundError

        from .names import key

        try:
            e = self._table.get_entity(key(drive_id), key(item_id), select=["siteId", "name", "size", "eTag"])
        except ResourceNotFoundError:
            return None
        size = e.get("size")
        size = getattr(size, "value", size)  # above 2 GB the table returns an Int64 EntityProperty, not an int
        return {"siteId": e.get("siteId"), "name": e.get("name"), "size": size, "eTag": e.get("eTag")}


class HttpTransport:
    """Two calls only: the token endpoint, and Graph's DELETE on one drive item."""

    TIMEOUT = 30         # the token endpoint
    DELETE_TIMEOUT = 10  # one file; 0 is returned when SharePoint doesn't answer (the outcome is then unknown)

    def token(self, url: str, form: dict) -> dict:
        import urllib.error
        import urllib.request

        request = urllib.request.Request(url, data=urlencode(form).encode(), method="POST",
                                         headers={"Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(request, timeout=self.TIMEOUT) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as exc:
            try:
                return json.loads(exc.read())
            except ValueError:
                return {"error": f"http {exc.code}"}

    def delete(self, url: str, token: str, etag: str) -> int:
        import urllib.error
        import urllib.request

        if not url.startswith(f"{GRAPH}/drives/") or "/permanentDelete" in url:
            raise ValueError("refused: not a drive item delete")
        request = urllib.request.Request(url, method="DELETE", headers={"Authorization": f"Bearer {token}", "If-Match": etag})
        try:
            with urllib.request.urlopen(request, timeout=self.DELETE_TIMEOUT) as response:
                return response.status
        except urllib.error.HTTPError as exc:
            return exc.code
        except (urllib.error.URLError, TimeoutError, OSError):
            return 0


class ActionLog:
    """Rows to SPM_Actions_CL through the Logs Ingestion API, on a data collection rule of its own."""

    def __init__(self, endpoint: str, immutable_id: str, credential):
        self._url = (f"{endpoint.rstrip('/')}/dataCollectionRules/{immutable_id}/streams/Custom-SPM_Actions_CL"
                     "?api-version=2023-01-01")
        self._cred = credential

    def __call__(self, rows: list[dict]) -> None:
        import urllib.request

        token = self._cred.get_token("https://monitor.azure.com/.default").token
        request = urllib.request.Request(self._url, data=json.dumps(rows).encode(), method="POST",
                                         headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=30) as response:
            if response.status not in (200, 204):
                raise RuntimeError(f"logs ingestion answered {response.status}")


def managed_identity_assertion(client_id: str):
    """A token of the web app's operator identity (user-assigned: only those can be a federated identity credential)
    for the operator app's federated credential."""
    from azure.identity import ManagedIdentityCredential

    credential = ManagedIdentityCredential(client_id=client_id)
    return lambda: credential.get_token("api://AzureADTokenExchange/.default").token
