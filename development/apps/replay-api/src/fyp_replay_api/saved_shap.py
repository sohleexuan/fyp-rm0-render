"""Default-off, record-scoped SHAP retention. No business prediction writes."""
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
import os
import stat
from threading import Lock
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from .admin_auth import require_admin
from .controlled_models import canonical, digest, sha
from .saved_shap_binding import (TASKS, Unavailable, record_binding, require, strict_json,
                                 validate_background, validate_explanation, validate_request)

MAX_BACKGROUND = 12 * 1024 * 1024
MAX_RESULT = 1_000_000


def safe_path(path):
    path = Path(path).absolute()
    for item in (path, *path.parents):
        if not item.exists() and not item.is_symlink():
            continue
        info = item.lstat()
        require(not stat.S_ISLNK(info.st_mode) and not getattr(info, 'st_file_attributes', 0) & 0x400,
                'EVIDENCE_LINK_FORBIDDEN')
    return path


def read_json(path, limit, expected=None):
    path = safe_path(path)
    require(stat.S_ISREG(path.lstat().st_mode), 'EVIDENCE_UNREADABLE')
    with path.open('rb') as stream:
        raw = stream.read(limit + 1)
    require(len(raw) <= limit, 'EVIDENCE_TOO_LARGE')
    if expected is not None:
        import hashlib
        require(hashlib.sha256(raw).hexdigest() == expected, 'BACKGROUND_DIGEST_MISMATCH')
    return strict_json(raw)


@dataclass(frozen=True)
class BackgroundReference:
    """Trusted composition only: a reviewed training-only JSON and exact byte pin.

    Keys in SavedShapService.backgrounds are (task, version-content SHA). No
    request, environment variable or active model can select this path or pin.
    The canonical content hash is required separately because source JSON may
    have whitespace. Both identities are checked before any child is launched.
    """
    path: Path
    file_sha256: str
    content_sha256: str
    operands_path: Path | None = None
    operands_file_sha256: str | None = None
    roster_path: Path | None = None
    roster_file_sha256: str | None = None

    def capture(self, version, task):
        require(sha(self.file_sha256) and sha(self.content_sha256), 'BACKGROUND_EVIDENCE_MISSING')
        value = read_json(self.path, MAX_BACKGROUND, self.file_sha256)
        require(digest(value) == self.content_sha256, 'BACKGROUND_DIGEST_MISMATCH')
        validate_background(value, version, task)
        require(self.operands_path is not None and sha(self.operands_file_sha256) and
                value['provenance']['evidence_sha256'] == self.operands_file_sha256,
                'BACKGROUND_EVIDENCE_MISSING')
        source = read_json(self.operands_path, MAX_BACKGROUND, self.operands_file_sha256)
        if 'training' in version['content']:
            require(self.operands_file_sha256 == version['content']['training']['job']['plan']['input_hashes']['train'] and
                    source['role'] == 'train' and source['feature_names'] == value['feature_names'],
                    'BACKGROUND_TRAINING_SOURCE_MISMATCH')
            rows = source['rows']
            expected_roster = [dict(match_id=r['match_id'], season=r['season'], match_date=r['match_date'], split='train') for r in rows]
            require([r['values'] for r in rows] == value['values'] and
                    [r['match_id'] for r in rows] == value['match_ids'] and expected_roster == value['roster'],
                    'BACKGROUND_OPERANDS_MISMATCH')
        else:
            require(source['feature_names'] == value['feature_names'] and source['values'] == value['values'] and
                    source['match_ids'] == value['match_ids'], 'BACKGROUND_OPERANDS_MISMATCH')
            require(self.roster_path is not None and sha(self.roster_file_sha256), 'BACKGROUND_EVIDENCE_MISSING')
            roster = read_json(self.roster_path, MAX_BACKGROUND, self.roster_file_sha256)
            require(roster['items'] == value['roster'], 'BACKGROUND_ROSTER_INVALID')
        return value


