"""Reuse the exact owned-child timeout/reap boundary; retain job output staging."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
from .preview_process import PreviewProcess
from .wdl_training_contract import TrainingError,LIMIT_SECONDS
from .controlled_models import digest


class TrainingProcess(PreviewProcess):
    worker_module='fyp_replay_api.wdl_training_worker'
    guard_prefix='FYP_WDL_TRAINING'
    def __init__(self,root,*,enabled=False,authorized=False):
        super().__init__(root);self.enabled=enabled;self.authorized=authorized
    def __call__(self,request):
        if not self.enabled or not self.authorized:raise TrainingError('TRAINING_EXECUTION_DISABLED')
        return super().__call__(request)
    def _run(self,request,record,started,*,version_pin=None):
        stage=Path(request['stage']);body=dict(job_id=request['job_id'],spec=request['spec'],plan_sha256=digest(request['spec']))
        if stage.name!=body['job_id'] or stage.parent.name!='staging' or stage.is_symlink():raise TrainingError('TRAINING_STAGING_FAILED')
        self._folder=tempfile.TemporaryDirectory(prefix='worker-',dir=stage)
        path=Path(self._folder.name)/'request.json';path.write_text(json.dumps(body,allow_nan=False),encoding='utf-8')
        env={k:v for k,v in os.environ.items() if k not in ('FOOTBALL_DATA_API_KEY','FYP_ADMIN_PASSWORD_HASH','FYP_DEVELOPMENT_HISTORY_CONFIG')}
        env.update({n:'1' for n in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS')})
        # Only the task-specific guard is passed to the owned child.
        for task in ('WDL','OU','POISSON'):
            for suffix in ('ENABLED','AUTHORIZED'):env.pop('FYP_'+task+'_TRAINING_'+suffix,None)
        env.update({self.guard_prefix+'_ENABLED':'1',self.guard_prefix+'_AUTHORIZED':'1',
            'PYTHONPATH':os.pathsep.join([str(self.root/'apps/replay-api/src'),str(self.root.parent/'fyp/src')])})
        with self.lock:
            if self._closed:raise RuntimeError('PREVIEW_RUNTIME_CLOSED')
            self.child=subprocess.Popen([str(self.root/'.fr3-provider-inference/runtime/Scripts/python.exe'),'-B','-m',self.worker_module,str(path)],
                cwd=self.root,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            child=self.child;self._record=record
        stdout,stderr=child.communicate(timeout=LIMIT_SECONDS)
        if child.poll() is None:raise RuntimeError('PREVIEW_EXIT_NOT_CONFIRMED')
        self._release(child,record)
        if child.returncode or len(stdout)>100000:raise RuntimeError('PREVIEW_CHILD_FAILED')
        result=json.loads(stdout)
        if result.get('job_id')!=body['job_id'] or result.get('plan_sha256')!=body['plan_sha256']:raise RuntimeError('PREVIEW_BINDING_MISMATCH')
        return result
