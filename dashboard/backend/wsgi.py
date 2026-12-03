"""App Service startup: gunicorn --bind=0.0.0.0:8000 --workers=1 --threads=8 --timeout=120 wsgi:app

One worker, so every request shares the answers kept in memory (spmdash/cache.py); threads serve requests
side by side."""

import logging

from spmdash.app import create_app

logging.basicConfig(level=logging.INFO)
# The Azure SDKs log every request's headers at INFO: too much for App Service's log stream.
for noisy in ("azure.core.pipeline.policies.http_logging_policy", "azure.identity"):
    logging.getLogger(noisy).setLevel(logging.WARNING)
app = create_app()
