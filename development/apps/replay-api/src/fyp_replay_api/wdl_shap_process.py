"""WDL diagnostic launcher reusing the existing owned-child cleanup lifecycle."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from .preview_process import PreviewProcess
from .wdl_shap_capture import digest


class WdlShapProcess(PreviewProcess):
    def _run(self,request,record,started,*,version_pin=None):
        if version_pin is not None:raise ValueError('SHAP_VERSION_PIN_UNSUPPORTED')
        directory=self.root/'.runtime/wdl-shap-20261023/jobs';directory.mkdir(parents=True,exist_ok=True)
        env=os.environ.copy()
        env.update({n:'1' for n in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS','NUMBA_NUM_THREADS')})
        env['PYTHONPATH']=os.pathsep.join([str(self.root/'apps/replay-api/src'),str(self.root.parent/'fyp/src')])
        env['NUMBA_CACHE_DIR']=str(self.root/'.runtime/wdl-shap-20261023/numba-cache')
        for name in ('FOOTBALL_DATA_API_KEY','FYP_ADMIN_PASSWORD_HASH','FYP_DEVELOPMENT_HISTORY_CONFIG','DATABASE_URL','PGPASSWORD'):
            env.pop(name,None)
        self._folder=tempfile.TemporaryDirectory(prefix='wdl-shap-',dir=directory)
        target=Path(self._folder.name).resolve()
        if target.parent!=directory.resolve():raise ValueError('INVALID_JOB_DIRECTORY')
        path=target/'request.json';path.write_text(json.dumps(request,allow_nan=False),encoding='utf-8')
        with self.lock:
            if self._closed:raise RuntimeError('PREVIEW_RUNTIME_CLOSED')
            self.child=subprocess.Popen([str(self.root/'.runtime/wdl-shap-20261023/runtime/Scripts/python.exe'),
                '-B','-m','fyp_replay_api.wdl_shap_worker',str(path)],cwd=self.root,env=env,
                stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            child=self.child;self._record=record
        stdout,stderr=child.communicate(timeout=120)
        if child.poll() is None:raise RuntimeError('PREVIEW_EXIT_NOT_CONFIRMED')
        self._release(child,record)
        record['worker_diagnostic']=stderr[-16000:]
        if child.returncode or len(stdout)>1_000_000:raise RuntimeError('WDL_SHAP_CHILD_FAILED')
        result=json.loads(stdout)
        if result['request_sha256']!=digest(request) or result['state']!='completed':raise RuntimeError('WDL_SHAP_RESULT_BINDING')
        record.update(elapsed_seconds=time.monotonic()-started,thread_limit=1,
            model_load_attempts=result['model_load_attempts'],shap_calls=result['shap_calls'])
        return result
