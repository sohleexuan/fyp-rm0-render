-- Run as the Neon database owner. Set the application role password separately.
-- The role receives the original append-only history and result privileges.
BEGIN;
SELECT pg_advisory_xact_lock(hashtext('fyp_cloud_fr3_preview_schema_v1'));
DO $$
DECLARE app_role oid;
BEGIN
    SELECT oid INTO app_role FROM pg_roles WHERE rolname='fyp_fr3_preview_app';
    IF app_role IS NULL THEN
        CREATE ROLE fyp_fr3_preview_app LOGIN NOINHERIT;
    ELSE
        IF EXISTS(SELECT 1 FROM pg_roles WHERE oid=app_role AND
                  (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls))
           OR EXISTS(SELECT 1 FROM pg_auth_members WHERE member=app_role) THEN
            RAISE EXCEPTION 'CLOUD_APPLICATION_ROLE_MUST_HAVE_LIMITED_PRIVILEGES';
        END IF;
    END IF;
END $$;
-- Only the separately initialized FR3 development instance uses this schema.
CREATE SCHEMA IF NOT EXISTS fr3_preview;
CREATE TABLE IF NOT EXISTS fr3_preview.records (
    record_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    execution_id uuid UNIQUE NOT NULL,
    provider_match_id bigint NOT NULL,
    kickoff_at timestamptz NOT NULL,
    saved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    content_sha256 text NOT NULL CHECK(content_sha256 ~ '^[0-9a-f]{64}$'),
    document jsonb NOT NULL,
    CHECK(document->>'schema_version'='development-preview-record-v1'),
    CHECK(document->>'mode'='development_preview'),
    CHECK(document->'publishable'='false'::jsonb AND document->'strict_snapshot_passed'='false'::jsonb),
    CHECK(document->>'execution_id'=execution_id::text),
    CHECK((document->'fixture'->>'provider_match_id')::bigint=provider_match_id),
    CHECK((document->'fixture'->>'kickoff_at_utc')::timestamptz=kickoff_at),
    CHECK(saved_at >= (document->'preview'->>'completed_at_utc')::timestamptz AND saved_at<kickoff_at)
);
CREATE INDEX IF NOT EXISTS records_saved_order ON fr3_preview.records(saved_at DESC,record_id DESC);
CREATE OR REPLACE FUNCTION fr3_preview.immutable_record() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'DEVELOPMENT_RECORD_IMMUTABLE'; END $$;
CREATE OR REPLACE FUNCTION fr3_preview.pre_kickoff_commit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN IF clock_timestamp()>=NEW.kickoff_at THEN RAISE EXCEPTION 'SAVE_NOT_BEFORE_KICKOFF'; END IF; RETURN NEW; END $$;
DO $$ BEGIN
  IF NOT EXISTS(SELECT 1 FROM pg_trigger WHERE tgrelid='fr3_preview.records'::regclass AND tgname='record_immutable') THEN
    CREATE TRIGGER record_immutable BEFORE UPDATE OR DELETE ON fr3_preview.records FOR EACH ROW EXECUTE FUNCTION fr3_preview.immutable_record();
  END IF;
  IF NOT EXISTS(SELECT 1 FROM pg_trigger WHERE tgrelid='fr3_preview.records'::regclass AND tgname='record_pre_kickoff') THEN
    CREATE CONSTRAINT TRIGGER record_pre_kickoff AFTER INSERT ON fr3_preview.records DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fr3_preview.pre_kickoff_commit();
  END IF;
END $$;
REVOKE ALL ON SCHEMA fr3_preview FROM PUBLIC;
GRANT USAGE ON SCHEMA fr3_preview TO fyp_fr3_preview_app;
REVOKE ALL ON fr3_preview.records FROM PUBLIC,fyp_fr3_preview_app;
GRANT SELECT,INSERT ON fr3_preview.records TO fyp_fr3_preview_app;

