from flask import Blueprint

# Create the authentication blueprint and mount it under /auth
auth_bp = Blueprint("auth", __name__, template_folder="templates", url_prefix="/auth")

# Import routes so Flask registers the handlers when this module is imported
from . import routes  # noqa