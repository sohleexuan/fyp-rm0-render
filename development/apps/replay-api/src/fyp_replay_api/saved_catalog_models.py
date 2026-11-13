"""Data-only saved archive metadata, independent of the legacy synthetic schema."""
from sqlalchemy import (Boolean, CheckConstraint, Column, Date, DateTime, ForeignKeyConstraint,
    Integer, LargeBinary, MetaData, Table, Text, UniqueConstraint, text)
from sqlalchemy.dialects.postgresql import JSONB, UUID

metadata = MetaData(schema="replay")
HEAD = "0005_saved_synthetic_approval_contract"
REAL_CATALOG = "cca1f8a9-9e27-4c7d-8d68-a312a79662c7"
REAL_MANIFEST = "64b309f1bff95257f0781395afe9f663fcdfa35a96c0e46c8fe4c786857da537"
MEMBERS = ("fixtures.jsonl", "input-snapshots.jsonl", "predictions.jsonl", "actual-results.jsonl",
    "model-versions.json", "feature-definitions.json", "source-records.jsonl")


def check(predicate, name):
    return CheckConstraint(f"({predicate}) IS TRUE", name=name)


def catalog_column(primary=False):
    return Column("catalog_id", UUID(as_uuid=True), primary_key=primary, nullable=False)


def catalog_fk(name):
    return ForeignKeyConstraint(["catalog_id"], ["replay.saved_catalog.catalog_id"], name=name)


def payload_columns():
    return [Column("record", JSONB, nullable=False), Column("record_bytes", LargeBinary, nullable=False),
        Column("record_sha256", Text, nullable=False), Column("projection", JSONB, nullable=False),
        Column("projection_bytes", LargeBinary, nullable=False), Column("projection_sha256", Text, nullable=False)]


def payload_checks(name):
    return [check("record_sha256=encode(sha256(record_bytes),'hex') AND record=convert_from(record_bytes,'UTF8')::jsonb", name+"_record_bytes"),
        check("projection_sha256=encode(sha256(projection_bytes),'hex') AND projection=convert_from(projection_bytes,'UTF8')::jsonb", name+"_projection_bytes"),
        check("jsonb_typeof(record)='object' AND record->'projection'=projection AND jsonb_typeof(projection)='object'", name+"_record_projection"),
        check("jsonb_typeof(projection->'catalog_id')='string' AND projection->>'catalog_id'=catalog_id::text AND projection->>'catalog_revision'=catalog_id::text AND projection->'final_test_authorized'='false'::jsonb AND projection->>'evidence_mode' IN ('development_validation','synthetic_validation')", name+"_envelope")]


