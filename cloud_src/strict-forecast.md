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
