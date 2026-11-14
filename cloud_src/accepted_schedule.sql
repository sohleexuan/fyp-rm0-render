-- Run locally/as owner after source_archive.sql. Raw captures are not accepted.
BEGIN;
SELECT pg_advisory_xact_lock(hashtext('fyp_cloud_accepted_schedule_v1'));
CREATE TABLE IF NOT EXISTS fr3_preview.accepted_schedule_snapshots (
    snapshot_id uuid PRIMARY KEY,
    acceptance_order bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
    season_id integer NOT NULL CHECK (season_id > 0),
    api_capture_id uuid NOT NULL REFERENCES fr3_preview.source_captures(capture_id),
    content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[a-f0-9]{64}$'),
    entry jsonb NOT NULL,
    accepted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (season_id,content_sha256),
    CHECK ((
        jsonb_typeof(entry) = 'object'
        AND jsonb_typeof(entry->'payload') = 'object'
        AND jsonb_typeof(entry->'record') = 'object'
        AND jsonb_typeof(entry->'first_finished') = 'object'
        AND jsonb_typeof(entry->'source_captures') = 'array'
        AND jsonb_array_length(entry->'source_captures') = 2
        AND (entry->'record'->>'season_id')::integer = season_id
        AND entry->'record'->>'state' = 'available'
        AND coalesce(entry->'record'->>'outcome', '') <> 'rejected'
        AND entry->'record'->>'response_sha256' ~ '^[a-f0-9]{64}$'
        AND (entry->'record'->>'fetched_started_at_utc')::timestamptz
            <= (entry->'record'->>'fetched_at_utc')::timestamptz
        AND (entry->'record'->>'fetched_at_utc')::timestamptz <= accepted_at
    ) IS TRUE)
);
CREATE INDEX IF NOT EXISTS accepted_schedule_latest
ON fr3_preview.accepted_schedule_snapshots(season_id,acceptance_order DESC);

CREATE OR REPLACE FUNCTION fr3_preview.check_schedule_capture_receipts()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE receipt jsonb; capture fr3_preview.source_captures%ROWTYPE;
        api_seen boolean := false; csv_seen boolean := false;
BEGIN
    FOR receipt IN SELECT value FROM jsonb_array_elements(NEW.entry->'source_captures') LOOP
        SELECT * INTO capture FROM fr3_preview.source_captures
        WHERE capture_id=(receipt->>'capture_id')::uuid;
        IF NOT FOUND OR
           (receipt - 'database_ingested_at_utc' - 'commit_confirmed_at_utc') IS DISTINCT FROM capture.document OR
           (receipt->>'database_ingested_at_utc')::timestamptz IS DISTINCT FROM capture.ingested_at OR
           NOT ((receipt->>'response_received_at_utc')::timestamptz <= capture.ingested_at
                AND capture.ingested_at <= (receipt->>'commit_confirmed_at_utc')::timestamptz
                AND (receipt->>'commit_confirmed_at_utc')::timestamptz <= NEW.accepted_at) IS TRUE THEN
            RAISE EXCEPTION 'SCHEDULE_CAPTURE_RECEIPT_INVALID';
        END IF;
        IF capture.source='football-data.org' THEN
            IF api_seen OR capture.capture_id <> NEW.api_capture_id OR
               capture.document->>'response_sha256' IS DISTINCT FROM NEW.entry->'record'->>'response_sha256' OR
               (capture.document->>'response_received_at_utc')::timestamptz IS DISTINCT FROM
                   (NEW.entry->'record'->>'fetched_at_utc')::timestamptz THEN
                RAISE EXCEPTION 'SCHEDULE_API_CAPTURE_MISMATCH';
            END IF;
            api_seen := true;
        ELSIF capture.source='football-data.co.uk' THEN
            IF csv_seen THEN RAISE EXCEPTION 'SCHEDULE_CSV_CAPTURE_DUPLICATE'; END IF;
            csv_seen := true;
        ELSE
            RAISE EXCEPTION 'SCHEDULE_CAPTURE_SOURCE_INVALID';
        END IF;
        IF capture.requested_season_year IS DISTINCT FROM
           extract(year FROM (NEW.entry->'record'->>'season_start_date')::date)::integer THEN
            RAISE EXCEPTION 'SCHEDULE_CAPTURE_SEASON_MISMATCH';
        END IF;
    END LOOP;
    IF NOT (api_seen AND csv_seen) THEN RAISE EXCEPTION 'SCHEDULE_CAPTURE_PAIR_REQUIRED'; END IF;
    RETURN NEW;
END $$;
CREATE OR REPLACE FUNCTION fr3_preview.immutable_schedule_snapshot()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'SCHEDULE_SNAPSHOT_IMMUTABLE';
END $$;
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_trigger
                   WHERE tgrelid='fr3_preview.accepted_schedule_snapshots'::regclass
                   AND tgname='schedule_snapshot_capture_receipts') THEN
        CREATE TRIGGER schedule_snapshot_capture_receipts BEFORE INSERT
        ON fr3_preview.accepted_schedule_snapshots FOR EACH ROW
        EXECUTE FUNCTION fr3_preview.check_schedule_capture_receipts();
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_trigger
                   WHERE tgrelid='fr3_preview.accepted_schedule_snapshots'::regclass
                   AND tgname='schedule_snapshot_immutable') THEN
        CREATE TRIGGER schedule_snapshot_immutable BEFORE UPDATE OR DELETE
        ON fr3_preview.accepted_schedule_snapshots FOR EACH ROW
        EXECUTE FUNCTION fr3_preview.immutable_schedule_snapshot();
    END IF;
END $$;
REVOKE ALL ON fr3_preview.accepted_schedule_snapshots FROM PUBLIC,fyp_fr3_preview_app;
GRANT SELECT ON fr3_preview.accepted_schedule_snapshots TO fyp_fr3_preview_app;
-- The limited app cannot set/backdate DB acceptance timestamps or order.
GRANT INSERT (snapshot_id,season_id,api_capture_id,content_sha256,entry)
ON fr3_preview.accepted_schedule_snapshots TO fyp_fr3_preview_app;
COMMIT;
