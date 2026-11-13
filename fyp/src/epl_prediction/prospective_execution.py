"""Completion-time orchestration using supplied executors and an injected clock.

No clock, loader, provider, model, database or application resource is acquired by
this module. A completion rejection does not cancel or preempt executed tasks.
"""
from .errors import PredictionError, require
from .prospective_adapter import assemble_forecast, execute_tasks
from .prospective_contracts import _utc


def execute_to_completion(request, executors, *, clock):
    """Execute validated tasks, then use one injected completion-time reading.

    The caller owns the clock's accuracy and executor trust. No start time is
    accepted or reused, and no interim forecast is assembled. Existing evidence,
    authentication and unpersisted-record labels remain unchanged.
    """
    require(callable(clock), 'INVALID_CLOCK')
    results = execute_tasks(request, executors)
    try:
        measured = clock()
    except Exception:
        raise PredictionError('CLOCK_FAILURE') from None
    try:
        completion = _utc(measured, 'INVALID_COMPLETION_TIME')
    except Exception:
        raise PredictionError('INVALID_COMPLETION_TIME') from None
    require(request.snapshot.information_cutoff_utc <= completion
            < request.snapshot.fixture.kickoff_at_utc, 'INVALID_COMPLETION_TIME')
    return assemble_forecast(request, results, generated_at_utc=completion)
