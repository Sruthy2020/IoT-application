"""
Agent blueprint package.

keep the blueprint wiring here so routes stay discoverable and imports remain
orderly. Templates live under `templates/agent/`.
"""

from __future__ import annotations

from flask import Blueprint

# name the blueprint "agent" so our endpoints are "agent.<route_name>"
agent_bp = Blueprint("agent", __name__, template_folder="templates")

# Import routes last to avoid circular imports
from . import routes  # noqa: E402,F401
