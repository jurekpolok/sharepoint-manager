"""The dashboard web app: the built frontend from static/, and a JSON API under /api. Delegated actions are optional.

Settings (App Service application settings):
  SPM_WORKSPACE_ID        Log Analytics workspace (customer) id of law-spm
  SPM_TENANT_ID           the organisation's Entra tenant id; sign-ins from any other tenant are refused
  SPM_TABLE_ENDPOINT      https://<account>.table.core.windows.net, for file names when they aren't in the logs
  SPM_FILE_NAMES_IN_LOGS  "false" when the scanner keeps names out of Log Analytics (default "true", like the scanner)
  SPM_CACHE_SECONDS       how often the kept answers are rebuilt in the background (default 600; "0" turns the
                          cache off, so every request queries Log Analytics)
  SPM_OPERATOR_CLIENT_ID  the operator app registration (v0.3 actions). Empty: the dashboard is read-only
  SPM_ACTIONS_DCR_ENDPOINT, SPM_ACTIONS_DCR_IMMUTABLE_ID
                          the data collection rule for SPM_Actions_CL; required with the operator app
  SPM_OPERATOR_IDENTITY_CLIENT_ID
                          the user-assigned identity that is the operator app's federated credential
  SPM_ARCHIVE_SYNC_CLIENT_ID, SPM_ARCHIVE_SYNC_IDENTITY_CLIENT_ID, SPM_SHAREPOINT_TENANT
                          the separate archive sync app, its federated identity, and the SharePoint tenant name
  SPM_AUTH_MODE           "easyauth" (default). "dev" signs everyone in as a reader, for a laptop only: it is
                          refused when the app runs in App Service (WEBSITE_SITE_NAME is set)
"""

import gzip
import logging
import os
import re
from pathlib import Path

from flask import Flask, abort, g, jsonify, redirect, request, send_from_directory

from . import actions, archive, auth, kql
from .cache import Busy, Cache
from .queries import PAGE_SIZE, Queries

log = logging.getLogger("spmdash")

STATIC = Path(__file__).resolve().parent.parent / "static"

SECURITY_HEADERS = {
    # Everything is bundled (no CDN); React sets styles through the DOM, which CSP doesn't block.
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
                               "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; "
                               "frame-ancestors 'none'; form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
}


class NoCache:
    """Every request queries Log Analytics: tests, and SPM_CACHE_SECONDS=0."""

    def get(self, key, compute):
        return compute()


