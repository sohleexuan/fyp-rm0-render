"""Data-only PostgreSQL metadata; constructing it does not connect or create tables."""
from sqlalchemy import (Boolean, CheckConstraint, Column, Date, DateTime, ForeignKeyConstraint,
    Index, Integer, LargeBinary, MetaData, PrimaryKeyConstraint, Table, Text, UniqueConstraint, text)
from sqlalchemy.dialects.postgresql import JSONB, UUID

metadata = MetaData(schema="replay")
A = "synthetic-p1-v1"
B = "synthetic-p2-rollback-v1"
HEAD = "0002_read_views_and_activation"


def authority():
    return Column("final_test_authorized", Boolean, nullable=False, server_default=text("false"))


def forbidden_final(name):
    return CheckConstraint("final_test_authorized IS FALSE", name=f"{name}_final_test_false")


def projection_columns():
    return [Column("projection", JSONB, nullable=False), Column("projection_bytes", LargeBinary, nullable=False),
        Column("projection_sha256", Text, nullable=False)]


def projection_checks(name, envelope=True):
    checks = [CheckConstraint("projection_sha256 = encode(sha256(projection_bytes),'hex')", name=f"{name}_projection_digest"),
        CheckConstraint("projection = convert_from(projection_bytes,'UTF8')::jsonb", name=f"{name}_projection_bytes")]
    if envelope:
        checks.append(CheckConstraint("(projection->>'catalog_id') IS NOT DISTINCT FROM publication_id AND "
            "(projection->>'catalog_revision') IS NOT DISTINCT FROM publication_id AND "
            "projection->'final_test_authorized' = 'false'::jsonb AND "
            "(projection->>'evidence_mode') IS NOT DISTINCT FROM 'synthetic_demo'", name=f"{name}_projection_authority"))
    return checks


def source_columns():
    return [Column("source_bytes", LargeBinary, nullable=False), Column("source_sha256", Text, nullable=False)]


def source_check(name):
    return CheckConstraint("source_sha256 = encode(sha256(source_bytes),'hex')", name=f"{name}_source_digest")


def catalog_fk(name):
    return ForeignKeyConstraint(["catalog_id", "publication_id"], ["replay.source_catalog.id", "replay.source_catalog.public_id"], name=f"{name}_catalog_fk")


