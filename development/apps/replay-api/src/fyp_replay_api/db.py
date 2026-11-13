"""Guarded application-only engines; request transactions are read-only snapshots."""
from contextlib import contextmanager
import os
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy import create_engine, event, text
from sqlalchemy.exc import DBAPIError, TimeoutError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from .errors import ApiError

CLUSTER_ID = "fyp-replay-p2-local-20260930-7836150f"
OPERATION_ROOT = Path("C:/Users/Admin/Documents/ChatGPT") / CLUSTER_ID
ROLES = frozenset({"fyp_api_reader", "fyp_migrator", "fyp_catalog_importer", "fyp_catalog_activator"})


def guard_operator_url(value, role, *, test_only=False):
    """Reject alternate databases/credentials without reflecting caller text."""
    if hasattr(value, "get_secret_value"):
        value = value.get_secret_value()
    try:
        parsed = urlsplit(value)
        database = parsed.path.removeprefix("/")
        if not isinstance(value, str) or role not in ROLES or parsed.scheme != "postgresql+psycopg" or parsed.hostname != "127.0.0.1" or parsed.port != 5440 or parsed.username != role or parsed.password is not None or parsed.query or parsed.fragment or parsed.netloc != f"{role}@127.0.0.1:5440" or database not in ({"fyp_replay_test"} if test_only else {"fyp_replay_dev", "fyp_replay_test"}) or parsed.path != "/" + database:
            raise ValueError
    except (TypeError, ValueError, AttributeError):
        raise ValueError("DEDICATED_DATABASE_REQUIRED") from None
    return value


def _credential_path(passfile, role, database):
    candidate = Path(passfile if passfile is not None else os.environ.get("PGPASSFILE", ""))
    expected_name = {"fyp_api_reader": "reader", "fyp_migrator": "migrator", "fyp_catalog_importer": "importer", "fyp_catalog_activator": "activator"}[role] + ("-test.pgpass" if database == "fyp_replay_test" else "-dev.pgpass")
    expected = OPERATION_ROOT / "secrets" / expected_name
    if candidate != expected and candidate.resolve() != expected.resolve():
        raise ValueError("DEDICATED_CREDENTIAL_FILE_REQUIRED")
    if any(part.is_symlink() or (hasattr(part, "is_junction") and part.is_junction()) for part in (candidate, *candidate.parents)) or not candidate.is_file():
        raise ValueError("DEDICATED_CREDENTIAL_FILE_REQUIRED")
    return str(candidate)


def _engine(url, role, *, passfile=None, test_only=False, runtime=False):
    url = guard_operator_url(url, role, test_only=test_only)
    database = urlsplit(url).path[1:]
    if any(os.environ.get(name) for name in ("PGPASSWORD", "PGSERVICE", "PGSERVICEFILE", "PGOPTIONS", "PGHOSTADDR")):
        raise ValueError("UNSUPPORTED_DATABASE_ENVIRONMENT")
    credentials = _credential_path(passfile, role, database)
    options = {"echo": False, "hide_parameters": True, "connect_args": {"passfile": credentials,
        "hostaddr": "127.0.0.1", "connect_timeout": 3, "application_name": "fyp_replay_p2_api" if runtime else "fyp_replay_p2_operator",
        "options": "-c statement_timeout=5000 -c search_path=pg_catalog,replay"}}
    if runtime:
        options.update(pool_size=4, max_overflow=0, pool_timeout=5, pool_pre_ping=True)
    else:
        options["poolclass"] = NullPool
    engine = create_engine(url, **options)

    @event.listens_for(engine, "connect")
    def dedicated_identity(connection, record):
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT current_database(), session_user, host(inet_server_addr()), inet_server_port(), current_setting('fyp_replay.cluster_id',true)")
                identity = cursor.fetchone()
            connection.rollback()
            if identity != (database, role, "127.0.0.1", 5440, CLUSTER_ID):
                raise ValueError("DEDICATED_CLUSTER_REQUIRED")
        except BaseException:
            connection.close()
            raise
    return engine


def operator_engine(url, role, *, passfile=None, test_only=False):
    return _engine(url, role, passfile=passfile, test_only=test_only)


class RuntimeDatabase:
    def __init__(self, settings, *, passfile=None):
        if settings.backend != "postgresql" or settings.profile != "synthetic" or settings.final_test_authorized is not False:
            raise ValueError("POSTGRES_SYNTHETIC_SETTINGS_REQUIRED")
        self._url = guard_operator_url(settings.database_url, "fyp_api_reader")
        self.engine = _engine(self._url, "fyp_api_reader", passfile=passfile, runtime=True)

    @contextmanager
    def request_repositories(self):
        from .postgres_repository import repositories_for_session
        try:
            with self.engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
                with connection.begin():
                    connection.execute(text("SET TRANSACTION READ ONLY"))
                    with Session(bind=connection, autoflush=False, expire_on_commit=False) as session:
                        yield repositories_for_session(session)
        except ApiError:
            raise
        except (DBAPIError, TimeoutError, OSError):
            raise ApiError("DATABASE_UNAVAILABLE", 503, retryable=True) from None

    def dispose(self):
        self.engine.dispose()
