"""Azure Functions entry points: two timer triggers, no HTTP triggers (the scanner has no inbound surface)."""

import logging

import azure.functions as func

from spm.auth import CachedTokenProvider, scanner_credential
from spm.config import Settings
from spm.emit import Emitter, IngestionSink
from spm.graph import GraphClient
from spm.http import RateLimiter, ReadOnlyClient, user_agent
from spm.runs import Scanner
from spm.sharepoint import SharePointClient
from spm.state import TableStateStore

logging.getLogger("azure").setLevel(logging.WARNING)  # azure-core logs every request URL at INFO

app = func.FunctionApp()


def build_scanner() -> Scanner:
    settings = Settings.from_env()
    credential = scanner_credential(settings.client_id)
    http = ReadOnlyClient(CachedTokenProvider(credential), settings.tenant_host, RateLimiter(settings.ru_per_minute),
                          user_agent=user_agent(settings.organisation))
    return Scanner(
        settings,
        TableStateStore(settings.state_table_endpoint, credential),
        GraphClient(http),
        SharePointClient(http, settings.tenant_host),
        Emitter(IngestionSink(settings.dcr_endpoint, settings.dcr_immutable_id, credential),
                file_names=settings.file_names_in_logs),
        http=http,
    )


@app.timer_trigger(schedule="%SPM_HOURLY_SCHEDULE%", arg_name="timer", run_on_startup=False, use_monitor=True)
def scan_hourly(timer: func.TimerRequest) -> None:
    row = build_scanner().hourly()
    logging.info("Hourly run %s: %s, %s items", row["RunId"], row["Status"], row["ItemsProcessed"])


@app.timer_trigger(schedule="%SPM_DAILY_SCHEDULE%", arg_name="timer", run_on_startup=False, use_monitor=True)
def scan_daily(timer: func.TimerRequest) -> None:
    row = build_scanner().daily()
    logging.info("Daily run %s: %s", row["RunId"], row["Status"])
