"""Guarded saved reader engines and fresh REPEATABLE READ, READ ONLY requests."""
from contextlib import contextmanager
import os

from sqlalchemy import create_engine,event
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError,TimeoutError
from sqlalchemy.orm import Session

from .db import CLUSTER_ID,_credential_path,guard_operator_url
from .errors import ApiError


def make_runtime_engine(settings,*,passfile=None):
    value=settings.database_url.get_secret_value()
    guard_operator_url(value,"fyp_api_reader",test_only=settings.allow_synthetic_test_catalog)
    if any(os.environ.get(name) for name in ("PGPASSWORD","PGSERVICE","PGSERVICEFILE","PGOPTIONS","PGHOSTADDR")):
        raise ValueError("UNSUPPORTED_DATABASE_ENVIRONMENT")
    database=value.rsplit("/",1)[1]
    credentials=_credential_path(passfile,"fyp_api_reader",database)
    engine=create_engine(value,echo=False,hide_parameters=True,pool_size=4,max_overflow=0,pool_timeout=5,pool_pre_ping=True,
                         connect_args={"passfile":credentials,"hostaddr":"127.0.0.1","connect_timeout":3,"application_name":"fyp_saved_replay_api",
                                       "options":"-c statement_timeout=5000 -c search_path=pg_catalog,replay -c timezone=UTC"})

    @event.listens_for(engine,"connect")
    def identity(connection,record):
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT current_database(),session_user,host(inet_server_addr()),inet_server_port(),current_setting('fyp_replay.cluster_id',true)")
                found=cursor.fetchone()
            connection.rollback()
            if found!=(database,"fyp_api_reader","127.0.0.1",5440,CLUSTER_ID): raise ValueError("DEDICATED_CLUSTER_REQUIRED")
        except BaseException:
            connection.close(); raise
    return engine


class SavedRuntimeDatabase:
    def __init__(self,settings,*,passfile=None):
        from .saved_settings import SavedSettings
        if type(settings) is not SavedSettings or settings.profile!="saved_evidence" or settings.backend!="postgresql" or settings.final_test_authorized is not False: raise ValueError("SAVED_SETTINGS_REQUIRED")
        self.settings=settings
        self.engine=make_runtime_engine(settings,passfile=passfile)

    @contextmanager
    def request_repositories(self):
        from .saved_postgres_repository import repositories_for_session
        try:
            with self.engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
                with connection.begin():
                    connection.execute(text("SET TRANSACTION READ ONLY"))
                    with Session(bind=connection,autoflush=False,expire_on_commit=False) as session:
                        yield repositories_for_session(session,allow_synthetic_test_catalog=self.settings.allow_synthetic_test_catalog)
        except ApiError: raise
        except (DBAPIError,TimeoutError,OSError): raise ApiError("DATABASE_UNAVAILABLE",503,retryable=True) from None

    def dispose(self): self.engine.dispose()
