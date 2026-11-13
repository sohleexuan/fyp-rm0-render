"""Fail-closed synthetic settings for independent memory/PostgreSQL backends."""
import os
from pathlib import Path
from typing import Literal

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from .schemas import CatalogId


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FYP_REPLAY_", extra="forbid", frozen=True, hide_input_in_errors=True)
    profile: Literal["synthetic"] = "synthetic"
    backend: Literal["memory", "postgresql"] = "memory"
    catalog_id: CatalogId = "synthetic-p1-v1"
    database_url: SecretStr | None = None
    migration_database_url: SecretStr | None = None
    final_test_authorized: Literal[False] = False

    def __init__(self, **values):
        known = {"FYP_REPLAY_PROFILE", "FYP_REPLAY_BACKEND", "FYP_REPLAY_CATALOG_ID",
            "FYP_REPLAY_FINAL_TEST_AUTHORIZED", "FYP_REPLAY_DATABASE_URL", "FYP_REPLAY_MIGRATION_DATABASE_URL"}
        if any(key.startswith("FYP_REPLAY_") and key not in known for key in os.environ):
            raise ValueError("UNSUPPORTED_APPLICATION_SETTING")
        super().__init__(**values)

    @field_validator("database_url", "migration_database_url", mode="before")
    @classmethod
    def dedicated_url(cls, value, info):
        if value is None:
            return None
        raw = value.get_secret_value() if isinstance(value, SecretStr) else value
        role = "fyp_api_reader" if info.field_name == "database_url" else "fyp_migrator"
        allowed = {f"postgresql+psycopg://{role}@127.0.0.1:5440/{database}" for database in ("fyp_replay_dev", "fyp_replay_test")}
        if raw not in allowed:
            raise ValueError("DEDICATED_DATABASE_REQUIRED")
        return SecretStr(raw)

    @model_validator(mode="after")
    def backend_scope(self):
        if self.backend == "postgresql" and self.database_url is None:
            raise ValueError("DEDICATED_READER_DATABASE_REQUIRED")
        if self.backend == "memory" and (self.database_url is not None or self.catalog_id != "synthetic-p1-v1"):
            raise ValueError("MEMORY_SYNTHETIC_CATALOG_REQUIRED")
        return self

    @field_validator("final_test_authorized", mode="before")
    @classmethod
    def false_only(cls, value):
        if type(value) is str and value == "false":
            return False
        if value is not False:
            raise ValueError("FINAL_TEST_FORBIDDEN")
        return value

    @property
    def fixture_root(self) -> Path:
        return Path(__file__).resolve().parents[2] / "fixtures" / "synthetic"
