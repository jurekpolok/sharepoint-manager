"""Access tokens for the two audiences the scanner uses: Microsoft Graph and the tenant's SharePoint host."""

from __future__ import annotations

import os
import threading
import time

from azure.core.credentials import TokenCredential
from azure.identity import DefaultAzureCredential, ManagedIdentityCredential


def scanner_credential(client_id: str | None) -> TokenCredential:
    """The user-assigned managed identity in Azure. Locally (admin CLI only) the developer's own sign-in."""
    if os.environ.get("WEBSITE_INSTANCE_ID") or os.environ.get("IDENTITY_ENDPOINT"):
        return ManagedIdentityCredential(client_id=client_id)
    return DefaultAzureCredential(managed_identity_client_id=client_id, exclude_interactive_browser_credential=True)


class CachedTokenProvider:
    """Caches one token per scope and refreshes it five minutes before it expires."""

    def __init__(self, credential: TokenCredential) -> None:
        self._credential = credential
        self._cache: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()

    def token(self, scope: str) -> str:
        with self._lock:
            cached = self._cache.get(scope)
            if cached and cached[1] - 300 > time.time():
                return cached[0]
            access = self._credential.get_token(scope)
            self._cache[scope] = (access.token, float(access.expires_on))
            return access.token
