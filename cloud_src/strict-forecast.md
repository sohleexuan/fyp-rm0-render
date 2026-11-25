# Strict forecast release configuration

The Docker package starts `python /app/cloud_src/start.py`. Set
`FYP_STRICT_FORECAST_CONFIG` to a server-owned JSON manifest to enable the
archive-backed preparation and administrator generation flow. The configured
fixture IDs each use their own accepted history, cutoff and freshness rule.

```json
{
  "schema_version": "strict-forecast-release-v1",
  "capture_directory": "archive/authenticated",
  "transport": {
    "public_key": "trust/collector-public.pem",
    "ca_bundle": "trust/roots.pem"
  },
  "completion_archive": {
    "ledger": "archive/completion-ledger.sqlite3",
    "binding_directory": "archive/initial-bindings",
    "capture_directory": "archive/initial-completions"
  },
  "schedule_fixture_id": 560642,
  "fixtures": [
    {
      "provider_match_id": 560642,
      "information_cutoff_utc": "2026-11-19T08:25:40.585929Z",
      "history_directory": "fixtures/560642/history",
      "accepted_schedules": "fixtures/560642/accepted-schedules.json",
      "freshness_policy": "fixtures/560642/policy"
    }
  ]
}
```

Relative paths resolve from the manifest directory. Paths can also target
mounted evidence and independently provisioned trust files. The schedule
export needs its adjacent `export-receipt.json`. The worker uses the pinned
model files, qualification records, activation registry and SHAP backgrounds
from the deployment package. Use an absolute, writable `FYP_CLOUD_STATE_DIR`
for worker scratch and caches, and `FYP_CLOUD_WEB_DIST` if the frontend build
is outside its packaged location. The Docker runtime includes the numerical
dependencies. For native local acceptance, `FYP_CLOUD_WORKER_PYTHON` can point
to the equivalent interpreter.

The hosted entry uses `FYP_ADMIN_USERNAME`, `FYP_ADMIN_PASSWORD_HASH` and
`FYP_ADMIN_ORIGIN` (or `RENDER_EXTERNAL_URL`). Use `FYP_ADMIN_LOOPBACK_HTTP=0`
and a direct TLS `FYP_CLOUD_DATABASE_URL`. `FYP_CLOUD_SSLROOTCERT` overrides
the bundled database CA. Source authentication uses the separate trust
configuration in the manifest. Archived strict preparation and generation do
not require provider credentials. In the default schedule mode, the homepage
reads the last accepted schedule from PostgreSQL or the packaged fallback.
Administrator Refresh data uses `FOOTBALL_DATA_API_KEY`, the existing collection
and persistence path. A refresh can change the current fixture without
replacing the evidence or cutoff bound to a strict forecast. The public
`POST /inference` stays disabled.

For local release acceptance, set `FYP_ADMIN_LOOPBACK_HTTP=1` and
`FYP_CLOUD_LOCAL_HISTORY_CONFIG` to the isolated Windows loopback database
configuration. The entry binds to `127.0.0.1` in this mode. The configuration
uses the existing DPAPI-protected application credentials and verifies the
database, role, port and cluster identity on connection.
Set `FYP_STRICT_FORECAST_OFFLINE_SCHEDULE=1` for local replay of the
authenticated schedule without provider refresh. The original response
receipt supplies the retrieval time. Each view reports its own time.

There is no new migration for strict forecast storage or SHAP retention.
The existing `cloud_src/init.sql` provisions `fr3_preview.records` and
`fr3_preview.saved_shap_results`. A fresh database in the default schedule
mode also uses `source_archive.sql` and `accepted_schedule.sql`.
Keep all evidence, private keys, database files and local credentials outside
the deployment source tree.

## Render Free archive restore

Each fixture may specify its own `capture_directory` when its accepted inputs
come from a later collection. Omitting it keeps the manifest's shared capture
directory. The packer copies each distinct collection once and preserves each
fixture's original history, cutoff, schedule export and freshness policy.

Run `python cloud_src/pack_strict_forecast.py <accepted-manifest> <output-directory>`
to create an XZ archive, its Base64 text, a file inventory and a release report.
The packer keeps the accepted cutoffs and original bytes of the evidence,
verifies the source and export digests, and checks SQLite before copying it.
Supply only already committed SQLite files. Keep generated files outside Git
and the Docker build context.

Upload the exact contents of `strict-forecast.tar.xz.b64` as a Render Secret
File with that name. Add `strict-source-collector-public.pem` as a separate
Secret File, using the trusted collector public key from the accepted
configuration. The default CA file already in the image is byte-identical
to the CA used for this collection. If the CA changes, provision it
independently of the archive and set its file path below. Check the combined
size of all Secret Files against the service's available quota before upload.

Set these values together, using the decoded archive's SHA-256 from
`bundle-report.json` in both places that require it.

```text
FYP_CLOUD_STATE_DIR=/tmp/fyp-cloud
FYP_STRICT_FORECAST_BUNDLE_FILE=/etc/secrets/strict-forecast.tar.xz.b64
FYP_STRICT_FORECAST_BUNDLE_SHA256=<archive-sha256>
FYP_STRICT_FORECAST_CONFIG=/tmp/fyp-cloud/strict-forecast/<archive-sha256>/strict-forecast.json
FYP_STRICT_FORECAST_COLLECTOR_PUBLIC_KEY_FILE=/etc/secrets/strict-source-collector-public.pem
FYP_STRICT_FORECAST_CA_BUNDLE_FILE=/app/cloud_src/ca-bundle.pem
```

The server validates the compressed SHA-256 and the inventory before
publishing the recovered files under the digest-named runtime directory.
Startup verifies an existing restore before reusing it. The manifest loads
after restoration and reads both trust files outside the recovered directory.
Changing the bundle selects a new runtime subdirectory. The service performs
the same restore when Render replaces an instance or clears its filesystem.
The existing direct-manifest path remains available when both bundle settings
are absent.

For native Windows acceptance, keep the writable state path short enough for
the archive's nested filenames and digest subdirectory.

This restore needs no new database migration. Keep the existing Render
database, administrator and provider settings. Leave
`FYP_STRICT_FORECAST_OFFLINE_SCHEDULE` unset on Render so the homepage
and administrator refresh keep using the accepted schedule store.

## FR31 final-result association

Strict and selected-model predictions for the same match share one retained
verified result and its conflict history. The saved prediction keeps its
original evidence kind and content digest. The application verifies the
strict snapshot and model bindings before accepting it for evaluation.

For an existing PostgreSQL database, rerun `cloud_src/init.sql` as its owner
before deploying this change. It updates the result-link identity trigger
in place. The current result tables and rows require no conversion.
