"""One explicit saved-record explanation, using the existing owned child lifecycle."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

from .controlled_models import digest
from .ou_shap_process import OuShapProcess
from .saved_shap_binding import Unavailable, require, strict_json, validate_explanation, validate_request
from .wdl_shap_capture import utc


class SavedShapProcess(OuShapProcess):
    def __init__(self, root, *, python_executable=None, dependency_paths=(), **options):
        root = Path(root).resolve()
        super().__init__(
            root,
            python_executable=(root/'.runtime/wdl-shap-20261023/runtime/Scripts/python.exe'
                               if python_executable is None else python_executable),
            dependency_paths=dependency_paths,
            **options,
        )

    def _run(self, request, record, started, *, version_pin=None):
        record.update(actions=[], parent_pid=os.getpid(), started_at_utc=utc())
        binding = validate_request(request)
        require(version_pin == request['version_pin'], 'SHAP_REQUEST_BINDING_MISMATCH')
        require(Path(request['root']).resolve() == self.root, 'SHAP_RUNTIME_NAMESPACE_MISMATCH')
        interpreter = self.python_executable
        candidate = any('training' in v['content'] for v in version_pin['tasks'].values())
        # Authenticate the saved candidate authority before allocating/spawning.
        if candidate:
            from .candidate_runtime_policy import configured_policy, WdlRuntimePolicy
            policy = self.candidate_policy or configured_policy()
            require(type(policy) is WdlRuntimePolicy, 'TRAINING_CANDIDATE_EXECUTION_NOT_QUALIFIED')
            self._policy_namespace(policy)
            policy.startup(version_pin, worker=False)
            interpreter = Path(policy.roots.runtime)/'Scripts/python.exe'
        jobs = self.root / '.runtime/saved-shap/jobs'
        jobs.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env.update({name: '1' for name in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS',
                                         'NUMEXPR_NUM_THREADS', 'NUMBA_NUM_THREADS')})
        dependency_paths = () if candidate else self.dependency_paths
        env['PYTHONPATH'] = os.pathsep.join(map(str, (
            self.root/'apps/replay-api/src', self.root.parent/'fyp/src', *dependency_paths,
        )))
        env['NUMBA_CACHE_DIR'] = str(self.root/'.runtime/saved-shap/numba-cache')
        for name in ('FOOTBALL_DATA_API_KEY', 'ODDSPAPI_API_KEY', 'FYP_ADMIN_PASSWORD_HASH',
                     'FYP_DEVELOPMENT_HISTORY_CONFIG',
                     'DATABASE_URL', 'PGPASSWORD'):
            env.pop(name, None)
        self._folder = tempfile.TemporaryDirectory(prefix='owned-saved-shap-', dir=jobs)
        directory = Path(self._folder.name).resolve()
        require(directory.parent == jobs.resolve(), 'INVALID_SHAP_JOB_DIRECTORY')
        target = directory/'request.json'
        target.write_text(json.dumps(request, allow_nan=False), encoding='utf-8')
        with self.lock:
            if self._closed:
                raise RuntimeError('PREVIEW_RUNTIME_CLOSED')
            self.child = subprocess.Popen([str(interpreter),
                '-B', '-m', 'fyp_replay_api.saved_shap_worker', str(target)], cwd=self.root, env=env,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            child = self.child
            self._record = record
        record['actions'].append(dict(at_utc=utc(), action='spawn_owned_child', root_pid=child.pid, parent_pid=os.getpid()))
        stdout, stderr = child.communicate(timeout=120)
        require(child.poll() is not None, 'PREVIEW_EXIT_NOT_CONFIRMED')
        record.update(exit_code=child.returncode, worker_diagnostic=stderr[-16000:])
        self._release(child, record)
        require(not record['cleanup_errors'], 'SHAP_CLEANUP_FAILED')
        require(child.returncode == 0 and len(stdout) <= 1_000_000, 'SAVED_SHAP_CHILD_FAILED')
        result = strict_json(stdout)
        require(result['schema_version'] == 'saved-shap-worker-v1' and result['request_sha256'] == digest(request),
                'SHAP_WORKER_BINDING_MISMATCH')
        require(result['worker_parent_pid'] == child.pid or
                (result['worker_pid'] == child.pid and result['worker_parent_pid'] == os.getpid()),
                'SHAP_WORKER_LINEAGE_MISMATCH')
        if result['state'] == 'unavailable':
            import re
            code = result.get('reason_code')
            require(isinstance(code, str) and re.fullmatch('[A-Z][A-Z0-9_]{0,95}', code), 'SHAP_WORKER_BINDING_MISMATCH')
            raise Unavailable(code)
        require(result['state'] == 'completed' and result['binding'] == binding, 'SHAP_WORKER_BINDING_MISMATCH')
        validate_explanation(result['explanation'], request['record'], request['task'], binding['background_sha256'])
        record.update(worker_pid=result['worker_pid'], worker_parent_pid=result['worker_parent_pid'],
                      lineage_confirmed=True, thread_limit=1, model_load_attempts=result['model_load_attempts'],
                      shap_calls=result['shap_calls'])
        return result
