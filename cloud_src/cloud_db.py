"""Neon connections for the existing immutable prediction and result stores."""
from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import ssl

import psycopg
from psycopg.conninfo import conninfo_to_dict

from fyp_replay_api.development_history_db import APP_ROLE, HistoryDatabase, HistoryError, PreviewStore


LOCAL_HISTORY_CONFIG_ENV = 'FYP_CLOUD_LOCAL_HISTORY_CONFIG'


def local_history_config():
    path = os.environ.get(LOCAL_HISTORY_CONFIG_ENV)
    if path is None:
        return None
    path = Path(path)
    if (
        not path.is_absolute()
        or not os.environ.get('FYP_STRICT_FORECAST_CONFIG')
        or os.environ.get('FYP_ADMIN_LOOPBACK_HTTP') != '1'
        or os.environ.get('RENDER')
        or os.environ.get('RENDER_EXTERNAL_URL')
    ):
        raise ValueError('CLOUD_LOCAL_DATABASE_REQUIRES_STRICT_LOOPBACK')
    return path


_HOST = re.compile(r"ep-[a-z0-9-]+\.[a-z0-9.-]+\.neon\.tech")
_ALLOWED_PARAMETERS = {
    "host", "port", "dbname", "user", "password", "sslmode", "sslrootcert",
    "channel_binding",
}
_OPTIONS = (
    "-c search_path=fr3_preview,pg_catalog -c timezone=UTC "
    "-c statement_timeout=5000 -c lock_timeout=5000"
)


def trusted_ca_file(value=None):
    """Use a configured PEM bundle or the included public root certificates."""
    selected = value or os.environ.get("FYP_CLOUD_SSLROOTCERT")
    if selected is None:
        bundled = Path(__file__).with_name("ca-bundle.pem")
        selected = str(bundled) if bundled.is_file() else "system"
    if selected == "system":
        return selected
    try:
        path = Path(selected).resolve(strict=True)
        context = ssl.create_default_context(cafile=str(path))
        if not path.is_file() or context.cert_store_stats()["x509_ca"] == 0:
            raise ValueError
        return str(path)
    except (OSError, TypeError, ValueError, ssl.SSLError):
        raise ValueError("CLOUD_HISTORY_CA_BUNDLE_INVALID") from None


@dataclass(frozen=True)
class NeonHistoryDatabase:
    host: str
    database: str
    password: str = field(repr=False)
    user: str = APP_ROLE
    port: int = 5432
    sslrootcert: str | None = None

    def __post_init__(self):
        if (
            not isinstance(self.host, str)
            or _HOST.fullmatch(self.host) is None
            or "-pooler." in self.host
            or self.port != 5432
            or self.user != APP_ROLE
            or not isinstance(self.database, str)
            or not self.database
            or any(ord(char) < 32 for char in self.database)
            or not isinstance(self.password, str)
            or not self.password
            or "\x00" in self.password
        ):
            raise ValueError("CLOUD_HISTORY_CONFIGURATION_INVALID")
        object.__setattr__(self, "sslrootcert", trusted_ca_file(self.sslrootcert))

    @classmethod
    def from_url(cls, value):
        """Read a direct Neon URI and replace its TLS options with strict settings."""
        try:
            if not isinstance(value, str) or not value.startswith(("postgresql://", "postgres://")):
                raise ValueError
            parameters = conninfo_to_dict(value)
            if parameters.keys() - _ALLOWED_PARAMETERS:
                raise ValueError
            if parameters.get("sslmode", "require") not in {"require", "verify-ca", "verify-full"}:
                raise ValueError
            if parameters.get("channel_binding", "require") != "require":
                raise ValueError
            return cls(
                host=parameters["host"],
                database=parameters["dbname"],
                password=parameters["password"],
                user=parameters["user"],
                port=int(parameters.get("port", "5432")),
                sslrootcert=parameters.get("sslrootcert"),
            )
        except (KeyError, TypeError, ValueError, psycopg.Error):
            raise ValueError("CLOUD_HISTORY_CONFIGURATION_INVALID") from None

    @classmethod
    def from_environment(cls):
        return cls.from_url(os.environ.get("FYP_CLOUD_DATABASE_URL"))

    def connect(self):
        connection = None
        try:
            connection = psycopg.connect(
                host=self.host,
                port=self.port,
                dbname=self.database,
                user=self.user,
                password=self.password,
                sslmode="verify-full",
                sslrootcert=self.sslrootcert,
                channel_binding="require",
                gssencmode="disable",
                connect_timeout=10,
                application_name="fyp_cloud_preview_storage",
                options=_OPTIONS,
                autocommit=True,
            )
            if not connection.pgconn.ssl_in_use:
                raise HistoryError("HISTORY_DATABASE_TLS_REQUIRED")
            identity = connection.execute(
                "SELECT current_database(), current_user, session_user"
            ).fetchone()
            if identity != (self.database, self.user, self.user):
                raise HistoryError("HISTORY_DATABASE_IDENTITY_MISMATCH")
            # PreviewStore starts its own snapshot and commits saves on context exit.
            connection.autocommit = False
            return connection
        except HistoryError:
            if connection is not None:
                connection.close()
            raise
        except Exception:
            if connection is not None:
                connection.close()
            raise HistoryError("HISTORY_DATABASE_UNAVAILABLE") from None


def configured_store():
    local = local_history_config()
    if local is not None:
        return PreviewStore(HistoryDatabase.load(local, allow_external_runtime=True))
    return PreviewStore(NeonHistoryDatabase.from_environment())
