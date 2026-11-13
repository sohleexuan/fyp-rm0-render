"""Explicit worker for one immutable saved-prediction SHAP request."""
import json
import os
from pathlib import Path
import sys

from .controlled_models import digest
from .saved_shap_binding import validate_request


def run(request, *, candidate_policy=None):
    binding = validate_request(request)  # Before any numerical import/load.
    from .saved_shap_runtime import load_saved_task
    from .saved_shap_compute import compute
    with load_saved_task(Path(request['root']), request['version_pin'], request['task'],
                         candidate_policy=candidate_policy) as (artifact, loading):
        explanation = compute(request, artifact, loading)
    if explanation['binding'] != binding:
        raise ValueError('SAVED_SHAP_WORKER_BINDING_MISMATCH')
    return {'schema_version': 'saved-shap-worker-v1', 'state': 'completed',
            'request_sha256': digest(request), 'binding': binding, 'explanation': explanation,
            'worker_pid': os.getpid(), 'worker_parent_pid': os.getppid(),
            'model_load_attempts': len(loading['artifacts']), 'shap_calls': explanation['shap_calls']}


def main():
    from .wdl_shap_capture import bounded
    from .saved_shap_binding import strict_json
    import re
    request = strict_json(bounded(Path(sys.argv[1]), 16 * 1024 * 1024))
    try:
        result = run(request)
    except Exception as error:
        code = str(error)
        code = ('SHAP_DEPENDENCY_UNAVAILABLE' if isinstance(error, ImportError) else
                code if re.fullmatch('[A-Z][A-Z0-9_]{0,95}', code) else 'SHAP_CONFIGURATION_INCOMPATIBLE')
        result = dict(schema_version='saved-shap-worker-v1', state='unavailable', reason_code=code,
                      request_sha256=digest(request), worker_pid=os.getpid(), worker_parent_pid=os.getppid())
    print(json.dumps(result, allow_nan=False, separators=(',', ':')))


if __name__ == '__main__':
    main()
