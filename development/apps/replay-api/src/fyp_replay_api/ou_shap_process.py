"""One owned OU diagnostic child, using the established cleanup lifecycle."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from .preview_process import PreviewProcess
from .wdl_shap_capture import digest,utc


class OuShapProcess(PreviewProcess):
    def _stop(self,child):
        if child is not self.child:raise RuntimeError('OU_CHILD_OWNERSHIP_MISMATCH')
        self._record['actions'].append({'at_utc':utc(),'action':'terminate_owned_tree','root_pid':child.pid})
        return super()._stop(child)

    def _release(self,child,record):
        record['actions'].append({'at_utc':utc(),'action':'pipes_reaped_exit_confirmed','root_pid':child.pid,'exit_code':child.returncode})
        super()._release(child,record)
        record['actions'].append({'at_utc':utc(),'action':'tracking_released_after_reap','root_pid':child.pid})

    def close(self):
        record=self.records[-1] if self.records else None
        if record is not None:record['actions'].append({'at_utc':utc(),'action':'close','tracked_root_pid':self.child.pid if self.child else None})
        confirmed=super().close()
        if record is not None:record['actions'].append({'at_utc':utc(),'action':'close_result','cleanup_confirmed':confirmed})
        return confirmed

    def _run(self,request,record,started,*,version_pin=None):
        record.update(actions=[],parent_pid=os.getpid(),started_at_utc=utc())
        if version_pin is not None:raise ValueError('SHAP_VERSION_PIN_UNSUPPORTED')
        jobs=self.root/'.runtime/ou-shap-20261023/jobs';jobs.mkdir(parents=True,exist_ok=True)
        env=os.environ.copy()
        env.update({n:'1' for n in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS','NUMBA_NUM_THREADS')})
        env['PYTHONPATH']=os.pathsep.join([str(self.root/'apps/replay-api/src'),str(self.root.parent/'fyp/src')])
        env['NUMBA_CACHE_DIR']=str(self.root/'.runtime/ou-shap-20261023/numba-cache')
        for name in ('FOOTBALL_DATA_API_KEY','FYP_ADMIN_PASSWORD_HASH','FYP_DEVELOPMENT_HISTORY_CONFIG','DATABASE_URL','PGPASSWORD'):
            env.pop(name,None)
        self._folder=tempfile.TemporaryDirectory(prefix='owned-ou-',dir=jobs)
        directory=Path(self._folder.name).resolve()
        if directory.parent!=jobs.resolve():raise ValueError('INVALID_OU_JOB_DIRECTORY')
        target=directory/'request.json';target.write_text(json.dumps(request,allow_nan=False),encoding='utf-8')
        with self.lock:
            if self._closed:raise RuntimeError('PREVIEW_RUNTIME_CLOSED')
            self.child=subprocess.Popen([str(self.root/'.runtime/wdl-shap-20261023/runtime/Scripts/python.exe'),'-B','-m',
                'fyp_replay_api.ou_shap_worker',str(target)],cwd=self.root,env=env,stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            child=self.child;self._record=record
            record.update(owned_root_pid=child.pid)
        record['actions'].append({'at_utc':utc(),'action':'spawn_owned_child','root_pid':child.pid,'parent_pid':os.getpid()})
        stdout,stderr=child.communicate(timeout=120)
        if child.poll() is None:raise RuntimeError('PREVIEW_EXIT_NOT_CONFIRMED')
        record.update(exit_code=child.returncode,exited_at_utc=utc(),worker_diagnostic=stderr[-16000:])
        self._release(child,record)
        if child.returncode or len(stdout)>1000000:raise RuntimeError('OU_SHAP_CHILD_FAILED')
        result=json.loads(stdout)
        if result['state']!='completed' or result['request_sha256']!=digest(request):raise RuntimeError('OU_SHAP_RESULT_BINDING')
        if not (result['worker_parent_pid']==child.pid or (result['worker_pid']==child.pid and result['worker_parent_pid']==os.getpid())):
            raise RuntimeError('OU_WORKER_LINEAGE_MISMATCH')
        record.update(worker_pid=result['worker_pid'],worker_parent_pid=result['worker_parent_pid'],lineage_confirmed=True,
            elapsed_seconds=time.monotonic()-started,thread_limit=1,model_load_attempts=result['model_load_attempts'],shap_calls=result['shap_calls'])
        return result
