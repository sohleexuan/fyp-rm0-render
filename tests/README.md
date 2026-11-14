# Local regression tests

Run from the repository root with Python 3.12 and the application dependencies
from `requirements-cloud.txt`. The verification environment additionally used
pytest 9.1.1 and httpx 0.28.1. Test dependencies are separate from the deployed
container's dependencies.

The saved SHAP feature-value tests use only repository-owned authored metadata:

```powershell
python -B -m pytest -q tests/test_saved_shap_feature_values.py -p no:cacheprovider -o pythonpath=
```

`saved_shap_synthetic.py` and `controlled_model_synthetic.py` contain the existing
authored four-row fixture and qualification helper. They read committed feature
definitions under `fyp/config/experiments`; no sibling development checkout,
model execution, training corpus, service or database is needed for these tests.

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