def create_app(queries: Queries | None = None, settings: dict | None = None, cache=None, operator=None, archive_sync=None) -> Flask:
    env = settings if settings is not None else dict(os.environ)
    mode = env.get("SPM_AUTH_MODE", "easyauth")
    if mode not in ("easyauth", "dev"):
        raise RuntimeError("SPM_AUTH_MODE must be easyauth or dev")
    if mode == "dev" and env.get("WEBSITE_SITE_NAME"):
        raise RuntimeError("SPM_AUTH_MODE=dev is refused in App Service")
    tenant_id = env.get("SPM_TENANT_ID", "")
    # The dashboard's own address (a custom domain). Set: a request to any other host name, such as the
    # azurewebsites.net one, is sent there, so everyone uses one address. Empty: every host name is served.
    canonical_host = env.get("SPM_CANONICAL_HOST", "").strip().lower()
    if canonical_host and not re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+", canonical_host):
        raise RuntimeError("SPM_CANONICAL_HOST must be a host name only, such as dashboard.contoso.com")
    if mode == "easyauth" and not tenant_id:
        raise RuntimeError("SPM_TENANT_ID is required")
    if queries is None:
        queries = _queries_from(env)
        cache = _cache_from(env, queries) if cache is None else cache
    cache = cache or NoCache()
    if operator is None and env.get("SPM_OPERATOR_CLIENT_ID", "").strip():
        operator = _operator_from(env, canonical_host)
    if archive_sync is None and env.get("SPM_ARCHIVE_SYNC_CLIENT_ID", "").strip():
        try:
            archive_sync = archive.from_settings(env, canonical_host)
        except RuntimeError as exc:  # e.g. no dashboardHost, or a package built without the reader: keep the dashboard up
            log.error("Archive sync is off: %s", exc)

    def kept(name, *args, **kwargs):
        return cache.get((name, args, tuple(sorted(kwargs.items()))), lambda: getattr(queries, name)(*args, **kwargs))

    def known_site(value):
        """A checked, lower-cased site id that is in the kept site list, or None. Only these reach a query of their
        own, so made-up ids can't fill the cache or start a Log Analytics query each."""
        site_id = kql.site_id(value)
        return site_id if any(str(row.get("SiteId", "")).lower() == site_id for row in kept("sites")) else None

    app = Flask(__name__, static_folder=None)
    app.json.sort_keys = False

    @app.before_request
    def sign_in():
        if request.path.startswith("/.auth/"):
            return None
        if canonical_host and request.host.split(":")[0].lower() != canonical_host:
            # The target is built from the setting, never from the request's host, so this can't send anyone
            # to another site. Sign-in on the new address is silent: the Entra session is already there.
            return redirect(f"https://{canonical_host}{request.full_path.rstrip('?')}", 301)
        if mode == "dev":
            g.user = auth.User(name="local developer", roles=frozenset({auth.READER}))
            return None
        try:
            g.user = auth.from_header(request.headers.get("X-MS-CLIENT-PRINCIPAL"), tenant_id)
        except auth.Unauthorized as exc:
            log.warning("sign-in refused: %s", exc)
            return _error(401, "Sign in first.")
        if not g.user.can_read:
            return _error(403, "You don't have a SharePoint Manager role. Ask an administrator for SPM.Reader.")
        return None

    @app.after_request
    def headers(response):
        response.headers.update(SECURITY_HEADERS)
        if request.path.startswith("/api/actions"):  # path only: the callback's query holds the sign-in code
            log.warning("action request %s %s -> %s", request.method, request.path, response.status_code)
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
            _gzip(response)
        return response

    @app.errorhandler(kql.BadRequest)
    def bad_request(exc):
        return _error(400, str(exc))

    @app.errorhandler(Busy)
    def busy(exc):
        log.warning("request %s gave up waiting: %s", request.path, exc)
        return _error(503, "The data is still loading. Try again in a minute.")

    @app.errorhandler(Exception)
    def failed(exc):
        if hasattr(exc, "code") and isinstance(exc.code, int):  # Flask's own 404, 405
            if exc.code >= 500:
                log.error("request %s failed: %r", request.path, getattr(exc, "original_exception", exc))
            return _error(exc.code, getattr(exc, "name", "Error"))
        log.exception("request failed")
        return _error(502, "The data couldn't be read. Try again in a minute.")

    # -- the authenticated API
    @app.get("/api/me")
    def me():
        # namesInLogs: the Privacy page says how long flagged file names are kept (90 days in Log Analytics, or
        # only while the file is flagged when Log Analytics holds ids only).
        archive_flags = {"archiveSync": auth.ARCHIVE_SYNC in g.user.roles and bool(g.user.oid)} if archive_sync else {}
        return jsonify(name=g.user.name, roles=sorted(g.user.roles), actions=operator is not None,
                       namesInLogs=queries.names_in_logs, **archive_flags)

    # -- delegated actions: recycle files or sync the archive inventory
    @app.errorhandler(actions.ActionError)
    def action_refused(exc):
        return _error(exc.status, str(exc))

    @app.post("/api/actions/recycle")
    def recycle():
        if operator is None:
            return _error(404, "Actions are off.")
        # A custom header and a JSON body: a form or link on another site can't send this request.
        if request.headers.get("X-SPM-Action") != "1" or not request.is_json:
            return _error(400, "Bad request.")
        # The operator app checks its own SPM.Operator role at sign-in, and that is what counts. This is the same
        # role on the dashboard app, the one that shows the buttons: a reader is told so here, before any sign-in.
        if auth.OPERATOR not in g.user.roles:
            return _error(403, "You need the SPM.Operator role to move files.")
        body = request.get_json(silent=True) or {}
        url = operator.start(g.user, body.get("findingIds"), str(body.get("returnTo") or "#/files"))
        return jsonify(signInUrl=url)

    @app.get("/api/actions/callback")
    def recycle_callback():
        if operator is None:
            return _error(404, "Actions are off.")
        try:
            action_id, return_to = operator.finish(g.user, request.args)
        except actions.ActionError as exc:
            log.warning("operator action refused: %s", exc)
            action_id, return_to = operator.failed(g.user, str(exc)), "#/files"
        except Exception:  # noqa: BLE001: Entra, the managed identity or the findings table didn't answer
            log.exception("operator action failed")
            action_id, return_to = operator.failed(g.user, "The action couldn't be completed. Check the files "
                                                             "before you try again: some may have moved."), "#/files"
        return redirect(f"/?action={action_id}{return_to}", 303)

    @app.get("/api/actions/<action_id>")
    def action_result(action_id):
        if operator is None:
            return _error(404, "Actions are off.")
        return jsonify(operator.result(g.user, action_id))

    @app.post("/api/archive-sync")
    def start_archive_sync():
        if archive_sync is None:
            return _error(404, "Archive sync is off.")
        if request.headers.get("X-SPM-Action") != "1" or not request.is_json:
            return _error(400, "Bad request.")
        if auth.ARCHIVE_SYNC not in g.user.roles:
            return _error(403, "You need the SPM.ArchiveSync role to sync archived sites.")
        return jsonify(signInUrl=archive_sync.start(g.user))

    @app.get("/api/archive-sync/callback")
    def archive_sync_callback():
        if archive_sync is None:
            return _error(404, "Archive sync is off.")
        if auth.ARCHIVE_SYNC not in g.user.roles:
            return _error(403, "You need the SPM.ArchiveSync role to sync archived sites.")
        try:
            archive_sync.finish(g.user, request.args, in_scope=[row.get("SiteUrl") for row in kept("sites")])
        except actions.ActionError as exc:
            log.warning("Archive sync refused for %s (%d)", g.user.oid, exc.status)
            result = {400: "expired", 403: "denied", 409: "conflict"}.get(exc.status, "failed")
        except Exception as exc:
            log.error("Archive sync failed for %s (%s)", g.user.oid, type(exc).__name__)
            result = "failed"
        else:
            result = "saved"
        return redirect(f"/?archiveSync={result}#/archive", 303)

    @app.get("/api/tenant")
    def tenant():
        return jsonify(kept("tenant"))

    @app.get("/api/sites")
    def sites():
        return jsonify(kept("sites"))

    @app.get("/api/sites/<path:site_id>")
    def site(site_id):
        site_id = known_site(site_id)
        found = kept("site", site_id) if site_id else None
        return jsonify(found) if found else _error(404, "No such site in the latest snapshot.")

    @app.get("/api/recycle-bins")
    def recycle_bins():
        return jsonify(kept("recycle_bins"))

    @app.get("/api/findings/summary")
    def finding_summary():
        return jsonify(kept("finding_summary"))

    @app.get("/api/findings")
    def findings():
        a = request.args
        finding_type, site, page_no = kql.finding_type(a.get("type")), _site_arg(a.get("site")), kql.page(a.get("page"))
        if site and not known_site(site):  # not in the latest snapshot: it has no findings, and needs no query
            return jsonify(total=0, page=page_no, pageSize=PAGE_SIZE, namesAvailable=True, rows=[])
        return jsonify(kept("findings", finding_type, site, page_no, approved=a.get("approved") == "true"))

    @app.get("/api/findings/snapshot")
    def findings_snapshot():
        snapshot = kept("findings_snapshot")
        if operator is None:
            return jsonify(snapshot)
        # Moved by an operator since the snapshot: hidden for everyone until the next scan drops them.
        gone = operator.recently_moved() | set(kept("recent_moves"))
        if not gone:
            return jsonify(snapshot)
        rows = [r for r in snapshot["rows"] if f"{r.get('DriveId')}/{r.get('ItemId')}" not in gone]
        return jsonify({**snapshot, "rows": rows})

    @app.get("/api/libraries")
    def libraries():
        return jsonify(kept("libraries"))

    @app.get("/api/storage-history")
    def storage_history():
        return jsonify(kept("storage_history"))

    @app.get("/api/duplicates")
    def duplicates():
        return jsonify(kept("duplicates", kql.page(request.args.get("page"))))

    @app.get("/api/changes")
    def changes():
        return jsonify(kept("changes", kql.window(request.args.get("window"))))

    @app.get("/api/runs")
    def runs():
        return jsonify(kept("runs"))

    # -- the frontend: files from static/, and index.html for anything else outside /api.
    @app.get("/", defaults={"path": "index.html"})
    @app.get("/<path:path>")
    def frontend(path):
        if path.startswith("api/"):
            abort(404)
        if (STATIC / path).is_file():
            return send_from_directory(STATIC, path)
        return send_from_directory(STATIC, "index.html")

    return app


