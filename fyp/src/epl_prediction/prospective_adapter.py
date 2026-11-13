"""Injected transform/predict-only task boundary, without acquisition or persistence.

An executor is trusted code supplied by a future dispatcher, not a user-selectable
model or an authenticated artifact. This module does not construct a real or a
synthetic executor, load models, fit anything, contact sources, or read a clock.
"""
from dataclasses import dataclass
import math
from typing import Callable

from .errors import PredictionError, require
from .prospective_contracts import (ClassifierValues, ExecutorResult, ForecastRecord,
                                    MarketProbabilities, PoissonValues, PredictionRequest,
                                    TASKS, TaskBinding, TaskForecast, TaskInput, _probabilities,
                                    _utc, validate_binding, validate_poisson, validate_request)
from .serialization import content_sha256


@dataclass(frozen=True)
class BoundTaskExecutor:
    binding: TaskBinding
    execute: Callable[[TaskInput], ExecutorResult]

    def __post_init__(self):
        validate_binding(self.binding)
        require(callable(self.execute), 'MISSING_EXECUTOR')


def _classifier(output, binding):
    task = binding.task
    require(type(output) is ClassifierValues and type(output.classes) is tuple
            and all(type(c) is int for c in output.classes)
            and len(output.classes) == len(binding.class_mapping)
            and set(output.classes) == {code for code, _ in binding.class_mapping},
            'INVALID_CLASSES')
    require(output.processing == ('raw' if task == 'wdl' else 'fitted_sigmoid'),
            'INVALID_PROBABILITY_PROCESSING')
    _probabilities(output.probabilities, len(output.classes), 'INVALID_PROBABILITIES')
    ordered = tuple(output.probabilities[output.classes.index(code)]
                    for code, _ in binding.class_mapping)
    if task == 'ou':
        # Validate both supplied outputs, then make the complement explicit. This
        # never fits or reapplies sigmoid calibration to an already calibrated value.
        require(math.isclose(ordered[0], 1 - ordered[1], rel_tol=0, abs_tol=1e-12),
                'INVALID_PROBABILITIES')
        ordered = (1 - ordered[1], ordered[1])
    return MarketProbabilities(task, tuple(label for _, label in binding.class_mapping),
                               ordered, 'selected_classifier_role',
                               ('lr_wdl_C_raw',) if task == 'wdl'
                               else ('lr_ou_C_raw', 'lr_ou_C_sigmoid'),
                               'none' if task == 'wdl' else 'sigmoid')


def _validate_executor_result(request, binding, result):
    """Shared result checks, including fail-before-next-task protections."""
    require(type(result) is ExecutorResult and type(result.binding) is TaskBinding
            and result.binding == binding and type(result.feature_snapshot_sha256) is str
            and result.feature_snapshot_sha256 == request.feature_snapshot_sha256,
            'OUTPUT_BINDING_MISMATCH', component_id=binding.configuration_id)
    require(type(result.evidence_mode) is str and result.evidence_mode == request.evidence_mode,
            'EVIDENCE_MODE_MISMATCH')
    if binding.task == 'goals':
        validate_poisson(result.output)
        require(type(result.output) is PoissonValues
                and len(result.output.top_scorelines) == request.top_scorelines,
                'INVALID_POISSON_OUTPUT')
        return None
    return _classifier(result.output, binding)


def assemble_forecast(request, results, *, generated_at_utc):
    """Validate explicit results and caller-declared time for an unpersisted record.

    Temporal consistency does not independently establish execution completion.
    """
    validate_request(request)
    generated = _utc(generated_at_utc, 'INVALID_GENERATION_TIME')
    require(request.snapshot.information_cutoff_utc <= generated
            < request.snapshot.fixture.kickoff_at_utc, 'INVALID_TEMPORAL_ORDER')
    require(type(results) is tuple and len(results) == len(TASKS)
            and all(type(r) is ExecutorResult for r in results), 'MISSING_TASK_OUTPUT')
    tasks = []
    for binding, result in zip(request.task_bindings, results):
        classifier = _validate_executor_result(request, binding, result)
        if binding.task == 'goals':
            ids = tuple(p.component_id for p in binding.pipelines)
            tasks.append(TaskForecast(binding, result.output,
                MarketProbabilities('wdl', ('H', 'D', 'A'), result.output.wdl_probabilities,
                                    'poisson_derived', ids, 'none'),
                MarketProbabilities('ou', ('Under', 'Over'), result.output.ou_probabilities,
                                    'poisson_derived', ids, 'none')))
        else:
            tasks.append(TaskForecast(binding, classifier))
    return ForecastRecord(request, generated, tuple(tasks))


def execute_tasks(request: PredictionRequest, executors: tuple[BoundTaskExecutor, ...]):
    """Return validated results without a clock read or an interim forecast record.

    The complete executor binding set is checked before the first callable, and
    each result is validated before the next task. No missing task has a fallback.
    """
    validate_request(request)
    require(type(executors) is tuple and len(executors) == len(TASKS)
            and all(type(e) is BoundTaskExecutor for e in executors), 'MISSING_EXECUTOR')
    # Check the entire dispatch set before any callable runs.
    for expected, executor in zip(request.task_bindings, executors):
        executor.__post_init__()
        require(executor.binding == expected, 'EXECUTOR_BINDING_MISMATCH',
                component_id=expected.configuration_id)
    fingerprint = content_sha256(request)
    values = request.snapshot.feature_map
    results = []
    for binding, executor in zip(request.task_bindings, executors):
        columns = binding.pipelines[0].raw_features
        task_input = TaskInput(binding, request.feature_snapshot_sha256,
                               columns, tuple(values[name] for name in columns),
                               top_scorelines=request.top_scorelines if binding.task == 'goals' else None)
        try:
            result = executor.execute(task_input)
        except Exception:
            raise PredictionError('EXECUTOR_FAILURE', component_id=binding.configuration_id) from None
        require(content_sha256(request) == fingerprint, 'INPUT_MUTATION',
                component_id=binding.configuration_id)
        # Fail before invoking another task if this executor returned invalid data.
        _validate_executor_result(request, binding, result)
        results.append(result)
    return tuple(results)


def execute_request(request: PredictionRequest, executors: tuple[BoundTaskExecutor, ...], *, generated_at_utc):
    """Call all explicitly bound tasks with a caller-declared generation time.

    Early validation establishes declared temporal consistency, not measured
    completion or a runtime deadline. The completion wrapper separately obtains
    an injected clock value after all required executions. The dispatcher owns
    artifact/fitted-state authentication; reference consistency does not authorize
    dispatch. Test-double mode is retained.
    """
    validate_request(request)
    generated = _utc(generated_at_utc, 'INVALID_GENERATION_TIME')
    require(request.snapshot.information_cutoff_utc <= generated
            < request.snapshot.fixture.kickoff_at_utc, 'INVALID_TEMPORAL_ORDER')
    results = execute_tasks(request, executors)
    return assemble_forecast(request, results, generated_at_utc=generated)
