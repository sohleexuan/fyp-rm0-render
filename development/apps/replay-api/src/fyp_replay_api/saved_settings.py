"""Separate saved PostgreSQL runtime settings; fictional scope is explicit."""
import os
from typing import Literal

from pydantic import SecretStr,field_validator,model_validator
from pydantic_settings import BaseSettings,SettingsConfigDict

from .saved_display_contracts import UuidText


class SavedSettings(BaseSettings):
    model_config=SettingsConfigDict(env_prefix="FYP_SAVED_REPLAY_",extra="forbid",frozen=True,hide_input_in_errors=True)
    profile: Literal["saved_evidence"]="saved_evidence"
    backend: Literal["postgresql"]="postgresql"
    catalog_id: UuidText
    database_url: SecretStr
    allow_synthetic_test_catalog: bool=False
    final_test_authorized: Literal[False]=False

    def __init__(self,**values):
        known={"FYP_SAVED_REPLAY_PROFILE","FYP_SAVED_REPLAY_BACKEND","FYP_SAVED_REPLAY_CATALOG_ID","FYP_SAVED_REPLAY_DATABASE_URL","FYP_SAVED_REPLAY_ALLOW_SYNTHETIC_TEST_CATALOG","FYP_SAVED_REPLAY_FINAL_TEST_AUTHORIZED"}
        if any(key.startswith("FYP_SAVED_REPLAY_") and key not in known for key in os.environ):
            raise ValueError("UNSUPPORTED_SAVED_APPLICATION_SETTING")
        super().__init__(**values)

    @field_validator("database_url",mode="before")
    @classmethod
    def reader_url(cls,value):
        raw=value.get_secret_value() if isinstance(value,SecretStr) else value
        if raw not in {"postgresql+psycopg://fyp_api_reader@127.0.0.1:5440/"+database for database in ("fyp_replay_dev","fyp_replay_test")}:
            raise ValueError("DEDICATED_READER_DATABASE_REQUIRED")
        return SecretStr(raw)

    @field_validator("allow_synthetic_test_catalog",mode="before")
    @classmethod
    def explicit_test_flag(cls,value):
        if type(value) is str and value in ("true","false"):
            return value=="true"
        if type(value) is not bool:
            raise ValueError("EXPLICIT_SYNTHETIC_TEST_FLAG_REQUIRED")
        return value

    @field_validator("final_test_authorized",mode="before")
    @classmethod
    def false_only(cls,value):
        if type(value) is str and value=="false": return False
        if value is not False: raise ValueError("FINAL_TEST_FORBIDDEN")
        return value

    @model_validator(mode="after")
    def scope(self):
        if self.allow_synthetic_test_catalog and not self.database_url.get_secret_value().endswith("/fyp_replay_test"):
            raise ValueError("SYNTHETIC_TEST_DATABASE_REQUIRED")
        return self