def _gzip(response) -> None:
    """Compress JSON answers: the findings snapshot repeats long ids and shrinks about tenfold."""
    if (response.direct_passthrough or response.status_code != 200 or "gzip" not in request.headers.get("Accept-Encoding", "")
            or response.content_length is None or response.content_length < 2048):
        return
    response.set_data(gzip.compress(response.get_data(), compresslevel=5))
    response.headers["Content-Encoding"] = "gzip"
    response.vary.add("Accept-Encoding")


def _site_arg(value):
    return kql.site_id(value) if value else None


def _error(status: int, message: str):
    response = jsonify(error=message)
    response.status_code = status
    return response


# What the front page loads (data/live.js), built at startup so the first reader doesn't wait.
FRONT_PAGE = [("tenant",), ("sites",), ("libraries",), ("recycle_bins",), ("storage_history",), ("findings_snapshot",),
              ("runs",)] + [("changes", w) for w in ("run", "d1", "d7", "d30")]


def _cache_from(env: dict, queries: Queries):
    seconds = int(env.get("SPM_CACHE_SECONDS", "600"))
    if seconds <= 0:
        return NoCache()
    cache = Cache(interval=seconds, max_age=max(3600, 3 * seconds))
    cache.start([((name, tuple(args), ()), (lambda n=name, a=args: getattr(queries, n)(*a)))
                 for name, *args in FRONT_PAGE])
    return cache


