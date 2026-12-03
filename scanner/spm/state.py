"""Scanner state: sites, per-library delta cursors and counters, a compact item index (no file names),
findings (names and URLs of flagged files only), the duplicate hash index, the version checks of large files
(counts and bytes, no names) and the run lease.

`InMemoryStateStore` backs the tests; `TableStateStore` is the Azure Table Storage implementation."""

from __future__ import annotations

import json
import threading
import time
from collections import defaultdict
from collections.abc import Iterable, Iterator
from typing import Any, Protocol


def key(value: str) -> str:
    """Table keys can't contain / \\ # ? or control characters. Percent-encode them (and % itself)."""
    out = []
    for ch in value:
        code = ord(ch)
        out.append(f"%{code:02X}" if ch in "/\\#?%" or code < 32 or 127 <= code < 160 else ch)
    return "".join(out)


class StateStore(Protocol):
    def archive_inventory(self) -> dict | None: ...
    def get_site(self, site_id: str) -> dict | None: ...
    def put_site(self, site: dict) -> None: ...
    def list_sites(self) -> list[dict]: ...
    def get_drive(self, drive_id: str) -> dict | None: ...
    def put_drive(self, drive: dict) -> None: ...
    def list_drives(self) -> list[dict]: ...
    def get_items(self, drive_id: str, item_ids: Iterable[str]) -> dict[str, dict]: ...
    def upsert_items(self, drive_id: str, items: dict[str, dict]) -> None: ...
    def delete_items(self, drive_id: str, item_ids: Iterable[str]) -> None: ...
    def iter_items(self, drive_id: str) -> Iterator[tuple[str, dict]]: ...
    def children_of(self, drive_id: str, parent_id: str) -> list[tuple[str, dict]]: ...
    def get_finding(self, drive_id: str, item_id: str) -> dict | None: ...
    def upsert_finding(self, drive_id: str, item_id: str, finding: dict) -> None: ...
    def delete_finding(self, drive_id: str, item_id: str) -> None: ...
    def iter_findings(self, drive_id: str | None = None) -> Iterator[tuple[str, str, dict]]: ...
    def put_hash(self, hash_key: str, member: str, data: dict) -> None: ...
    def delete_hash(self, hash_key: str, member: str) -> None: ...
    def iter_hash_groups(self) -> Iterator[tuple[str, list[tuple[str, dict]]]]: ...
    def version_checks(self) -> dict[str, dict]: ...
    def put_version_check(self, member: str, data: dict) -> None: ...
    def delete_version_check(self, member: str) -> None: ...
    def try_acquire_lease(self, owner: str, seconds: float) -> bool: ...
    def release_lease(self, owner: str) -> None: ...


class InMemoryStateStore:
    def __init__(self, clock=time.time) -> None:
        self.inventory: dict | None = None
        self.sites: dict[str, dict] = {}
        self.drives: dict[str, dict] = {}
        self.items: dict[str, dict[str, dict]] = defaultdict(dict)
        self.findings: dict[str, dict[str, dict]] = defaultdict(dict)
        self.hashes: dict[str, dict[str, dict]] = defaultdict(dict)
        self.versions: dict[str, dict] = {}
        self.lease: dict | None = None
        self._clock = clock
        self._lock = threading.RLock()

    def archive_inventory(self):
        return _copy(self.inventory)

    def get_site(self, site_id):
        return _copy(self.sites.get(site_id))

    def put_site(self, site):
        with self._lock:
            self.sites[site["siteId"]] = _copy(site)

    def list_sites(self):
        return [_copy(s) for s in self.sites.values()]

    def get_drive(self, drive_id):
        return _copy(self.drives.get(drive_id))

    def put_drive(self, drive):
        with self._lock:
            self.drives[drive["driveId"]] = _copy(drive)

    def list_drives(self):
        return [_copy(d) for d in self.drives.values()]

    def get_items(self, drive_id, item_ids):
        part = self.items.get(drive_id, {})
        return {i: _copy(part[i]) for i in item_ids if i in part}

    def upsert_items(self, drive_id, items):
        with self._lock:
            for item_id, record in items.items():
                self.items[drive_id][item_id] = _copy(record)

    def delete_items(self, drive_id, item_ids):
        with self._lock:
            for item_id in item_ids:
                self.items[drive_id].pop(item_id, None)

    def iter_items(self, drive_id):
        yield from [(i, _copy(r)) for i, r in self.items.get(drive_id, {}).items()]

    def children_of(self, drive_id, parent_id):
        return [(i, _copy(r)) for i, r in self.items.get(drive_id, {}).items() if r.get("parentId") == parent_id]

    def get_finding(self, drive_id, item_id):
        return _copy(self.findings.get(drive_id, {}).get(item_id))

    def upsert_finding(self, drive_id, item_id, finding):
        with self._lock:
            self.findings[drive_id][item_id] = _copy(finding)

    def delete_finding(self, drive_id, item_id):
        with self._lock:
            self.findings.get(drive_id, {}).pop(item_id, None)

    def iter_findings(self, drive_id=None):
        drives = [drive_id] if drive_id else list(self.findings)
        for d in drives:
            for i, f in list(self.findings.get(d, {}).items()):
                yield d, i, _copy(f)

    def put_hash(self, hash_key, member, data):
        with self._lock:
            self.hashes[hash_key][member] = _copy(data)

    def delete_hash(self, hash_key, member):
        with self._lock:
            self.hashes.get(hash_key, {}).pop(member, None)

    def iter_hash_groups(self):
        for hash_key in sorted(self.hashes):
            members = sorted(self.hashes[hash_key].items())
            if members:
                yield hash_key, [(m, _copy(d)) for m, d in members]

    def version_checks(self):
        return {m: _copy(d) for m, d in self.versions.items()}

    def put_version_check(self, member, data):
        with self._lock:
            self.versions[member] = _copy(data)

    def delete_version_check(self, member):
        with self._lock:
            self.versions.pop(member, None)

    def try_acquire_lease(self, owner, seconds):
        with self._lock:
            now = self._clock()
            if self.lease and self.lease["owner"] != owner and self.lease["expires"] > now:
                return False
            self.lease = {"owner": owner, "expires": now + seconds}
            return True

    def release_lease(self, owner):
        with self._lock:
            if self.lease and self.lease["owner"] == owner:
                self.lease = None