class SavedShapService:
    def __init__(self, root=None, *, directory=None, backgrounds=None, enabled=False, authorized=False,
                 runner_factory=None):
        require(type(enabled) is bool and type(authorized) is bool, 'SAVED_SHAP_MODE_INVALID')
        self.root = Path(root) if root is not None else Path(__file__).resolve().parents[4]
        self.directory = Path(directory) if directory is not None else self.root/'.runtime/saved-shap/results'
        self.backgrounds = dict(backgrounds or {})
        require(all(type(k) is tuple and len(k) == 2 and k[0] in TASKS and sha(k[1]) and
                    type(v) is BackgroundReference for k, v in self.backgrounds.items()), 'BACKGROUND_REGISTRY_INVALID')
        self.enabled, self.authorized = enabled, authorized
        self.runner_factory = runner_factory
        self.lock = Lock()
        self.lifecycle_lock = Lock()
        self.runner = None
        self.closed = False

    def close(self):
        with self.lifecycle_lock:
            self.closed = True
            runner = self.runner
        return runner.close() if runner is not None else True

    def _base(self, record_id, task, history):
        enabled = self.enabled and history.enabled and not self.closed
        return dict(schema_version='saved-shap-display-v1', record_id=record_id, task=task,
                    state='unavailable' if enabled else 'disabled',
                    reason_code='EXPLANATION_NOT_RETAINED' if enabled else 'SAVED_SHAP_DISABLED',
                    mode='development_preview', publishable=False, predictions_available=False,
                    strict_snapshot_passed=False, compute_enabled=enabled and self.authorized,
                    explanation=None)

    def _binding_scope(self, record_id, task, history):
        require(task in TASKS, 'EXPLANATION_TASK_INVALID')
        record = deepcopy(history.detail(record_id))
        require(record['record_id'] == record_id, 'SAVED_RECORD_BINDING_MISMATCH')
        pin = record['document'].get('version_association')
        require(pin is not None, 'SAVED_VERSION_BINDING_MISSING')
        # Validate all record/pin/model fields even when a background is absent.
        record_binding(record, task, '0'*64)
        version = pin['tasks'][task]
        reference = self.backgrounds.get((task, version['content_sha256']))
        require(reference is not None, 'BACKGROUND_NOT_CONFIGURED')
        binding = record_binding(record, task, reference.content_sha256)
        return record, pin, version, reference, binding

    def _scope(self, record_id, task, history):
        record, pin, version, reference, binding = self._binding_scope(record_id, task, history)
        path = safe_path(self.directory)/(digest(binding)+'.json')
        return record, pin, version, reference, binding, path

    @classmethod
    def _read(cls, path, record, task, binding):
        retained = read_json(path, MAX_RESULT)
        return cls._validate_retained(retained, record, task, binding)

    @staticmethod
    def _validate_retained(retained, record, task, binding):
        require(retained['schema_version'] == 'saved-shap-retention-v1' and
                digest(retained['content']) == retained['content_sha256'], 'EXPLANATION_RETENTION_CHANGED')
        content = retained['content']
        require(content['global_scope_sha256'] == digest({k: binding[k] for k in
            ('task', 'version_content_sha256', 'configuration_sha256', 'artifact_sha256', 'background_sha256')}),
            'EXPLANATION_BINDING_MISMATCH')
        require(content['binding'] == binding and content['cleanup']['close_confirmed'] is True and
                content['cleanup']['cleanup_pending'] is False and len(content['cleanup']['records']) == 1,
                'SHAP_CLEANUP_FAILED')
        process = content['cleanup']['records'][0]
        require(process['cleanup_confirmed'] is True and process['cleanup_errors'] == [] and
                0 <= process['elapsed_seconds'] <= 120, 'SHAP_CLEANUP_FAILED')
        return validate_explanation(content['explanation'], record, task, binding['background_sha256'])

    @staticmethod
    def _reason(error):
        if isinstance(error, Unavailable):
            return error.code
        if type(error).__module__ == 'fyp_replay_api.preview_process' and type(error).__name__ == 'PreviewProcessError':
            import subprocess
            if error.cleanup_errors or str(error) == 'PREVIEW_CLEANUP_UNCONFIRMED':
                return 'SHAP_CLEANUP_FAILED'
            if isinstance(error.original_error, subprocess.TimeoutExpired):
                return 'SHAP_TIMEOUT'
            if isinstance(error.original_error, Unavailable):
                return error.original_error.code
            return 'SHAP_EXECUTION_UNAVAILABLE'
        if isinstance(error, FileNotFoundError):
            return 'EVIDENCE_MISSING'
        if isinstance(error, OSError):
            return 'EVIDENCE_UNREADABLE'
        if isinstance(error, (KeyError, ValueError, TypeError, AttributeError, OverflowError, RecursionError)):
            return 'EVIDENCE_INCONSISTENT'
        return 'SAVED_RECORD_UNAVAILABLE'

    def status(self, record_id, task, history):
        response = self._base(record_id, task, history)
        if response['state'] == 'disabled':
            return response
        try:
            record, _, _, _, binding, path = self._scope(record_id, task, history)
            if not path.exists():
                return response
            value = self._read(path, record, task, binding)
            response.update(state='available', reason_code=None, explanation=value)
        except Exception as error:
            response['reason_code'] = self._reason(error)
        return response

    def compute(self, record_id, task, history, *, publish_guard=lambda: None):
        response = self._base(record_id, task, history)
        if response['state'] == 'disabled':
            return response
        if not self.authorized:
            response.update(reason_code='SAVED_SHAP_NOT_AUTHORIZED', compute_enabled=False)
            return response
        if not self.lock.acquire(blocking=False):
            response['reason_code'] = 'SHAP_BUSY'
            return response
        try:
            require(not self.closed, 'SAVED_SHAP_DISABLED')
            require(self.runner is None, 'SHAP_CLEANUP_FAILED')
            record, pin, version, reference, binding, path = self._scope(record_id, task, history)
            if path.exists():
                response.update(state='available', reason_code=None, explanation=self._read(path, record, task, binding))
                return response
            try:
                background = reference.capture(version, task)
            except FileNotFoundError:
                raise Unavailable('BACKGROUND_MISSING') from None
            request = dict(schema_version='saved-shap-request-v1', root=str(self.root.resolve()), task=task,
                           record=record, version_pin=pin, background=background, binding=binding)
            validate_request(request)
            if self.runner_factory is None:
                from .saved_shap_process import SavedShapProcess
                runner = SavedShapProcess(self.root)
            else:
                runner = self.runner_factory(self.root)
            with self.lifecycle_lock:
                require(not self.closed, 'SAVED_SHAP_DISABLED')
                self.runner = runner
            try:
                result = runner.execute_pinned(request, pin)
            finally:
                close_confirmed = runner.close()
            cleanup = dict(close_confirmed=close_confirmed, cleanup_pending=runner.cleanup_pending,
                           records=deepcopy(runner.records))
            require(close_confirmed and not runner.cleanup_pending and len(runner.records) == 1 and
                    runner.records[0]['cleanup_confirmed'] and not runner.records[0]['cleanup_errors'], 'SHAP_CLEANUP_FAILED')
            require(result['state'] == 'completed' and result['request_sha256'] == digest(request) and
                    result['binding'] == binding, 'SHAP_WORKER_BINDING_MISMATCH')
            value = validate_explanation(result['explanation'], record, task, binding['background_sha256'])
            require(value['global']['rows'] == len(background['values']) and
                    all(value['global'][k] == background[k] for k in ('seasons', 'first_match_date', 'last_match_date')),
                    'EXPLANATION_COHORT_INVALID')
            # Re-read immutable identity and session after work. Never rewrite a prediction.
            require(record_binding(history.detail(record_id), task, reference.content_sha256) == binding,
                    'SAVED_RECORD_BINDING_MISMATCH')
            require(not self.closed, 'SAVED_SHAP_DISABLED')
            publish_guard()
            content = dict(binding=binding, explanation=value, cleanup=cleanup,
                           global_scope_sha256=digest({k: binding[k] for k in
                               ('task', 'version_content_sha256', 'configuration_sha256', 'artifact_sha256', 'background_sha256')}))
            retained = dict(schema_version='saved-shap-retention-v1', content=content, content_sha256=digest(content))
            safe_path(self.directory).mkdir(parents=True, exist_ok=True)
            # Exclusive immutable publication; readers reject an interrupted partial file.
            with path.open('xb') as stream:
                stream.write(canonical(retained))
                stream.flush()
                os.fsync(stream.fileno())
            response.update(state='available', reason_code=None, explanation=self._read(path, record, task, binding))
        except HTTPException:
            raise
        except Exception as error:
            response['reason_code'] = self._reason(error)
        finally:
            if self.runner is not None:
                if self.runner.close() and not self.runner.cleanup_pending:
                    self.runner = None
            self.lock.release()
        return response


router = APIRouter(dependencies=[Depends(require_admin)])


@router.get('/api/v1/development-previews/{record_id}/saved-explanations/{task}')
def status(request: Request, record_id: UUID, task: str):
    if request.query_params or task not in TASKS:
        raise HTTPException(400, 'INVALID_EXPLANATION_QUERY')
    return request.app.state.saved_shap.status(str(record_id), task, request.app.state.development_history)


@router.post('/api/v1/development-previews/{record_id}/saved-explanations/{task}')
async def compute(request: Request, record_id: UUID, task: str):
    from .development_preview import empty_body
    if request.query_params or task not in TASKS:
        raise HTTPException(400, 'INVALID_EXPLANATION_QUERY')
    await empty_body(request)
    return await run_in_threadpool(lambda: request.app.state.saved_shap.compute(str(record_id), task,
        request.app.state.development_history, publish_guard=lambda: require_admin(request)))