CREATE TABLE IF NOT EXISTS fr3_preview.general_view_admissions (
    record_id uuid PRIMARY KEY REFERENCES fr3_preview.records(record_id),
    content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    admitted_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
REVOKE ALL ON fr3_preview.general_view_admissions FROM PUBLIC,fyp_fr3_preview_app;
GRANT SELECT,INSERT ON fr3_preview.general_view_admissions TO fyp_fr3_preview_app;

CREATE TABLE IF NOT EXISTS fr3_preview.strict_preparation_files (
    sha256 text PRIMARY KEY,
    body bytea NOT NULL,
    CHECK (sha256 = encode(pg_catalog.sha256(body), 'hex'))
);
CREATE TABLE IF NOT EXISTS fr3_preview.strict_prepared_fixtures (
    bundle_sha256 text NOT NULL CHECK (bundle_sha256 ~ '^[a-f0-9]{64}$'),
    provider_match_id bigint NOT NULL CHECK (provider_match_id > 0),
    fixture_revision text NOT NULL CHECK (fixture_revision ~ '^[a-f0-9]{64}$'),
    archive_sha256 text NOT NULL CHECK (archive_sha256 ~ '^[a-f0-9]{64}$'),
    files jsonb NOT NULL CHECK (jsonb_typeof(files) = 'object' AND files ? 'approval.json'),
    retained_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (bundle_sha256, provider_match_id, fixture_revision, archive_sha256)
);
DO $$ DECLARE tab text; BEGIN
    FOREACH tab IN ARRAY ARRAY['strict_preparation_files','strict_prepared_fixtures'] LOOP
        IF NOT EXISTS(SELECT FROM pg_trigger WHERE tgrelid=to_regclass('fr3_preview.' || tab)
                      AND tgname='strict_preparation_immutable') THEN
            EXECUTE format('CREATE TRIGGER strict_preparation_immutable BEFORE UPDATE OR DELETE
                ON fr3_preview.%I FOR EACH ROW EXECUTE FUNCTION fr3_preview.immutable_record()', tab);
        END IF;
    END LOOP;
END $$;
REVOKE ALL ON fr3_preview.strict_preparation_files,fr3_preview.strict_prepared_fixtures FROM PUBLIC,fyp_fr3_preview_app;
GRANT SELECT,INSERT ON fr3_preview.strict_preparation_files,fr3_preview.strict_prepared_fixtures TO fyp_fr3_preview_app;

-- Additive FR31 migration: existing explicit independent 3003 database only.
CREATE TABLE IF NOT EXISTS fr3_preview.final_results (
    result_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    evidence_kind text NOT NULL CHECK(evidence_kind IN ('synthetic_test','selected_model_execution')),
    provider_match_id bigint NOT NULL,
    facts_sha256 text NOT NULL CHECK(facts_sha256 ~ '^[0-9a-f]{64}$'),
    document jsonb NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(evidence_kind,provider_match_id),
    CHECK(document->>'evidence_kind'=evidence_kind),
    CHECK((document->'identity'->>'provider_match_id')::bigint=provider_match_id),
    CHECK(document->>'verification_version'='retained-final-result-v1'),
    CHECK(jsonb_typeof(document->'home_goals')='number' AND (document->>'home_goals')::integer BETWEEN 0 AND 100),
    CHECK(jsonb_typeof(document->'away_goals')='number' AND (document->>'away_goals')::integer BETWEEN 0 AND 100)
);
CREATE TABLE IF NOT EXISTS fr3_preview.result_links (
    record_id uuid PRIMARY KEY REFERENCES fr3_preview.records(record_id),
    result_id uuid NOT NULL REFERENCES fr3_preview.final_results(result_id),
    linked_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE IF NOT EXISTS fr3_preview.result_conflicts (
    conflict_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    record_id uuid NOT NULL REFERENCES fr3_preview.records(record_id),
    evidence_kind text NOT NULL CHECK(evidence_kind IN ('synthetic_test','selected_model_execution')),
    provider_match_id bigint NOT NULL,
    existing_result_id uuid REFERENCES fr3_preview.final_results(result_id),
    reason_code text NOT NULL,
    candidate_sha256 text NOT NULL CHECK(candidate_sha256 ~ '^[0-9a-f]{64}$'),
    candidate jsonb NOT NULL,
    detected_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE(record_id,reason_code,candidate_sha256)
);
CREATE INDEX IF NOT EXISTS result_conflicts_match ON fr3_preview.result_conflicts(evidence_kind,provider_match_id,detected_at DESC);
CREATE OR REPLACE FUNCTION fr3_preview.check_result_link_identity() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE p jsonb; r jsonb;
BEGIN
    SELECT document INTO STRICT p FROM fr3_preview.records WHERE record_id=NEW.record_id;
    SELECT document INTO STRICT r FROM fr3_preview.final_results WHERE result_id=NEW.result_id;
    IF r->>'evidence_kind' IS DISTINCT FROM
       (CASE p->>'evidence_kind' WHEN 'local_strict_prediction' THEN 'selected_model_execution'
          ELSE p->>'evidence_kind' END) OR r->'identity' IS DISTINCT FROM
       jsonb_build_object('provider',p->'fixture'->'provider','competition_id',p->'fixture'->'competition_id',
          'competition_code',p->'fixture'->'competition_code','provider_match_id',p->'fixture'->'provider_match_id',
          'season_id',p->'fixture'->'season_id','season_start_date',p->'fixture'->'season_start_date',
          'season_end_date',p->'fixture'->'season_end_date','home_team_id',p->'fixture'->'home_team'->'provider_id',
          'away_team_id',p->'fixture'->'away_team'->'provider_id') THEN
       RAISE EXCEPTION 'RESULT_LINK_IDENTITY_MISMATCH';
    END IF;
    RETURN NEW;
END $$;
DO $$ DECLARE name text; BEGIN
    FOREACH name IN ARRAY ARRAY['final_results','result_links','result_conflicts'] LOOP
        IF NOT EXISTS(SELECT 1 FROM pg_trigger WHERE tgrelid=('fr3_preview.'||name)::regclass AND tgname='result_immutable') THEN
            EXECUTE format('CREATE TRIGGER result_immutable BEFORE UPDATE OR DELETE ON fr3_preview.%I FOR EACH ROW EXECUTE FUNCTION fr3_preview.immutable_record()',name);
        END IF;
    END LOOP;
    IF NOT EXISTS(SELECT 1 FROM pg_trigger WHERE tgrelid='fr3_preview.result_links'::regclass AND tgname='result_identity') THEN
        CREATE TRIGGER result_identity BEFORE INSERT ON fr3_preview.result_links FOR EACH ROW EXECUTE FUNCTION fr3_preview.check_result_link_identity();
    END IF;
END $$;
REVOKE ALL ON fr3_preview.final_results,fr3_preview.result_links,fr3_preview.result_conflicts FROM PUBLIC,fyp_fr3_preview_app;
GRANT SELECT,INSERT ON fr3_preview.final_results,fr3_preview.result_links,fr3_preview.result_conflicts TO fyp_fr3_preview_app;

CREATE TABLE IF NOT EXISTS fr3_preview.saved_shap_results (
    binding_sha256 text PRIMARY KEY CHECK(binding_sha256 ~ '^[0-9a-f]{64}$'),
    content_sha256 text NOT NULL CHECK(content_sha256 ~ '^[0-9a-f]{64}$'),
    document jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK(document->>'schema_version'='saved-shap-retention-v1'),
    CHECK(document->>'content_sha256'=content_sha256)
);
DO $$ BEGIN
    IF NOT EXISTS(SELECT 1 FROM pg_trigger
                  WHERE tgrelid='fr3_preview.saved_shap_results'::regclass
                    AND tgname='saved_shap_immutable') THEN
        CREATE TRIGGER saved_shap_immutable BEFORE UPDATE OR DELETE
            ON fr3_preview.saved_shap_results
            FOR EACH ROW EXECUTE FUNCTION fr3_preview.immutable_record();
    END IF;
END $$;
REVOKE ALL ON fr3_preview.saved_shap_results FROM PUBLIC,fyp_fr3_preview_app;
GRANT SELECT,INSERT ON fr3_preview.saved_shap_results TO fyp_fr3_preview_app;

-- Immutable authenticated season collections. Times, identities and source joins are
-- checked again by the application when a new service restores the archive.
CREATE TABLE IF NOT EXISTS fr3_preview.strict_season_archives (
    acceptance_order bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    season_id integer NOT NULL CHECK (season_id>0),
    archive_sha256 text NOT NULL CHECK (archive_sha256 ~ '^[a-f0-9]{64}$'),
    package_sha256 text NOT NULL CHECK (package_sha256 ~ '^[a-f0-9]{64}$'),
    package bytea NOT NULL CHECK (octet_length(package) BETWEEN 1 AND 8388608),
    observed_at timestamptz NOT NULL,
    completed_matches integer NOT NULL CHECK (completed_matches BETWEEN 1 AND 380),
    accepted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (season_id,archive_sha256),
    CHECK (observed_at <= accepted_at)
);
CREATE INDEX IF NOT EXISTS strict_season_archives_latest
    ON fr3_preview.strict_season_archives(season_id,acceptance_order DESC);
DO $$ BEGIN
    IF NOT EXISTS(SELECT 1 FROM pg_trigger WHERE tgrelid='fr3_preview.strict_season_archives'::regclass
                  AND tgname='strict_season_archives_immutable') THEN
        CREATE TRIGGER strict_season_archives_immutable BEFORE UPDATE OR DELETE ON fr3_preview.strict_season_archives
            FOR EACH ROW EXECUTE FUNCTION fr3_preview.immutable_record();
    END IF;
END $$;
REVOKE ALL ON fr3_preview.strict_season_archives FROM PUBLIC,fyp_fr3_preview_app;
GRANT SELECT ON fr3_preview.strict_season_archives TO fyp_fr3_preview_app;
GRANT INSERT(season_id,archive_sha256,package_sha256,package,observed_at,completed_matches)
    ON fr3_preview.strict_season_archives TO fyp_fr3_preview_app;
COMMIT;