def _copy(value: Any) -> Any:
    return None if value is None else json.loads(json.dumps(value))


# ---------------------------------------------------------------- Azure Table Storage

TABLES = {"sites": "spmsites", "drives": "spmdrives", "items": "spmitems", "findings": "spmfindings",
          "hashes": "spmhashes", "versions": "spmversions", "lease": "spmlease"}
_JSON_SUFFIX = "Json"


def _to_entity(pk: str, rk: str, data: dict) -> dict:
    from azure.data.tables import EdmType, EntityProperty

    entity: dict[str, Any] = {"PartitionKey": key(pk), "RowKey": key(rk)}
    for name, value in data.items():
        if value is None:
            continue
        if isinstance(value, (dict, list)):
            entity[name + _JSON_SUFFIX] = json.dumps(value, separators=(",", ":"))
        elif isinstance(value, int) and not isinstance(value, bool) and not -(2**31) <= value < 2**31:
            entity[name] = EntityProperty(value, EdmType.INT64)  # the SDK refuses ints beyond Int32 otherwise
        else:
            entity[name] = value
    return entity


def _from_entity(entity: Any) -> dict:
    data = {}
    for name, value in dict(entity).items():
        if name in ("PartitionKey", "RowKey", "Timestamp", "etag"):
            continue
        if name.endswith(_JSON_SUFFIX):
            data[name[: -len(_JSON_SUFFIX)]] = json.loads(value)
        else:
            data[name] = getattr(value, "value", value)
    return data


