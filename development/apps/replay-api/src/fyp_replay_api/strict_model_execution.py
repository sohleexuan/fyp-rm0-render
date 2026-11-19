"""Local execution of a validated server snapshot through the retained model runtime."""
from .input_snapshot_contract import _aware_utc
from .prediction_preparation import INPUT_FIELDS, PreparationService, check
from .upcoming import check_match_conditions


def run_strict_models(fixture, evidence, *, clock, control_loader):
    """Check the exact snapshot before resolving or loading the controlled model set."""
    checked = _aware_utc(clock(), 'INVALID_CHECK_TIME')
    checks = {
        'snapshot': check('missing', 'SNAPSHOT_MISSING'),
        'fixture_link': check('unknown', 'FIXTURE_LINK_MISSING'),
        **{name: check('unknown', 'SNAPSHOT_CHECK_UNAVAILABLE') for name in INPUT_FIELDS},
    }
    mode, passed = PreparationService._inspect_evidence(fixture, evidence, checked, checks)
    conditions = check_match_conditions(fixture, checked)
    result = dict(
        status='blocked', snapshot_checks_passed=False, evidence_mode=mode,
        checked_at_utc=checked.isoformat(), checks={name: value.model_dump() for name, value in checks.items()},
        match_conditions=conditions.model_dump(mode='json'), model_loads=0, model_calls=0, tasks={},
    )
    if not passed or not conditions.all_passed:
        return result

    from epl_prediction.prospective_contracts import validate_snapshot
    from epl_prediction.serialization import content_sha256
    from .controlled_models import digest, verify_execution_result
    from .execution_processing import execution_input
    from .preview_worker import scientific_tools, loaded_runtime, execution_response
    from .model_runtime import predict_task

    declaration = evidence.declaration
    snapshot = declaration.snapshot
    validate_snapshot(snapshot)
    fingerprint = content_sha256(snapshot)
    if fingerprint != declaration.feature_snapshot_sha256:
        raise ValueError('SNAPSHOT_BINDING_MISMATCH')
    control = control_loader()
    pin = control.resolve(snapshot.feature_names, declaration.configuration_version)
    if pin is None:
        raise ValueError('CONTROLLED_MODEL_SET_MISSING')
    request_input = execution_input(evidence)
    request = dict(
        input=request_input, input_sha256=digest(request_input),
        input_revision=digest(dict(snapshot_sha256=fingerprint, version_pin_sha256=pin['pin_sha256'])),
    )
    tools = scientific_tools()
    calls = []
    fields = {}

    def counted_predictor(artifact, task_input, match_id):
        now = _aware_utc(clock(), 'INVALID_CHECK_TIME')
        if not snapshot.information_cutoff_utc <= now < snapshot.fixture.kickoff_at_utc:
            raise ValueError('KICKOFF_NOT_FUTURE')
        if content_sha256(snapshot) != fingerprint:
            raise ValueError('SNAPSHOT_BINDING_MISMATCH')
        task = task_input.binding.task
        columns = task_input.raw_features
        transformed = task_input.binding.pipelines[0].transformed_features
        pipelines = (artifact['models'] if task == 'goals'
                     else {task: artifact['base_pipeline'] if task == 'ou' else artifact['model']})
        for pipeline in pipelines.values():
            preprocessing = pipeline.named_steps['preprocess']
            if tuple(preprocessing.feature_names_in_) != columns:
                raise ValueError('FITTED_INPUT_COLUMNS_MISMATCH')
            if tuple(preprocessing.get_feature_names_out()) != transformed:
                raise ValueError('FITTED_TRANSFORM_COLUMNS_MISMATCH')
        fields[task] = dict(
            raw_features=list(columns), raw_values=list(task_input.raw_values),
            snapshot_indices=[snapshot.feature_names.index(name) for name in columns],
            transformed_features=list(transformed),
        )
        calls.append(task)
        return predict_task(artifact, task_input, match_id)

    with loaded_runtime(tools, pin, None) as held:
        computed = held.runtime.run(snapshot, clock=clock, predictor=counted_predictor)
    response = execution_response(request, pin, tools, held, computed)
    verify_execution_result(pin, response)
    if content_sha256(snapshot) != fingerprint:
        raise ValueError('SNAPSHOT_BINDING_MISMATCH')
    if sorted(calls) != ['goals', 'ou', 'wdl']:
        raise ValueError('MODEL_CALL_SET_MISMATCH')
    response.update(
        status='computed' if all(task['status'] == 'computed' for task in computed['tasks'].values()) else 'incomplete',
        snapshot_checks_passed=True, checks=result['checks'], checked_at_utc=checked.isoformat(),
        feature_snapshot_sha256=fingerprint, feature_snapshot_id=declaration.feature_snapshot_id,
        input_cutoff_utc=snapshot.information_cutoff_utc.isoformat(),
        configuration_version=declaration.configuration_version, dataset_version=declaration.dataset_version,
        model_loads=1, model_calls=len(calls), model_call_tasks=calls,
        field_mapping=fields, version_pin=pin,
    )
    return response
