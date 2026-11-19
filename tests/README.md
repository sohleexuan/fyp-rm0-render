# Local regression tests

Run from the repository root with Python 3.12 and the application dependencies
from `requirements-cloud.txt`. The verification environment additionally used
pytest 9.1.1 and httpx 0.28.1. Test dependencies are separate from the deployed
container's dependencies.

The local prospective input test uses an explicitly synthetic schedule, scores,
shot statistics, completion times, capture observations and coverage inventory.
It exercises the preparation endpoint without network access or a database.

```powershell
python -B -m pytest -q tests/test_strict_forecast_input.py -p no:cacheprovider -o pythonpath=
```

The local `upcoming_main.create_app` and `development_main.create_app` factories
accept a server-side `strict_history_source` callable. It receives the selected
`UpcomingFixture` and returns a `StrictHistoryEvidence` or `None`. Supply the
fixture timeline, the history snapshot with completion and observation metadata,
the league coverage revision, and the configuration version. Use
`evidence_mode='synthetic_test'` and `synthetic-` source and history IDs for test
data. The preparation endpoint reports strict input checks. Inference stays disabled.

The archived-score source reopens the November 13 acceptance archive read-only.
Pass `ArchivedScoreSource(archive_directory)` as `strict_history_source` for that
fixture. It verifies the capture receipts, original bytes, and SQLite versions
before reconciling the match scores. The endpoint reports the read-back counts in
`score_archive`. Actual full-time UTC and independent coverage are still required
before the strict snapshot can pass.

```powershell
$env:FYP_TEST_SCORE_ARCHIVE = 'C:/path/to/provider-observed-acceptance-20261113-02'
python -B tests/replay_strict_score_archive.py $env:FYP_TEST_SCORE_ARCHIVE
python -B -m pytest -q tests/test_strict_score_archive.py -p no:cacheprovider -o pythonpath=
```

Replay uses the original archive clock and schedule. The opt-in tests mutate
temporary copies only.

For complete prospective history, `CompletedArchiveSource(score_directory,
completion_directory, binding_directory)` verifies the original score versions,
OddsPapi completion captures, committed per-match bindings and coverage evidence.
The coverage evidence combines the full-season fixture inventory with an
independent, unfiltered fixture query through the target's prior-date boundary.
An explicit empty-fixture response is retained with its HTTP status and receipt.
Result and coverage observations become usable only after their new commits.

```powershell
python -B tests/replay_completed_score_archive.py C:/path/to/score-archive C:/path/to/completion-archive C:/path/to/binding-archive
$env:FYP_TEST_COMPLETION_ARCHIVE = 'C:/path/to/completion-archive'
$env:FYP_TEST_COMPLETED_ARCHIVE = 'C:/path/to/binding-archive'
python -B -m pytest -q tests/test_completed_score_archive.py -p no:cacheprovider -o pythonpath=
```

The completed replay samples the actual current UTC clock for the new snapshot
and reuses the exact historical input cutoff for the rejection check. Its output
includes both preparation responses and the new snapshot's precise cutoff.

For a validated server snapshot, `GET /api/v1/upcoming-fixtures/{id}/preparation`
checks the active WDL, O/U and Poisson versions against their qualification
records, file digests and ordered input configuration. The aggregate result is
in `checks.model`, with individual results in `model_tasks`. The standalone
app reads the packaged registry. The full application uses its configured
model control. Freshness and source authentication use their own input checks.
Replay the accepted cutoff and three isolated model failures with:

```powershell
python -B tests/replay_model_preparation.py C:/path/to/score-archive C:/path/to/completion-archive C:/path/to/binding-archive C:/path/to/new-output-directory
```

To run the page regression against those four responses, use the same output
directory and run the frontend tests from `development/apps/replay-web`.

```powershell
$env:FYP_PREPARATION_MODEL_RESPONSES = 'C:/path/to/new-output-directory'
npm test
```

