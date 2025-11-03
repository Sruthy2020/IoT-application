from flask import Blueprint

# Create the admin blueprint; mounted at /admin
admin_bp = Blueprint(
    "admin",
    __name__,
    template_folder="templates",
    url_prefix="/admin",
)

from . import routes  # noqa