source_catalog = Table("source_catalog", metadata,
    Column("id", UUID(as_uuid=True), primary_key=True), Column("public_id", Text, nullable=False, unique=True),
    Column("revision", Text, nullable=False), Column("manifest", JSONB, nullable=False),
    Column("manifest_bytes", LargeBinary, nullable=False), Column("manifest_sha256", Text, nullable=False, unique=True),
    Column("evidence_mode", Text, nullable=False, server_default="synthetic_demo"),
    Column("comparison", Text, nullable=False, server_default="synthetic_authored"), authority(),
    Column("imported_at", DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")),
    UniqueConstraint("id", "public_id", name="source_catalog_scoped_identity"),
    CheckConstraint(f"public_id IN ('{A}','{B}') AND revision=public_id", name="source_catalog_publication"),
    CheckConstraint("evidence_mode='synthetic_demo' AND comparison='synthetic_authored'", name="source_catalog_synthetic_only"),
    forbidden_final("source_catalog"),
    CheckConstraint("manifest_sha256=encode(sha256(manifest_bytes),'hex') AND manifest=convert_from(manifest_bytes,'UTF8')::jsonb", name="source_catalog_manifest_digest"),
    CheckConstraint("manifest->>'catalog_id'=public_id AND manifest->'final_test_authorized'='false'::jsonb", name="source_catalog_manifest_authority"))

catalog_source_member = Table("catalog_source_member", metadata,
    Column("catalog_id", UUID(as_uuid=True), primary_key=True), Column("name", Text, primary_key=True),
    Column("content", LargeBinary, nullable=False), Column("content_length", Integer, nullable=False),
    Column("content_sha256", Text, nullable=False), authority(),
    ForeignKeyConstraint(["catalog_id"], ["replay.source_catalog.id"], name="source_member_catalog_fk"),
    CheckConstraint("name IN ('manifest.json','fixtures.jsonl','predictions.jsonl','input-snapshots.jsonl','actual-results.jsonl','model-versions.json','feature-definitions.json')", name="source_member_name"),
    CheckConstraint("content_length=octet_length(content) AND content_length BETWEEN 1 AND 1048576 AND content_sha256=encode(sha256(content),'hex')", name="source_member_digest"), forbidden_final("source_member"))

fixture = Table("fixture", metadata,
    Column("id", UUID(as_uuid=True), primary_key=True), Column("catalog_id", UUID(as_uuid=True), nullable=False),
    Column("public_key", Text, nullable=False), Column("competition", Text, nullable=False), Column("season", Text, nullable=False),
    Column("home_team_id", Text, nullable=False), Column("away_team_id", Text, nullable=False),
    Column("match_date", Date, nullable=False), *projection_columns(), authority(),
    ForeignKeyConstraint(["catalog_id"], ["replay.source_catalog.id"], name="fixture_catalog_fk"),
    UniqueConstraint("catalog_id", "id", name="fixture_catalog_identity"),
    UniqueConstraint("catalog_id", "id", "match_date", name="fixture_date_identity"),
    UniqueConstraint("catalog_id", "public_key", name="fixture_public_identity"),
    UniqueConstraint("catalog_id", "competition", "season", "home_team_id", "away_team_id", name="fixture_structured_identity"),
    CheckConstraint("home_team_id<>away_team_id AND competition='EPL'", name="fixture_distinct_teams"),
    CheckConstraint("public_key IN ('syn-001','syn-002','syn-003','syn-004')", name="fixture_synthetic_roster"),
    CheckConstraint("season ~ '^[0-9]{4}/[0-9]{2}$' AND right(season,2)::integer=(left(season,4)::integer+1)%100", name="fixture_season"),
    CheckConstraint("projection->>'fixture_key'=public_key AND (projection->>'match_date')::date=match_date AND projection->>'evidence_mode'='synthetic_demo' AND projection->'identity'->>'competition'=competition AND projection->'identity'->>'season'=season AND projection->'identity'->>'home_team_id'=home_team_id AND projection->'identity'->>'away_team_id'=away_team_id", name="fixture_projection_identity"),
    *projection_checks("fixture", False), forbidden_final("fixture"))

fixture_revision = Table("fixture_revision", metadata,
    Column("id", UUID(as_uuid=True), primary_key=True), Column("catalog_id", UUID(as_uuid=True), nullable=False),
    Column("fixture_id", UUID(as_uuid=True), nullable=False), Column("source_revision", Text), authority(),
    ForeignKeyConstraint(["catalog_id", "fixture_id"], ["replay.fixture.catalog_id", "replay.fixture.id"], name="fixture_revision_owner_fk"),
    forbidden_final("fixture_revision"))

model_version = Table("model_version", metadata,
    Column("id", UUID(as_uuid=True), primary_key=True), Column("catalog_id", UUID(as_uuid=True), nullable=False),
    Column("publication_id", Text, nullable=False), Column("public_id", Text, nullable=False),
    *projection_columns(), authority(), catalog_fk("model"),
    UniqueConstraint("catalog_id", "id", name="model_catalog_identity"),
    UniqueConstraint("catalog_id", "public_id", name="model_public_identity"),
    CheckConstraint("public_id='synthetic-display-v1' AND projection->>'model_version_id'=public_id", name="model_synthetic_identity"),
    *projection_checks("model"), forbidden_final("model"))

input_snapshot = Table("input_snapshot", metadata,
    Column("id", UUID(as_uuid=True), primary_key=True), Column("catalog_id", UUID(as_uuid=True), nullable=False),
    Column("publication_id", Text, nullable=False), Column("fixture_id", UUID(as_uuid=True), nullable=False),
    Column("match_date", Date, nullable=False), Column("public_id", Text, nullable=False),
    *source_columns(), *projection_columns(), authority(), catalog_fk("input"),
    ForeignKeyConstraint(["catalog_id", "fixture_id", "match_date"], ["replay.fixture.catalog_id", "replay.fixture.id", "replay.fixture.match_date"], name="input_fixture_date_fk"),
    UniqueConstraint("catalog_id", "fixture_id", "id", "match_date", name="input_owner_date_identity"),
    UniqueConstraint("catalog_id", "public_id", name="input_public_identity"),
    CheckConstraint("projection->>'availability'='available' AND projection->>'input_snapshot_id'=public_id AND jsonb_array_length(projection->'features')=27", name="input_content_available"),
    CheckConstraint("(projection->'quality'='null'::jsonb)=(projection->'quality_origin'='null'::jsonb)", name="input_quality_origin"),
    source_check("input"), *projection_checks("input"), forbidden_final("input"))

prediction_record = Table("prediction_record", metadata,
    Column("id", UUID(as_uuid=True), primary_key=True), Column("catalog_id", UUID(as_uuid=True), nullable=False),
    Column("publication_id", Text, nullable=False), Column("fixture_id", UUID(as_uuid=True), nullable=False),
    Column("match_date", Date, nullable=False), Column("public_id", Text, nullable=False),
    Column("model_id", UUID(as_uuid=True), nullable=False), Column("input_id", UUID(as_uuid=True)),
    Column("availability", Text, nullable=False), Column("reason_code", Text), Column("content_sha256", Text, nullable=False),
    Column("mode", Text, nullable=False, server_default="synthetic_demo"),
    Column("comparison", Text, nullable=False, server_default="synthetic_authored"),
    *source_columns(), *projection_columns(), authority(), catalog_fk("prediction"),
    ForeignKeyConstraint(["catalog_id", "fixture_id", "match_date"], ["replay.fixture.catalog_id", "replay.fixture.id", "replay.fixture.match_date"], name="prediction_fixture_date_fk"),
    ForeignKeyConstraint(["catalog_id", "model_id"], ["replay.model_version.catalog_id", "replay.model_version.id"], name="prediction_model_owner_fk"),
    ForeignKeyConstraint(["catalog_id", "fixture_id", "input_id", "match_date"], ["replay.input_snapshot.catalog_id", "replay.input_snapshot.fixture_id", "replay.input_snapshot.id", "replay.input_snapshot.match_date"], name="prediction_input_owner_fk"),
    UniqueConstraint("catalog_id", "fixture_id", "id", "match_date", name="prediction_owner_date_identity"),
    UniqueConstraint("catalog_id", "public_id", name="prediction_public_identity"),
    CheckConstraint("mode='synthetic_demo' AND comparison='synthetic_authored'", name="prediction_synthetic_only"),
    CheckConstraint("(availability='available' AND reason_code IS NULL AND input_id IS NOT NULL AND jsonb_typeof(projection->'wdl')='object' AND jsonb_typeof(projection->'ou')='object' AND jsonb_typeof(projection->'poisson')='object') OR (availability='unavailable' AND reason_code='PREDICTION_NOT_RETAINED' AND input_id IS NULL AND projection->'wdl'='null'::jsonb AND projection->'ou'='null'::jsonb AND projection->'poisson'='null'::jsonb)", name="prediction_availability"),
    CheckConstraint("projection->>'replay_record_id'=public_id AND projection->>'availability'=availability AND (projection->>'reason_code') IS NOT DISTINCT FROM reason_code AND projection->>'content_sha256'=content_sha256", name="prediction_projection_identity"),
    source_check("prediction"), *projection_checks("prediction"), forbidden_final("prediction"))

actual_result_revision = Table("actual_result_revision", metadata,
    Column("id", UUID(as_uuid=True), primary_key=True), Column("catalog_id", UUID(as_uuid=True), nullable=False),
    Column("publication_id", Text, nullable=False), Column("fixture_id", UUID(as_uuid=True), nullable=False),
    Column("match_date", Date, nullable=False), Column("public_id", Text, nullable=False),
    Column("home_goals", Integer, nullable=False), Column("away_goals", Integer, nullable=False),
    Column("result", Text, nullable=False), Column("over_2_5", Boolean, nullable=False),
    *source_columns(), *projection_columns(), authority(), catalog_fk("actual"),
    ForeignKeyConstraint(["catalog_id", "fixture_id", "match_date"], ["replay.fixture.catalog_id", "replay.fixture.id", "replay.fixture.match_date"], name="actual_fixture_date_fk"),
    UniqueConstraint("catalog_id", "fixture_id", "id", "match_date", name="actual_owner_date_identity"),
    UniqueConstraint("catalog_id", "public_id", name="actual_public_identity"),
    CheckConstraint("home_goals>=0 AND away_goals>=0 AND result=CASE WHEN home_goals>away_goals THEN 'H' WHEN home_goals<away_goals THEN 'A' ELSE 'D' END AND over_2_5=(home_goals+away_goals>=3)", name="actual_retained_labels"),
    CheckConstraint("projection->>'availability'='available' AND projection->'result'->>'revision_id'=public_id AND (projection->'result'->>'home_goals')::integer=home_goals AND (projection->'result'->>'away_goals')::integer=away_goals AND projection->'result'->>'result'=result AND (projection->'result'->>'over_2_5')::boolean=over_2_5 AND (projection->'result'->>'match_date')::date=match_date", name="actual_projection_identity"),
    source_check("actual"), *projection_checks("actual"), forbidden_final("actual"))

catalog_entry = Table("catalog_entry", metadata,
    Column("catalog_id", UUID(as_uuid=True), primary_key=True), Column("fixture_id", UUID(as_uuid=True), primary_key=True),
    Column("match_date", Date, nullable=False), Column("prediction_id", UUID(as_uuid=True), nullable=False),
    Column("input_id", UUID(as_uuid=True)), Column("outcome_id", UUID(as_uuid=True)),
    Column("input_availability", Text, nullable=False), Column("input_reason", Text),
    Column("outcome_availability", Text, nullable=False), Column("outcome_reason", Text),
    Column("unavailable_input_projection", JSONB(none_as_null=True)), Column("unavailable_input_bytes", LargeBinary), Column("unavailable_input_sha256", Text),
    Column("unavailable_outcome_projection", JSONB(none_as_null=True)), Column("unavailable_outcome_bytes", LargeBinary), Column("unavailable_outcome_sha256", Text), authority(),
    ForeignKeyConstraint(["catalog_id", "fixture_id", "match_date"], ["replay.fixture.catalog_id", "replay.fixture.id", "replay.fixture.match_date"], name="entry_fixture_date_fk"),
    ForeignKeyConstraint(["catalog_id", "fixture_id", "prediction_id", "match_date"], ["replay.prediction_record.catalog_id", "replay.prediction_record.fixture_id", "replay.prediction_record.id", "replay.prediction_record.match_date"], name="entry_prediction_owner_fk"),
    ForeignKeyConstraint(["catalog_id", "fixture_id", "input_id", "match_date"], ["replay.input_snapshot.catalog_id", "replay.input_snapshot.fixture_id", "replay.input_snapshot.id", "replay.input_snapshot.match_date"], name="entry_input_owner_fk"),
    ForeignKeyConstraint(["catalog_id", "fixture_id", "outcome_id", "match_date"], ["replay.actual_result_revision.catalog_id", "replay.actual_result_revision.fixture_id", "replay.actual_result_revision.id", "replay.actual_result_revision.match_date"], name="entry_actual_owner_fk"),
    CheckConstraint("(input_availability='available' AND input_id IS NOT NULL AND input_reason IS NULL) OR (input_availability='unavailable' AND input_id IS NULL AND input_reason='INPUT_SNAPSHOT_NOT_RETAINED')", name="entry_input_availability"),
    CheckConstraint("(outcome_availability='available' AND outcome_id IS NOT NULL AND outcome_reason IS NULL) OR (outcome_availability='unavailable' AND outcome_id IS NULL AND outcome_reason='ACTUAL_RESULT_NOT_RETAINED')", name="entry_outcome_availability"), forbidden_final("entry"))

for kind in ("input", "outcome"):
    column = f"unavailable_{kind}"
    catalog_entry.append_constraint(CheckConstraint(
        f"({kind}_availability='available' AND {column}_projection IS NULL AND {column}_bytes IS NULL AND {column}_sha256 IS NULL) OR "
        f"({kind}_availability='unavailable' AND {column}_projection IS NOT NULL AND {column}_bytes IS NOT NULL AND {column}_sha256=encode(sha256({column}_bytes),'hex') AND {column}_projection=convert_from({column}_bytes,'UTF8')::jsonb AND {column}_projection->>'availability'='unavailable' AND {column}_projection->'final_test_authorized'='false'::jsonb)",
        name=f"entry_{kind}_unavailable_projection"))

catalog_seal = Table("catalog_seal", metadata,
    Column("catalog_id", UUID(as_uuid=True), primary_key=True), Column("manifest_sha256", Text, nullable=False),
    Column("projection_set_sha256", Text, nullable=False), authority(),
    Column("sealed_at", DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")),
    ForeignKeyConstraint(["catalog_id"], ["replay.source_catalog.id"], name="seal_catalog_fk"), forbidden_final("seal"))

catalog_activation = Table("catalog_activation", metadata,
    Column("id", UUID(as_uuid=True), primary_key=True), Column("previous_catalog_id", UUID(as_uuid=True)),
    Column("catalog_id", UUID(as_uuid=True)), Column("expected_previous", Text), Column("target_public_id", Text),
    Column("manifest_sha256", Text, nullable=False), Column("operator_role", Text, nullable=False),
    Column("activated_at", DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")), authority(),
    ForeignKeyConstraint(["previous_catalog_id"], ["replay.source_catalog.id"], name="activation_previous_fk"),
    ForeignKeyConstraint(["catalog_id"], ["replay.source_catalog.id"], name="activation_new_fk"), forbidden_final("activation"))

active_catalog = Table("active_catalog", metadata,
    Column("singleton", Boolean, primary_key=True), Column("catalog_id", UUID(as_uuid=True)), Column("event_id", UUID(as_uuid=True)),
    Column("status", Text, nullable=False),
    ForeignKeyConstraint(["catalog_id"], ["replay.source_catalog.id"], name="active_catalog_fk"),
    ForeignKeyConstraint(["event_id"], ["replay.catalog_activation.id"], name="active_event_fk"),
    CheckConstraint("singleton IS TRUE", name="active_singleton"),
    CheckConstraint("(status='unconfigured' AND catalog_id IS NULL AND event_id IS NULL) OR (status='active' AND catalog_id IS NOT NULL AND event_id IS NOT NULL) OR (status='withdrawn' AND catalog_id IS NULL AND event_id IS NOT NULL)", name="active_state"))

Index("fixture_catalog_date", fixture.c.catalog_id, fixture.c.match_date, fixture.c.public_key)
Index("fixture_catalog_home", fixture.c.catalog_id, fixture.c.home_team_id)
Index("fixture_catalog_away", fixture.c.catalog_id, fixture.c.away_team_id)
# PostgreSQL CHECK otherwise accepts UNKNOWN; missing JSON keys and conditional
# nullable reason/hash fields must reject, just as an explicit false does.
for table in metadata.tables.values():
    for constraint in table.constraints:
        if isinstance(constraint, CheckConstraint):
            constraint.sqltext = text(f"({constraint.sqltext}) IS TRUE")
IMMUTABLE_TABLES = tuple(table.name for table in metadata.tables.values() if table.name != "active_catalog")
CATALOG_CHILDREN = ("catalog_source_member", "fixture", "fixture_revision", "model_version", "input_snapshot", "prediction_record", "actual_result_revision", "catalog_entry")