saved_catalog = Table("saved_catalog", metadata,
    catalog_column(True), Column("catalog_revision", UUID(as_uuid=True), nullable=False),
    Column("manifest", JSONB, nullable=False), Column("manifest_bytes", LargeBinary, nullable=False),
    Column("manifest_sha256", Text, nullable=False, unique=True), Column("evidence_mode", Text, nullable=False),
    Column("comparison", Text, nullable=False), Column("final_test_authorized", Boolean, nullable=False),
    Column("fixture_count", Integer, nullable=False), Column("operation_id", UUID(as_uuid=True), nullable=False, unique=True),
    Column("invocation", JSONB, nullable=False), Column("imported_by", Text, nullable=False, server_default=text("session_user")),
    Column("imported_at", DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")),
    check("catalog_revision=catalog_id AND final_test_authorized IS FALSE AND comparison='combined'", "saved_catalog_authority"),
    check("manifest_sha256=encode(sha256(manifest_bytes),'hex') AND manifest=convert_from(manifest_bytes,'UTF8')::jsonb AND octet_length(manifest_bytes) BETWEEN 1 AND 2097152", "saved_catalog_manifest_bytes"),
    check("manifest->>'catalog_id'=catalog_id::text AND manifest->>'catalog_revision'=catalog_revision::text AND manifest->>'evidence_mode'=evidence_mode AND manifest->'final_test_authorized'='false'::jsonb AND jsonb_typeof(manifest->'counts'->'fixtures')='number' AND (manifest->'counts'->>'fixtures') ~ '^[0-9]+$' AND (manifest->'counts'->>'fixtures')::integer=fixture_count AND fixture_count=184", "saved_catalog_manifest_identity"),
    check(f"(evidence_mode='development_validation' AND catalog_id='{REAL_CATALOG}' AND manifest_sha256='{REAL_MANIFEST}' AND comparison='combined') OR (evidence_mode='synthetic_validation' AND (current_database()='fyp_replay_test' OR (current_database()='fyp_replay_p4_restore_test' AND session_user='fyp_migrator')) AND comparison='combined' AND manifest->'synthetic_authored'='true'::jsonb)", "saved_catalog_scope"),
    check("jsonb_typeof(invocation)='object' AND invocation->'final_test_authorized'='false'::jsonb AND imported_by='fyp_catalog_importer'", "saved_catalog_invocation"))

saved_member = Table("saved_member", metadata, catalog_column(True), Column("name", Text, primary_key=True),
    Column("content", LargeBinary, nullable=False), Column("content_length", Integer, nullable=False), Column("content_sha256", Text, nullable=False),
    catalog_fk("saved_member_catalog_fk"), check("name IN ("+",".join("'"+n+"'" for n in MEMBERS)+")", "saved_member_name"),
    check("content_length=octet_length(content) AND content_length BETWEEN 1 AND CASE WHEN name='source-records.jsonl' THEN 13079670 ELSE 4194304 END AND content_sha256=encode(sha256(content),'hex')", "saved_member_bytes"))

saved_fixture = Table("saved_fixture", metadata, catalog_column(True), Column("fixture_key", UUID(as_uuid=True), primary_key=True),
    Column("ordinal", Integer, nullable=False), Column("match_date", Date, nullable=False),
    Column("competition", Text, nullable=False), Column("season", Text, nullable=False),
    Column("home_team_id", Text, nullable=False), Column("away_team_id", Text, nullable=False), *payload_columns(),
    catalog_fk("saved_fixture_catalog_fk"), UniqueConstraint("catalog_id","ordinal",name="saved_fixture_ordinal"),
    UniqueConstraint("catalog_id","fixture_key","match_date",name="saved_fixture_date_identity"),
    UniqueConstraint("catalog_id","competition","season","home_team_id","away_team_id",name="saved_fixture_structured_identity"),
    check("ordinal BETWEEN 1 AND 184 AND home_team_id<>away_team_id", "saved_fixture_bounds"),
    check("projection->>'fixture_key'=fixture_key::text AND projection->>'match_date'=match_date::text AND record->>'source_date'=match_date::text AND record->'identity'=projection->'identity' AND projection->'identity'->>'competition'=competition AND projection->'identity'->>'season'=season AND projection->'identity'->>'home_team_id'=home_team_id AND projection->'identity'->>'away_team_id'=away_team_id AND projection->'kickoff_at_utc'='null'::jsonb", "saved_fixture_identity"), *payload_checks("saved_fixture"))

saved_model_version = Table("saved_model_version", metadata, catalog_column(True), Column("model_version_id", UUID(as_uuid=True), primary_key=True),
    Column("identity_bytes",LargeBinary,nullable=False), Column("identity_sha256",Text,nullable=False), *payload_columns(), catalog_fk("saved_model_catalog_fk"),
    check("record->>'model_version_id'=model_version_id::text AND projection->>'model_version_id'=model_version_id::text", "saved_model_identity"), *payload_checks("saved_model"))
saved_model_version.append_constraint(check("record->'identity'=convert_from(identity_bytes,'UTF8')::jsonb AND identity_sha256=encode(sha256(identity_bytes),'hex') AND record->>'content_identity_sha256'=identity_sha256", "saved_model_identity_digest"))

saved_input_snapshot = Table("saved_input_snapshot", metadata, catalog_column(True), Column("input_snapshot_id", UUID(as_uuid=True), primary_key=True),
    Column("fixture_key", UUID(as_uuid=True), nullable=False), Column("match_date", Date, nullable=False), *payload_columns(),
    ForeignKeyConstraint(["catalog_id","fixture_key","match_date"],["replay.saved_fixture.catalog_id","replay.saved_fixture.fixture_key","replay.saved_fixture.match_date"],name="saved_input_fixture_owner_fk"),
    UniqueConstraint("catalog_id","fixture_key","input_snapshot_id","match_date",name="saved_input_owner_identity"),
    check("projection->>'fixture_key'=fixture_key::text AND projection->>'input_snapshot_id'=input_snapshot_id::text AND record->>'input_snapshot_id'=input_snapshot_id::text AND record->'historical_case'->>'match_date'=match_date::text AND jsonb_typeof(projection->'features')='array' AND jsonb_array_length(projection->'features')=27 AND (projection->'quality'='null'::jsonb AND projection->'quality_origin'='null'::jsonb OR jsonb_typeof(projection->'quality')='object' AND projection->>'quality_origin'='reference_export')", "saved_input_identity"), *payload_checks("saved_input"))

saved_prediction_record = Table("saved_prediction_record", metadata, catalog_column(True), Column("replay_record_id", UUID(as_uuid=True), primary_key=True),
    Column("fixture_key", UUID(as_uuid=True), nullable=False), Column("match_date", Date, nullable=False),
    Column("input_snapshot_id", UUID(as_uuid=True), nullable=False), Column("model_version_id", UUID(as_uuid=True), nullable=False), *payload_columns(),
    ForeignKeyConstraint(["catalog_id","fixture_key","input_snapshot_id","match_date"],["replay.saved_input_snapshot.catalog_id","replay.saved_input_snapshot.fixture_key","replay.saved_input_snapshot.input_snapshot_id","replay.saved_input_snapshot.match_date"],name="saved_prediction_input_owner_fk"),
    ForeignKeyConstraint(["catalog_id","model_version_id"],["replay.saved_model_version.catalog_id","replay.saved_model_version.model_version_id"],name="saved_prediction_model_owner_fk"),
    UniqueConstraint("catalog_id","fixture_key","replay_record_id","input_snapshot_id","model_version_id","match_date",name="saved_prediction_complete_identity"),
    check("projection->>'fixture_key'=fixture_key::text AND projection->>'replay_record_id'=replay_record_id::text AND projection->>'input_snapshot_id'=input_snapshot_id::text AND projection->>'model_version_id'=model_version_id::text AND record->>'replay_record_id'=replay_record_id::text AND record->>'input_snapshot_id'=input_snapshot_id::text AND record->>'model_version_id'=model_version_id::text AND projection->>'mode'='historical_replay' AND projection->>'availability'='available' AND projection->'reason_code'='null'::jsonb AND projection->'time'->'imported_at_utc'='null'::jsonb AND projection->'time'->'generated_at_utc'='null'::jsonb AND projection->'time'->'original_stored_at_utc'='null'::jsonb AND jsonb_typeof(projection->'wdl')='object' AND jsonb_typeof(projection->'ou')='object' AND jsonb_typeof(projection->'poisson')='object'", "saved_prediction_identity"), *payload_checks("saved_prediction"))

saved_actual_result = Table("saved_actual_result", metadata, catalog_column(True), Column("result_revision_id", UUID(as_uuid=True), primary_key=True),
    Column("fixture_key", UUID(as_uuid=True), nullable=False), Column("match_date", Date, nullable=False),
    Column("home_goals", Integer, nullable=False), Column("away_goals", Integer, nullable=False), Column("result", Text, nullable=False), Column("over_2_5", Boolean, nullable=False), *payload_columns(),
    ForeignKeyConstraint(["catalog_id","fixture_key","match_date"],["replay.saved_fixture.catalog_id","replay.saved_fixture.fixture_key","replay.saved_fixture.match_date"],name="saved_actual_fixture_owner_fk"),
    UniqueConstraint("catalog_id","fixture_key","result_revision_id","match_date",name="saved_actual_owner_identity"),
    check("home_goals>=0 AND away_goals>=0 AND result=CASE WHEN home_goals>away_goals THEN 'H' WHEN home_goals<away_goals THEN 'A' ELSE 'D' END AND over_2_5=(home_goals+away_goals>=3)", "saved_actual_labels"),
    check("projection->>'fixture_key'=fixture_key::text AND record->>'result_revision_id'=result_revision_id::text AND projection->'result'->>'revision_id'=result_revision_id::text AND jsonb_typeof(projection->'result'->'home_goals')='number' AND (projection->'result'->>'home_goals') ~ '^[0-9]+$' AND (projection->'result'->>'home_goals')::integer=home_goals AND jsonb_typeof(projection->'result'->'away_goals')='number' AND (projection->'result'->>'away_goals') ~ '^[0-9]+$' AND (projection->'result'->>'away_goals')::integer=away_goals AND jsonb_typeof(projection->'result'->'over_2_5')='boolean' AND (projection->'result'->>'over_2_5')::boolean=over_2_5 AND projection->'result'->>'result'=result AND projection->'result'->>'match_date'=match_date::text AND projection->'result'->'completed_at_utc'='null'::jsonb AND projection->'result'->'first_observed_at_utc'='null'::jsonb", "saved_actual_projection"), *payload_checks("saved_actual"))

saved_feature_definitions = Table("saved_feature_definitions", metadata, catalog_column(True), Column("record", JSONB, nullable=False),
    Column("record_bytes", LargeBinary, nullable=False), Column("record_sha256", Text, nullable=False), catalog_fk("saved_definitions_catalog_fk"),
    check("record=convert_from(record_bytes,'UTF8')::jsonb AND record_sha256=encode(sha256(record_bytes),'hex') AND jsonb_typeof(record)='object'", "saved_definitions_bytes"))

saved_source_record = Table("saved_source_record", metadata, catalog_column(True), Column("ordinal", Integer, primary_key=True),
    Column("fixture_key", UUID(as_uuid=True), nullable=False), Column("source", JSONB, nullable=False), Column("source_bytes", LargeBinary, nullable=False), Column("source_sha256", Text, nullable=False),
    Column("member_byte_offset", Integer, nullable=False), Column("member_byte_length", Integer, nullable=False),
    Column("original_source_byte_offset", Integer, nullable=False), Column("original_source_row", Integer, nullable=False),
    Column("content_bytes",LargeBinary,nullable=False), Column("content_sha256",Text,nullable=False),
    Column("case_bytes",LargeBinary,nullable=False), Column("case_sha256",Text,nullable=False),
    ForeignKeyConstraint(["catalog_id","fixture_key"],["replay.saved_fixture.catalog_id","replay.saved_fixture.fixture_key"],name="saved_source_fixture_owner_fk"),
    check("ordinal BETWEEN 1 AND 184 AND octet_length(source_bytes) BETWEEN 1 AND 262144 AND member_byte_offset>=0 AND member_byte_length=octet_length(source_bytes) AND original_source_byte_offset>=0 AND original_source_row>=1 AND source=convert_from(source_bytes,'UTF8')::jsonb AND source_sha256=encode(sha256(source_bytes),'hex')", "saved_source_bytes"))
saved_source_record.append_constraint(check("source=convert_from(content_bytes,'UTF8')::jsonb AND content_sha256=encode(sha256(content_bytes),'hex') AND source->'historical_case'=convert_from(case_bytes,'UTF8')::jsonb AND case_sha256=encode(sha256(case_bytes),'hex') AND source->>'case_sha256'=case_sha256", "saved_source_content_case_digest"))

saved_catalog_entry = Table("saved_catalog_entry", metadata, catalog_column(True), Column("ordinal", Integer, primary_key=True),
    Column("fixture_key", UUID(as_uuid=True), nullable=False), Column("match_date", Date, nullable=False),
    Column("input_snapshot_id", UUID(as_uuid=True), nullable=False), Column("replay_record_id", UUID(as_uuid=True), nullable=False),
    Column("model_version_id", UUID(as_uuid=True), nullable=False), Column("result_revision_id", UUID(as_uuid=True), nullable=False),
    ForeignKeyConstraint(["catalog_id","fixture_key","match_date"],["replay.saved_fixture.catalog_id","replay.saved_fixture.fixture_key","replay.saved_fixture.match_date"],name="saved_entry_fixture_owner_fk"),
    ForeignKeyConstraint(["catalog_id","fixture_key","replay_record_id","input_snapshot_id","model_version_id","match_date"],["replay.saved_prediction_record.catalog_id","replay.saved_prediction_record.fixture_key","replay.saved_prediction_record.replay_record_id","replay.saved_prediction_record.input_snapshot_id","replay.saved_prediction_record.model_version_id","replay.saved_prediction_record.match_date"],name="saved_entry_prediction_owner_fk"),
    ForeignKeyConstraint(["catalog_id","fixture_key","result_revision_id","match_date"],["replay.saved_actual_result.catalog_id","replay.saved_actual_result.fixture_key","replay.saved_actual_result.result_revision_id","replay.saved_actual_result.match_date"],name="saved_entry_actual_owner_fk"),
    UniqueConstraint("catalog_id","fixture_key",name="saved_entry_fixture_unique"), check("ordinal BETWEEN 1 AND 184", "saved_entry_bounds"))

saved_catalog_seal = Table("saved_catalog_seal", metadata, catalog_column(True), Column("manifest_sha256", Text, nullable=False),
    Column("projection_set_sha256", Text, nullable=False), Column("operation_id", UUID(as_uuid=True), nullable=False),
    Column("implementation_commit",Text,nullable=False),Column("source_bindings",JSONB,nullable=False),Column("migration_head",Text,nullable=False),
    Column("operator_role", Text, nullable=False), Column("sealed_at", DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")),
    catalog_fk("saved_seal_catalog_fk"), check("operator_role='fyp_catalog_importer' AND projection_set_sha256 ~ '^[0-9a-f]{64}$' AND implementation_commit ~ '^[0-9a-f]{40}$' AND jsonb_typeof(source_bindings)='object' AND migration_head IN ('0004_saved_read_views_and_activation','0005_saved_synthetic_approval_contract')", "saved_seal_identity"))

saved_catalog_activation = Table("saved_catalog_activation", metadata, Column("operation_id", UUID(as_uuid=True), primary_key=True),
    Column("previous_catalog_id", UUID(as_uuid=True)), Column("catalog_id", UUID(as_uuid=True)), Column("expected_previous", UUID(as_uuid=True)),
    Column("manifest_sha256", Text, nullable=False), Column("action", Text, nullable=False), Column("operator_role", Text, nullable=False),
    Column("activated_at", DateTime(timezone=True), nullable=False, server_default=text("clock_timestamp()")),
    ForeignKeyConstraint(["catalog_id"],["replay.saved_catalog_seal.catalog_id"],name="saved_activation_seal_fk"),
    ForeignKeyConstraint(["previous_catalog_id"],["replay.saved_catalog_seal.catalog_id"],name="saved_activation_previous_fk"),
    check("action IN ('activate','withdraw') AND operator_role='fyp_catalog_activator' AND manifest_sha256 ~ '^[0-9a-f]{64}$'", "saved_activation_identity"))

saved_active_catalog = Table("saved_active_catalog", metadata, Column("singleton", Boolean, primary_key=True),
    Column("catalog_id", UUID(as_uuid=True)), Column("event_id", UUID(as_uuid=True)), Column("status", Text, nullable=False),
    ForeignKeyConstraint(["catalog_id"],["replay.saved_catalog_seal.catalog_id"],name="saved_active_seal_fk"),
    ForeignKeyConstraint(["event_id"],["replay.saved_catalog_activation.operation_id"],name="saved_active_event_fk"),
    check("singleton IS TRUE AND ((status='unconfigured' AND catalog_id IS NULL AND event_id IS NULL) OR (status='active' AND catalog_id IS NOT NULL AND event_id IS NOT NULL) OR (status='withdrawn' AND catalog_id IS NULL AND event_id IS NOT NULL))", "saved_active_state"))

IMMUTABLE_TABLES = tuple(t.name for t in metadata.tables.values() if t is not saved_active_catalog)
CONTENT_TABLES = tuple(t.name for t in metadata.tables.values() if t.name not in {"saved_catalog_seal","saved_catalog_activation","saved_active_catalog"})
CATALOG_CHILDREN = tuple(n for n in CONTENT_TABLES if n != "saved_catalog")

# Full original projections are positive contracts. Unknown private keys must
# never become readable simply by supplying matching forged hashes.
ENVELOPE = ("catalog_id","catalog_revision","evidence_mode","final_test_authorized")
SHAPES = {
    "saved_fixture": (("fixture_key","identity","source_date","source_binding","retained_time_source","source_file","source_row","projection"),
        ENVELOPE+("fixture_key","identity","legacy_fixture_id","home_team_name","away_team_name","match_date","kickoff_at_utc","time_precision","saved_prediction_available","retained_inputs_available","actual_result_available")),
    "saved_input_snapshot": (("input_snapshot_id","fixture_key","case_sha256","historical_case","source_binding","reference_source_binding","reference_feature_as_of","projection"),
        ENVELOPE+("schema_version","fixture_key","replay_record_id","input_snapshot_id","availability","reason_code","features","quality","quality_origin","warnings")),
    "saved_prediction_record": (("replay_record_id","fixture_key","input_snapshot_id","model_version_id","content_sha256","source_binding","projection"),
        ENVELOPE+("schema_version","fixture_key","replay_record_id","model_version_id","input_snapshot_id","mode","comparison","availability","reason_code","content_sha256","time","warnings","wdl","ou","poisson")),
    "saved_actual_result": (("result_revision_id","fixture_key","source_binding","projection"),
        ENVELOPE+("schema_version","fixture_key","availability","reason_code","result")),
    "saved_model_version": (("model_version_id","content_identity_sha256","identity","projection"),
        ENVELOPE+("schema_version","model_version_id","bundle_id","artifact_verification","artifact_hashes","selection_manifest_sha256","components","limitations")),
}
for table_name, shapes in SHAPES.items():
    table=metadata.tables["replay."+table_name]
    for column_name, keys in zip(("record","projection"),shapes,strict=True):
        literals="ARRAY["+",".join("'"+key+"'" for key in keys)+"]::text[]"
        table.append_constraint(check(f"{column_name} ?& {literals} AND {column_name}-{literals}='{{}}'::jsonb",table_name+"_"+column_name+"_shape"))
    if "fixture_key" in table.c:
        table.append_constraint(check("record->>'fixture_key'=fixture_key::text",table_name+"_record_fixture"))
saved_prediction_record.append_constraint(check("projection->'time' ?& ARRAY['match_date','history_date_exclusive','availability_basis','information_cutoff_utc','generated_at_utc','original_stored_at_utc','fixture_revision_id','kickoff_at_utc','imported_at_utc'] AND (projection->'time')-ARRAY['match_date','history_date_exclusive','availability_basis','information_cutoff_utc','generated_at_utc','original_stored_at_utc','fixture_revision_id','kickoff_at_utc','imported_at_utc']='{}'::jsonb AND projection->'time'->>'match_date'=match_date::text AND projection->'time'->>'history_date_exclusive'=match_date::text AND projection->'time'->'information_cutoff_utc'='null'::jsonb AND projection->'time'->'fixture_revision_id'='null'::jsonb AND projection->'time'->'kickoff_at_utc'='null'::jsonb", "saved_prediction_retained_time"))
for expression, keys, suffix in (
    ("projection->'wdl'",("labels","probabilities","source"),"wdl"),
    ("projection->'ou'",("labels","probabilities","source","line","classification_threshold"),"ou"),
    ("projection->'poisson'",("source","expected_home_goals","expected_away_goals","K","tail_mass","top_scorelines","wdl","ou"),"poisson"),
    ("projection->'poisson'->'wdl'",("labels","probabilities","source"),"poisson_wdl"),
    ("projection->'poisson'->'ou'",("labels","probabilities","source"),"poisson_ou"),
    ("projection->'wdl'->'source'",("bundle_id","component_ids","kind","calibration"),"wdl_source"),
    ("projection->'ou'->'source'",("bundle_id","component_ids","kind","calibration"),"ou_source"),
    ("projection->'poisson'->'source'",("bundle_id","component_ids","kind","calibration"),"poisson_source")):
    literals="ARRAY["+",".join("'"+key+"'" for key in keys)+"]::text[]"
    saved_prediction_record.append_constraint(check(f"jsonb_typeof({expression})='object' AND ({expression}) ?& {literals} AND ({expression})-{literals}='{{}}'::jsonb", "saved_prediction_"+suffix+"_shape"))
actual_keys="ARRAY['revision_id','home_goals','away_goals','result','over_2_5','match_date','completed_at_utc','first_observed_at_utc','source_reference']::text[]"
saved_actual_result.append_constraint(check(f"projection->'result' ?& {actual_keys} AND (projection->'result')-{actual_keys}='{{}}'::jsonb", "saved_actual_result_shape"))
