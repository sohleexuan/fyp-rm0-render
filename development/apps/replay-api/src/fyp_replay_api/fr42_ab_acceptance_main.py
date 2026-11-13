"""Explicit FR42 A/B host composition; no activation or execution authorization.

Select this factory only in the separately reviewed single-run launch. The
normal development factory retains its two-job default. Environment/request
fields cannot select this three-job budget. All existing flags and admission
checks remain in development_main and the fixed application configuration.
"""
from .development_main import create_app as development_app
from pathlib import Path

from .fr42_parent_diagnostics import attach_parent_diagnostics


def attach_job_bindings(app):
    """Expose only the returned job's metadata on existing authenticated routes."""
    service = app.state.development_preview
    if service.runner is None:
        return app

    def attach(body):
        try:
            with service._lock:
                job = service.executions.get(body.get('execution_id'))
                if job is None or job['revision'] != body.get('input_revision'):
                    return body
                pin = job.get('version_pin', {}).get('pin_sha256')
                if not isinstance(pin, str) or len(pin) != 64 or any(c not in '0123456789abcdef' for c in pin):
                    return body
                binding = {'execution_id': job['execution_id'], 'input_revision': job['revision'], 'pin_sha256': pin}
            return {**body, 'parent_diagnostic_binding': binding}
        except Exception:
            # Missing diagnostic metadata never replaces the original job state.
            return body

    for name in ('generate', 'status'):
        original = getattr(service, name)
        def observed(match_id, _original=original):
            return attach(_original(match_id))
        setattr(service, name, observed)
    return app


def create_app():
    return attach_job_bindings(attach_parent_diagnostics(
        development_app(preview_max_runs=3), Path(__file__).resolve().parents[4]))
