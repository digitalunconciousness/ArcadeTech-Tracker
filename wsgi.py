# Copyright Greybard Diagnostic and Design. AGPL-3.0 with an attribution term: see NOTICE.
"""Entry point for waitress (shop-hub.service) and the flask CLI."""

from app import create_app

app = create_app()