class TableStateStore:
    def __init__(self, endpoint: str, credential, *, service=None) -> None:
        from azure.data.tables import TableServiceClient

        service = service or TableServiceClient(endpoint=endpoint, credential=credential)
        self._service = service
        self._t = {name: service.create_table_if_not_exists(table) for name, table in TABLES.items()}

    @classmethod
    def from_connection_string(cls, connection_string: str) -> TableStateStore:
        """For the Azurite integration tests only. Production uses the managed identity, never a key."""
        from azure.data.tables import TableServiceClient

        return cls("", None, service=TableServiceClient.from_connection_string(connection_string))

    # -- helpers
    def _get(self, table: str, pk: str, rk: str) -> dict | None:
        from azure.core.exceptions import ResourceNotFoundError

        try:
            return _from_entity(self._t[table].get_entity(key(pk), key(rk)))
        except ResourceNotFoundError:
            return None

    def _upsert(self, table: str, pk: str, rk: str, data: dict) -> None:
        from azure.data.tables import UpdateMode

        self._t[table].upsert_entity(_to_entity(pk, rk, data), mode=UpdateMode.REPLACE)

    def _batch(self, table: str, pk: str, operations: list[tuple[str, dict]]) -> None:
        for start in range(0, len(operations), 100):
            self._t[table].submit_transaction(operations[start:start + 100])

    def _query(self, table: str, flt: str, params: dict | None = None) -> Iterator[Any]:
        return self._t[table].query_entities(flt, parameters=params or {})

    # -- sites and drives
    def archive_inventory(self):
        from azure.core.exceptions import ResourceNotFoundError

        try:
            entity = self._service.get_table_client("spmarchiveinventory").get_entity("archive", "current")
        except ResourceNotFoundError:
            return None
        return _from_entity(entity)

    def get_site(self, site_id):
        return self._get("sites", "site", site_id)

    def put_site(self, site):
        self._upsert("sites", "site", site["siteId"], site)

    def list_sites(self):
        return [_from_entity(e) for e in self._query("sites", "PartitionKey eq 'site'")]

    def get_drive(self, drive_id):
        return self._get("drives", "drive", drive_id)

    def put_drive(self, drive):
        self._upsert("drives", "drive", drive["driveId"], drive)

    def list_drives(self):
        return [_from_entity(e) for e in self._query("drives", "PartitionKey eq 'drive'")]

    # -- item index
    def get_items(self, drive_id, item_ids):
        found = {}
        for item_id in item_ids:
            record = self._get("items", drive_id, item_id)
            if record is not None:
                found[item_id] = record
        return found

    def upsert_items(self, drive_id, items):
        from azure.data.tables import UpdateMode

        ops = [("upsert", _to_entity(drive_id, item_id, rec), {"mode": UpdateMode.REPLACE}) for item_id, rec in items.items()]
        self._batch("items", drive_id, ops)

    def delete_items(self, drive_id, item_ids):
        for item_id in item_ids:
            self._t["items"].delete_entity(key(drive_id), key(item_id))

    def iter_items(self, drive_id):
        for e in self._query("items", "PartitionKey eq @pk", {"pk": key(drive_id)}):
            yield _unkey(e["RowKey"]), _from_entity(e)

    def children_of(self, drive_id, parent_id):
        flt = "PartitionKey eq @pk and parentId eq @parent"
        return [(_unkey(e["RowKey"]), _from_entity(e)) for e in self._query("items", flt, {"pk": key(drive_id), "parent": parent_id})]

    # -- findings
    def get_finding(self, drive_id, item_id):
        return self._get("findings", drive_id, item_id)

    def upsert_finding(self, drive_id, item_id, finding):
        self._upsert("findings", drive_id, item_id, finding)

    def delete_finding(self, drive_id, item_id):
        self._t["findings"].delete_entity(key(drive_id), key(item_id))

    def iter_findings(self, drive_id=None):
        rows = self._query("findings", "PartitionKey eq @pk", {"pk": key(drive_id)}) if drive_id else self._t["findings"].list_entities()
        for e in rows:
            yield _unkey(e["PartitionKey"]), _unkey(e["RowKey"]), _from_entity(e)

    # -- duplicate hash index
    def put_hash(self, hash_key, member, data):
        self._upsert("hashes", hash_key, member, data)

    def delete_hash(self, hash_key, member):
        self._t["hashes"].delete_entity(key(hash_key), key(member))

    def iter_hash_groups(self):
        current, members = None, []
        for e in self._t["hashes"].list_entities():  # Table Storage returns entities ordered by PartitionKey
            pk = _unkey(e["PartitionKey"])
            if pk != current and members:
                yield current, members
                members = []
            current = pk
            members.append((_unkey(e["RowKey"]), _from_entity(e)))
        if members:
            yield current, members

    # -- version checks of large files (check C2)
    def version_checks(self):
        return {_unkey(e["RowKey"]): _from_entity(e) for e in self._query("versions", "PartitionKey eq 'version'")}

    def put_version_check(self, member, data):
        self._upsert("versions", "version", member, data)

    def delete_version_check(self, member):
        self._t["versions"].delete_entity("version", key(member))

    # -- run lease (one scanner run at a time)
    def try_acquire_lease(self, owner, seconds):
        from azure.core import MatchConditions
        from azure.core.exceptions import HttpResponseError, ResourceExistsError, ResourceNotFoundError
        from azure.data.tables import UpdateMode

        table, now = self._t["lease"], time.time()
        entity = {"PartitionKey": "lease", "RowKey": "scanner", "owner": owner, "expires": now + seconds}
        try:
            current = table.get_entity("lease", "scanner")
        except ResourceNotFoundError:
            try:
                table.create_entity(entity)
                return True
            except ResourceExistsError:
                return False
        if current["owner"] != owner and float(current["expires"]) > now:
            return False
        try:
            table.update_entity(entity, mode=UpdateMode.REPLACE, etag=current.metadata["etag"],
                                match_condition=MatchConditions.IfNotModified)
            return True
        except HttpResponseError:
            return False

    def release_lease(self, owner):
        from azure.core.exceptions import ResourceNotFoundError

        try:
            current = self._t["lease"].get_entity("lease", "scanner")
            if current["owner"] == owner:
                self._t["lease"].delete_entity("lease", "scanner")
        except ResourceNotFoundError:
            pass


def _unkey(value: str) -> str:
    from urllib.parse import unquote

    return unquote(value)