def _operator_from(env: dict, canonical_host: str):
    from . import data

    missing = [k for k in ("SPM_ACTIONS_DCR_ENDPOINT", "SPM_ACTIONS_DCR_IMMUTABLE_ID", "SPM_TABLE_ENDPOINT",
                           "SPM_OPERATOR_IDENTITY_CLIENT_ID") if not env.get(k)]
    if missing or not canonical_host:
        raise RuntimeError("the operator app needs " + ", ".join(missing + ([] if canonical_host else ["SPM_CANONICAL_HOST"])))
    cred = data.credential()
    return actions.Operator(
        tenant_id=env["SPM_TENANT_ID"], client_id=env["SPM_OPERATOR_CLIENT_ID"].strip(),
        redirect_uri=f"https://{canonical_host}/api/actions/callback",
        findings=actions.FindingRecords(data.findings_table(env["SPM_TABLE_ENDPOINT"], cred)),
        transport=actions.HttpTransport(), assertion=actions.managed_identity_assertion(env["SPM_OPERATOR_IDENTITY_CLIENT_ID"]),
        action_log=actions.ActionLog(env["SPM_ACTIONS_DCR_ENDPOINT"], env["SPM_ACTIONS_DCR_IMMUTABLE_ID"], cred),
        names_in_logs=env.get("SPM_FILE_NAMES_IN_LOGS", "true").lower() != "false")


def _queries_from(env: dict) -> Queries:
    from . import data
    from .names import FindingNames

    workspace = env.get("SPM_WORKSPACE_ID")
    if not workspace:
        raise RuntimeError("SPM_WORKSPACE_ID is required")
    cred = data.credential()
    names_in_logs = env.get("SPM_FILE_NAMES_IN_LOGS", "true").lower() != "false"
    names = None
    if not names_in_logs:
        endpoint = env.get("SPM_TABLE_ENDPOINT")
        if not endpoint:
            raise RuntimeError("SPM_TABLE_ENDPOINT is required when file names aren't in Log Analytics")
        names = FindingNames(data.findings_table(endpoint, cred))
    return Queries(data.LogsClient(cred), workspace, names=names, names_in_logs=names_in_logs)
