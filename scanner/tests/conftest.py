from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime

import httpx
import pytest

from spm.config import MIB, Settings
from spm.http import RateLimiter, ReadOnlyClient

TENANT = "contoso.sharepoint.com"
NOW = datetime(2026, 10, 26, 13, 5, tzinfo=UTC)


class FakeTokens:
    def __init__(self) -> None:
        self.scopes: list[str] = []

    def token(self, scope: str) -> str:
        self.scopes.append(scope)
        return "fake-token"


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


@pytest.fixture
def settings() -> Settings:
    return Settings(tenant_host=TENANT, duplicate_min_bytes=50 * MIB, ru_per_minute=6000)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def make_client(clock: FakeClock) -> Callable[[Callable[[httpx.Request], httpx.Response]], ReadOnlyClient]:
    def factory(handler: Callable[[httpx.Request], httpx.Response]) -> ReadOnlyClient:
        limiter = RateLimiter(60_000, clock=clock, sleep=clock.sleep)
        return ReadOnlyClient(FakeTokens(), TENANT, limiter, transport=httpx.MockTransport(handler),
                              sleep=clock.sleep, clock=clock)
    return factory


def json_response(body: dict, status: int = 200, headers: dict | None = None) -> httpx.Response:
    return httpx.Response(status, content=json.dumps(body).encode(), headers={"Content-Type": "application/json", **(headers or {})})
