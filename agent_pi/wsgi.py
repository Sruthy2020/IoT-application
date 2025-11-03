"""
WSGI entrypoint.

Expose the Flask application object so WSGI servers (Gunicorn, uWSGI)
and `flask run` can import it cleanly.
"""

from app import create_app

# Our app factory builds and configures everything we need.
app = create_app()
