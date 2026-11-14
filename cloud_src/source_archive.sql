-- Add immutable source response storage using the existing limited app role.
BEGIN;
SELECT pg_advisory_xact_lock(hashtext('fyp_cloud_source_archive_v1'));
CREATE TABLE IF NOT EXISTS fr3_preview.source_captures (
    capture_id uuid PRIMARY KEY,
    source text NOT NULL CHECK (source IN ('football-data.org','football-data.co.uk')),
    endpoint text NOT NULL,
    requested_season_year integer NOT NULL CHECK (requested_season_year BETWEEN 1900 AND 9998),
    content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[a-f0-9]{64}$'),
    document jsonb NOT NULL,
    ingested_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

-- Apply the document checks to both new and existing archive tables.
ALTER TABLE fr3_preview.source_captures
    DROP CONSTRAINT IF EXISTS source_captures_required_fields_check,
    ADD CONSTRAINT source_captures_required_fields_check CHECK ((
        document->>'schema_version' = 'source-capture-v1'
        AND document->>'capture_id' = capture_id::text
        AND document->>'source' = source
        AND document->>'endpoint' = endpoint
        AND (document->>'requested_season_year')::integer = requested_season_year
        AND (document->>'http_status')::integer = 200
        AND document->>'raw_sha256' ~ '^[a-f0-9]{64}$'
        AND jsonb_typeof(document->'raw_base64') = 'string'
        AND NOT (document ? 'database_ingested_at_utc')
        AND NOT (document ? 'commit_confirmed_at_utc')
        AND (document->>'response_received_at_utc')::timestamptz <= ingested_at
    ) IS TRUE);

CREATE OR REPLACE FUNCTION fr3_preview.immutable_source_capture()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'SOURCE_CAPTURE_IMMUTABLE';
END $$;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_trigger
                   WHERE tgrelid='fr3_preview.source_captures'::regclass
                   AND tgname='source_capture_immutable') THEN
        CREATE TRIGGER source_capture_immutable BEFORE UPDATE OR DELETE
        ON fr3_preview.source_captures FOR EACH ROW
        EXECUTE FUNCTION fr3_preview.immutable_source_capture();
    END IF;
END $$;
REVOKE ALL ON fr3_preview.source_captures FROM PUBLIC,fyp_fr3_preview_app;
GRANT SELECT ON fr3_preview.source_captures TO fyp_fr3_preview_app;
-- The app cannot supply or backdate the database ingestion timestamp.
GRANT INSERT (capture_id,source,endpoint,requested_season_year,content_sha256,document)
ON fr3_preview.source_captures TO fyp_fr3_preview_app;
COMMIT;