The freshness check compares the snapshot with revisions accepted on or before
its information cutoff. For a completed score archive, supply the server-owned
`accepted_schedules` export to `CompletedArchiveSource`, alongside its
`export-receipt.json`. The export covers accepted full-season entries and their
paired source captures in one read-only database snapshot. Preparation reads the
local files. Its five `freshness_items` record revision currency and rule
applicability separately. A proven replacement blocks the affected input.
Missing policy or acceptance evidence keeps it unknown. Season-cache expiry is
assessed separately from feature freshness.

To reproduce the five GET scenarios, provide an output directory containing the
two export files. The replay writes new responses and an execution receipt.

```powershell
python -B tests/replay_freshness_preparation.py C:/path/to/score-archive C:/path/to/completion-archive C:/path/to/binding-archive C:/path/to/freshness-run
$env:FYP_TEST_ACCEPTED_SCHEDULES = 'C:/path/to/freshness-run/accepted-schedules.json'
python -B -m pytest -q tests/test_freshness.py tests/test_archive_freshness.py -p no:cacheprovider -o pythonpath=
```

Use `FYP_PREPARATION_FRESHNESS_RESPONSES` to select that directory when running
the frontend tests.

For the local strict-input cycle on match 560643, pass the accepted schedule export,
the end-time SQLite ledger (`completion_ledger`) and the activated rule directory
(`freshness_policy`) to `CompletedArchiveSource`. The versioned rule compares the
five input groups against locally accepted versions within the bound season, match
and historical roster. It applies from its recorded activation until kickoff and
requires the original scope. The five-minute homepage cache controls the listing only.

With the API and domain source directories on `PYTHONPATH`, import a verified
bulk capture into the ledger offline. The importer verifies the original response,
SQLite records and per-fixture digests before recording batch acceptance.

```powershell
python -B -m fyp_replay_api.collect_completion_batch C:/path/to/ledger.sqlite3 C:/path/to/bindings C:/path/to/original-completions --bulk-archive C:/path/to/new-bulk-capture
```

For a new background collection, use `--collect` in place of `--bulk-archive`.
The bulk lookup includes all statuses and checks missing bound fixtures by ID.
The ledger retains raw bytes, receipt times, score associations, withdrawals
and corrections. The GET handler opens only local evidence for reading.
Select an actual cutoff after batch acceptance and policy activation and within
the schedule export's coverage. Supply this instant server-side as
`strict_input_cutoff_utc`. The request and kickoff checks use the current clock.
The two-cutoff browser replay is `tests/replay_freshness_cycle_page.py`.

### Local HTTPS source authentication for match 560643

The strict preparation page traces the selected fixture, scores, shots and coverage to
the full-season API response from Football-Data.org, the Football-Data.co.uk CSV, the
OddsPapi finished-fixture batch and the separate coverage-interval response. Their
capture IDs, query parameters, HTTP status, body digests and receipt times are part
of the binding. A newer response with identical bytes has its own capture identity.

The Windows background collector uses the local API keys, a verified TLS connection
and a separate Ed25519 signing key protected with CurrentUser DPAPI. The verification
process uses the observer public key under `%LOCALAPPDATA%/FYP/strict-source-collector/v1`
and independently configured CA roots. Local acceptance used Python 3.12,
`cryptography==46.0.7` and `certifi==2026.7.22`. Give the local process access to
these packages alongside the existing development API and domain modules.

```powershell
python -B -m fyp_replay_api.collect_authenticated_sources C:/path/to/new-cycle
```

In the background, call `collected_history.accept_collection(cycle, fixture,
configuration_path, mapping_path)` to validate and commit the selected inputs. Record
a server cutoff after the required proofs and history acceptance, before kickoff.
Use `create_app(strict_history_source=CollectedHistorySource(cycle),
strict_input_cutoff_utc=cutoff)` for the read-only local app. Its schedule reads
the same local season original. Pass the applicable freshness export and policy to
the source for the separate freshness check. The GET requires no provider credentials.

`tests/replay_source_authentication_page.py` replays the trusted, missing,
same-body wrong-batch and late-admission proof holdings at one recorded cutoff
through the normal listing and preparation page. `FYP_TEST_AUTHENTICATED_COLLECTION`
selects the retained collection for the strict-history regression tests.

