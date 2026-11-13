"""Use a saved prediction's exact guarded model capture for bounded SHAP work.

No active-version lookup, pin preparation or model loading occurs on import.
The shared loader currently captures all three task components. This entry only
exposes the requested task and does not substitute a retained model on failure.
"""
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path

from .controlled_models import check_runtime_bindings, digest, verify_pin
from .model_runtime import RuntimeFailure

TASKS = ('wdl', 'ou', 'goals')
TARGETS = ['home_goals', 'away_goals']


def require(value, reason):
    if not value:
        raise RuntimeFailure(reason)


@contextmanager
def _captured_runtime(runtime):
    """Preserve the same source/operation and state guards as runtime.run()."""
    if hasattr(runtime, '_candidate_task_capture'):
        from .candidate_runtime_sources import captured_sources
        from .candidate_runtime_graph import state_digest, task_state_digest
        content, buffers, roots, apis = runtime._candidate_task_capture

        def check_states():
            for task, state in content['tasks'].items():
                observed = (state_digest(runtime.graphs[task]['model'], apis[task])
                            if task == 'wdl' else task_state_digest(runtime.graphs[task], apis[task]))
                require(observed == state['fitted_state_sha256'], 'WDL_RUNTIME_FITTED_STATE_MISMATCH')

        with captured_sources(content, buffers, roots):
            check_states()
            try:
                yield
            finally:
                check_states()
        return
    if hasattr(runtime, '_candidate_capture'):
        from .candidate_runtime_sources import captured_sources
        from .candidate_runtime_graph import state_digest
        content, buffers, roots, api = runtime._candidate_capture

        def check_state():
            require(state_digest(runtime.graphs['wdl']['model'], api) == content['fitted_state_sha256'],
                    'WDL_RUNTIME_FITTED_STATE_MISMATCH')

        with captured_sources(content, buffers, roots):
            check_state()
            try:
                yield
            finally:
                check_state()
        return
    yield


def _task_artifact(artifact, version):
    if version['task'] != 'goals':
        return artifact
    # The shared loader has already authenticated and inspected the exact
    # job-owned graph. Adapt only its envelope for the unchanged old inspector.
    if 'training' in version['content']:
        job = version['content']['training']['job']
        require(type(artifact) is dict and artifact.get('target_columns') == TARGETS
                and 'output_order' not in artifact
                and artifact.get('training_job_id') == job['job_id']
                and artifact.get('training_plan_sha256') == job['plan_sha256'],
                'SHAP_POISSON_ENVELOPE_MISMATCH')
        return {**{k: v for k, v in artifact.items() if k != 'target_columns'}, 'output_order': list(TARGETS)}
    require(type(artifact) is dict and artifact.get('output_order') == TARGETS
            and 'target_columns' not in artifact, 'SHAP_POISSON_ENVELOPE_MISMATCH')
    return artifact


@contextmanager
def load_saved_task(root, pin, task, *, candidate_policy=None):
    """Yield (artifact, loading) under the saved pin's existing runtime guards.

    ``root`` is the development copy. Candidate authority is obtained by the
    shared loader from trusted composition, or supplied by the worker boundary;
    the saved JSON request cannot create authority. No pin is repaired or
    recaptured after a version switch.
    """
    require(type(task) is str and task in TASKS, 'SHAP_RUNTIME_TASK_UNSUPPORTED')
    verify_pin(pin)
    frozen_pin = deepcopy(pin)
    before = digest(frozen_pin)
    from .model_runtime import load_diagnostic_runtime
    runtime, loading = load_diagnostic_runtime(Path(root).resolve().parent / 'fyp',
        version_pin=frozen_pin, candidate_policy=candidate_policy)
    require(not getattr(runtime, '_inspection_only', False), 'TASK_INSPECTION_NOT_BUSINESS_RUNTIME')
    check_runtime_bindings(frozen_pin, runtime.bindings)
    version = frozen_pin['tasks'][task]
    binding = version['content']['binding']
    expected_artifact = binding['pipelines'][0]['artifact']['sha256']
    observed = loading.get('artifacts', {}).get(task, {})
    require(observed.get('loaded') is True and observed.get('sha256') == expected_artifact
            and task in runtime.graphs, 'SHAP_RUNTIME_ARTIFACT_MISMATCH')
    loading = deepcopy(loading)
    feature = version['content']['feature_configuration']
    detail = dict(task=task, version_id=version['version_id'], version_content_sha256=version['content_sha256'],
        model_version_id=binding['model_version_id'], configuration_sha256=binding['configuration_sha256'],
        artifact_sha256=expected_artifact, feature_configuration_sha256=feature['sha256'],
        preprocessing_source_sha256=feature['preprocessing_source_sha256'],
        preprocessing_metadata_sha256=feature.get('preprocessing_metadata_sha256'),
        preprocessing_binding_sha256=digest(binding['pipelines']))
    if hasattr(runtime, '_candidate_task_capture'):
        states = runtime._candidate_task_capture[0]['tasks']
        detail['fitted_state_sha256'] = states.get(task, {}).get('fitted_state_sha256')
    elif hasattr(runtime, '_candidate_capture') and task == 'wdl':
        detail['fitted_state_sha256'] = runtime._candidate_capture[0]['fitted_state_sha256']
    loading['saved_shap_task'] = detail
    with _captured_runtime(runtime):
        artifact = _task_artifact(runtime.graphs[task], version)
        try:
            yield artifact, loading
        finally:
            require(digest(frozen_pin) == before, 'SHAP_RUNTIME_PIN_MUTATED')
            check_runtime_bindings(frozen_pin, runtime.bindings)
