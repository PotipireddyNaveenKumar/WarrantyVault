import sqlite3
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager
from flask_wtf.csrf import CSRFProtect
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_migrate import Migrate
from sqlalchemy import event
from sqlalchemy.engine import Engine


db = SQLAlchemy()

login_manager = LoginManager()
login_manager.login_view = 'auth.login'
login_manager.login_message = 'Please log in to access this page.'
login_manager.login_message_category = 'warning'

csrf = CSRFProtect()

limiter = Limiter(
    key_func=get_remote_address,
    default_limits=[]
)

migrate = Migrate()


def _set_sqlite_pragma(dbapi_connection, connection_record):
    """Enable foreign-key enforcement for SQLite database connections."""
    if isinstance(dbapi_connection, sqlite3.Connection):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


if not event.contains(Engine, "connect", _set_sqlite_pragma):
    event.listen(Engine, "connect", _set_sqlite_pragma)