For the joint replay, use the read-only schedule export that covers the original
cutoff and configure `completion_archive` with the retained completion ledger,
bindings directory and original completion capture directory, in that order.
The normal preparation response includes `strict_snapshot` with the cutoff and
digest shared by the two checks. The joint browser replay writes the exact bytes
from a single GET and its receipt. `FYP_TEST_JOINT_PREPARATION` points the backend
regression tests at the same export directory.

The strict model replay reconstructs that same snapshot and verifies its saved
digest before using the existing retained control, authenticated runtime loader,
fit guards and task predictors. It records the named C/CS projections, loaded
artifact hashes and all three outputs. Historical inputs and a newer snapshot
presented at the old clock are both checked before model resolution.

```powershell
python -B tests/run_strict_model_archive.py C:/path/to/score-archive C:/path/to/completion-archive C:/path/to/binding-archive C:/path/to/new-output-directory
$env:FYP_TEST_REAL_MODEL_RUNTIME = '1'
python -B -m pytest -q tests/test_strict_model_execution.py -p no:cacheprovider -o pythonpath=
```

Use the existing numerical runtime with the versions required by
`prospective_startup.VERSIONS` and the application dependencies. The input
configuration is read from its original captured bytes and checked against the
archived digest before declaring `increment-1-v1`.

The saved SHAP feature-value tests use only repository-owned authored metadata:

```powershell
python -B -m pytest -q tests/test_saved_shap_feature_values.py -p no:cacheprovider -o pythonpath=
```

`saved_shap_synthetic.py` and `controlled_model_synthetic.py` contain the existing
authored four-row fixture and qualification helper. They read committed feature
definitions under `fyp/config/experiments`; no sibling development checkout,
model execution, training corpus, service or database is needed for these tests.

The local strict-record SHAP replay uses the existing loopback `HistoryDatabase`
and its `saved_shap_results` table. Inject `PostgresSavedShapService` with the same
database as `PreviewStore`, the pinned `background_references(development_root)`
and an explicit local `SavedShapProcess` interpreter. The retained reference
verifies the original training operands and roster before computation. The GET
serves the committed PostgreSQL row with the saved prediction's exact binding.
`tests/replay_strict_saved_shap.py` checks all three archived explanations through
administrator history and repeats the GETs after restart with an empty cache.

The remaining integration tests use native Windows PostgreSQL tools to create a
new loopback-only cluster and a randomly named database. To select these tools
and disposable storage independently of the original machine's defaults:

```powershell
$env:FYP_TEST_POSTGRES_BIN = 'C:\path\to\postgresql\bin'
$env:FYP_TEST_POSTGRES_ROOT = 'C:\path\to\disposable-test-data'
python -B -m pytest -q tests -p no:cacheprovider -o pythonpath=
```

No hosted database URI or credentials are accepted by the fixture. Each
connection checks the local cluster and database identity; the cluster is
stopped on teardown.

`test_strict_schedule_generation.py` replays the authenticated 560642 capture at
the schedule transport boundary. Set `FYP_TEST_STRICT_SCHEDULE_CONFIG` to its
release configuration before kickoff. With `FYP_TEST_REAL_MODEL_RUNTIME=1` and
`FYP_CLOUD_WORKER_PYTHON` pointing to the retained worker environment, the test
also executes and saves a forecast through the hosted application. Schedule
revision cases use separate disposable databases and never start a worker.

`test_cloud_result_linking.py` restores the exact retained prediction for match
560614 into that disposable database, with no initial result/link rows. Only
that historical import temporarily disables the local current-clock insert
trigger as cluster owner; it immediately restores and verifies the trigger.
All application requests use the original limited role, normal HTTPS admin
login, CSRF checks, and the original record-only link endpoint. The existing
packaged season snapshot provides the verified FINISHED 2–1 result.

The test asserts first-link success, idempotent repetition, unchanged prediction
document and digest, and eligible anonymous Forecast results. It does not fetch
new upstream data, run a model, or write to Render/Neon.
