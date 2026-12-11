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

The database owner runs `cloud_src/init.sql` to provision the saved predictions,
SHAP results, signed season archives, fixture preparation receipts and viewing
grants. A fresh database in the default schedule mode also uses
`source_archive.sql` and `accepted_schedule.sql`.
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

### Update results on Render Free with an existing Neon database

Run `cloud_src/init.sql` once as the owner of the existing Neon database
before deploying this revision. It adds `fr3_preview.strict_season_archives`,
`strict_prepared_fixtures`, `strict_preparation_files` and
`general_view_admissions` in place. Existing prediction IDs, documents,
SHAP results and history remain readable. The application continues to use
its existing restricted database role and direct TLS connection.

Deploy the application code to the existing Render service with the same
forecast bundle, digest and collector trust files. Leave
`FYP_STRICT_FORECAST_OFFLINE_SCHEDULE` unset. The runtime directory holds
disposable caches. PostgreSQL retains accepted ZIP bytes and the exact
inputs approved for each fixture. A fresh instance restores them on demand.

To import an existing authenticated collection, run:

```sh
python cloud_src/pack_strict_collection.py <collection-directory> <output.zip>
```

In the administrator dashboard, open **Signed season collection**, select
the ZIP, then choose **Import signed collection**. Check the returned
completed-match count, SHA-256 and **PostgreSQL** source. Repeating an
accepted import returns its existing receipt. Render trusts the release's mounted
Windows public key and the deployment-owned `cloud_src/muse-collector-public.pem`
for incoming season archives. The original release still uses its pinned Windows key.
By default the collector endpoint binds the upload signature and all four
observation and admission proofs to the same key. Cold restore verifies the
stored evidence again.
Muse's Ed25519 public key has SHA-256 fingerprint (DER SubjectPublicKeyInfo)
`c5e14c6676870b5b331d039e05a5e2a40d7ad110732e4c01034d8eee2e19f52c`.

#### Muse uploads with an independent collector

Run the collector in a private environment that can verify the providers' public
TLS certificates on the same connections used to obtain the responses. Use
Python 3.12 with the cloud requirements and keep both provider API keys and a
dedicated Ed25519 private PEM in the runner's secret storage.

```sh
python -B tools/refresh_model_archive.py --collect-only \
  --collector-key-file /path/to/collector-private.pem --output /path/to/private-output
```

Configure Render with the corresponding public PEM in the deployment-owned
`cloud_src/muse-capture-public.pem` or at the absolute path in
`FYP_STRICT_MUSE_CAPTURE_PUBLIC_KEY_FILE`. The capture key, Muse's upload key
and Windows's key must be distinct. Keep the configured public key available
for restoring collections that were already accepted under that key.

After the collector reports `collected`, transfer `signed.zip` to Muse via a
private channel. Muse computes the upload digest for that ZIP and signs the
existing collector request with its upload key. Render uses the independent
collector key to verify all four proofs and checks their public TLS chains.
Verify the returned `archive_sha256`, `already_accepted` and receipt before
switching the daily schedule.

### Prepare another scheduled fixture

In Upcoming matches, select the fixture and choose **Check prediction
preparation**. If the selected fixture lacks a binding, the signed-in
administrator can choose **Prepare strict forecast inputs**. The server
uses its schedule, archived receipts and local accepted-schedule ledger
to build that fixture's inputs. It publishes the receipt after the 13
checks pass. The preparation panel shows its cutoff and the number of
matches selected. An ordinary check or saved-record read performs no
preparation. Restarts reuse the receipt for the same bundle, accepted season
archive and fixture revision. A later season archive can support a new
preparation while each saved prediction retains its original cutoff and
snapshot. `FYP_STRICT_PREPARED_DIRECTORY` optionally sets a cache location.
The worker still executes one job at a time. With this flow
enabled, each match has its own two-attempt execution limit.

On local Windows, later matches in the same season can use signed collections
from `FYP_STRICT_COLLECTION_DIRECTORY`. The default location is
`strict-collections` beside the PostgreSQL data directory. If the available
receipts no longer cover the cutoff or fixture revision, the administrator's
Prepare action can use the locally enrolled collector and its provider
credentials to acquire the missing evidence. The saved preparation retains
the inputs used for this fixture and cutoff.

To make a saved strict prediction visible to ordinary visitors, open its
administrator history detail and choose **Allow general viewing**. On an
existing local database, run `cloud_src/init.sql` as the database owner to
create `fr3_preview.general_view_admissions`. The grant binds the record ID
to the saved document digest. Visitors then open **Saved predictions** to
read the stored outputs.

## FR31 final-result association

Strict and selected-model predictions for the same match share one retained
verified result and its conflict history. The saved prediction keeps its
original evidence kind and content digest. The application verifies the
strict snapshot and model bindings before accepting it for evaluation.

For an existing PostgreSQL database, rerun `cloud_src/init.sql` as its owner
before deploying this change. It updates the result-link identity trigger
in place. The current result tables and rows require no conversion.
