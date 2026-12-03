"""The Azure clients, with the web app's managed identity (DefaultAzureCredential: the managed identity in App
Service, your `az login` on a laptop)."""

from datetime import timedelta


class QueryFailed(Exception):
    pass


class LogsClient:
    """Runs one KQL query against the workspace and returns its rows as dicts."""

    def __init__(self, credential, timeout_seconds: int = 30):
        from azure.monitor.query import LogsQueryClient

        self._client = LogsQueryClient(credential)
        self._timeout = timeout_seconds

    def query(self, workspace_id: str, query: str) -> list[dict]:
        from azure.monitor.query import LogsQueryStatus

        # The queries set their own time filters; the timespan is only an upper bound.
        result = self._client.query_workspace(workspace_id, query, timespan=timedelta(days=95), server_timeout=self._timeout)
        if result.status != LogsQueryStatus.SUCCESS:
            raise QueryFailed("partial result")  # a partial answer would show wrong totals
        table = result.tables[0] if result.tables else None
        if table is None:
            return []
        names = list(table.columns)
        return [dict(zip(names, row)) for row in table.rows]


def credential():
    from azure.identity import DefaultAzureCredential

    return DefaultAzureCredential(exclude_interactive_browser_credential=True)


def findings_table(endpoint: str, cred):
    from azure.data.tables import TableClient

    return TableClient(endpoint=endpoint, table_name="spmfindings", credential=cred)
