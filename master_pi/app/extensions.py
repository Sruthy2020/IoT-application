"""Application-wide Flask-SQLAlchemy and Flask Migrate initialization.

The naming_convention helps Alembic produce stable constraint/index names
and simplifies cross-database migrations.
"""

from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
from sqlalchemy import MetaData

# Consistent naming for constraints and indexes
metadata = MetaData(
    naming_convention={
        "ix": "ix_%(column_0_label)s",
        "uq": "uq_%(table_name)s_%(column_0_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
        "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
        "pk": "pk_%(table_name)s",
    }
)

# Global db/migrate instances imported by the app
db = SQLAlchemy(metadata=metadata)

# Compare settings make autogenerate diffs more accurate across environments
migrate = Migrate(compare_type=True, compare_server_default=True, render_as_batch=True)
