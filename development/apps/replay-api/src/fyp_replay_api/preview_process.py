"""Bounded child execution. Ordinary requests never import numerical libraries."""
from copy import deepcopy
import math
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
from threading import Lock, Timer
import time

from .controlled_models import digest, sha


class PreviewProcessError(RuntimeError):
    def __init__(self, code, original_error, cleanup_errors):
        super().__init__(code)
        self.original_error=original_error
        self.cleanup_errors=tuple(cleanup_errors)


def error_details(error):
    details={'type':type(error).__name__,'message':str(error)}
    for name in ('returncode','timeout','stdout','stderr','output'):
        value=getattr(error,name,None)
        if isinstance(value,bytes): value=value.decode('utf-8',errors='replace')
        if isinstance(value,str): value=value[-16000:]
        if value is not None: details[name]=value
    return details


def _protocol_json(raw):
    def unique(pairs):
        result={}
        for key,value in pairs:
            if key in result:raise ValueError('DUPLICATE_PROTOCOL_KEY')
            result[key]=value
        return result
    def invalid_constant(value):raise ValueError('INVALID_PROTOCOL_CONSTANT')
    return json.loads(raw,object_pairs_hook=unique,parse_constant=invalid_constant)


class PreviewProcess:
    def __init__(self, root, *, candidate_policy=None, monotonic=None, timer_factory=None,
                 python_executable=None, dependency_paths=None):
        self.root=Path(root).resolve(); self.child=None; self.lock=Lock(); self.records=[]
        self._active=False; self._closed=False; self._folder=None; self._record=None
        self.candidate_policy=candidate_policy
        self.python_executable = (Path(python_executable).resolve() if python_executable is not None
                                  else self.root/'.fr3-provider-inference/runtime/Scripts/python.exe')
        self.dependency_paths = (tuple(Path(path).resolve() for path in dependency_paths)
                                 if dependency_paths is not None else (self.root/'.nfr4/venv/Lib/site-packages',))
        self._monotonic=monotonic or time.monotonic
        self._timer_factory=timer_factory or Timer
        self._prepared=None; self._timer=None

    def _worker_paths(self, pin):
        paths = (self.root/'apps/replay-api/src', self.root.parent/'fyp/src')
        if pin is None or 'runtime_binding' not in pin:
            paths += self.dependency_paths
        return os.pathsep.join(map(str, paths))

    @property
    def cleanup_pending(self):
        with self.lock:
            ready=(self.child is not None and self.child.poll() is None
                and self._prepared is not None and self._prepared['state']=='ready'
                and self._monotonic()<self._prepared['deadline'])
            return self.child is not None and not self._active and not ready

    @property
    def prepared_status(self):
        """Local lifecycle metadata only; callers cannot mutate the held pin."""
        with self.lock:
            prepared=self._prepared
            if prepared is None:return {'state':'absent','ready':False}
            remaining=max(0,prepared['deadline']-self._monotonic())
            state=prepared['state']
            if not remaining and state in ('preparing','ready','executing'):state='expired'
            return {**deepcopy(prepared.get('ready_metadata',{})), 'state':state,
                'ready':state=='ready' and self.child is not None and self.child.poll() is None and not self._active,
                'remaining_seconds':remaining}

    def close(self):
        with self.lock:
            self._closed=True
            timer=self._timer; self._timer=None
            if self._prepared is not None and self._prepared['state'] in ('preparing','ready','executing'):
                self._prepared['state']='discarded'
            child=self.child
            active=self._active; record=self._record
            if child is not None and not active: self._active=True
        if timer is not None:timer.cancel()
        if child is None:return not active
        if active:
            # The running caller owns communicate(); never race its pipe readers.
            self._try_stop(child,record)
            return False
        try:
            return self._reap(child,record)[0]
        finally:
            with self.lock: self._active=False

    @staticmethod
    def _stop(child):
        # Windows venv launchers have a base-interpreter child. Stop only the
        # process tree whose root was captured from this exact Popen call.
        if os.name=='nt':
            subprocess.run(['taskkill','/PID',str(child.pid),'/T','/F'],stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,text=True,timeout=5,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),check=True)
        else: child.kill()

    def _try_stop(self,child,record):
        try:
            if child.poll() is None: self._stop(child)
        except Exception as error:
            record['cleanup_errors'].append(error_details(error))

    def _release(self,child,record):
        # Only after communicate returned AND poll confirmed exit.
        with self.lock:
            if self.child is not child: raise RuntimeError('PREVIEW_TRACKING_MISMATCH')
            folder=self._folder
            self.child=None; self._folder=None; self._record=None
            record['cleanup_confirmed']=True
            timer=self._timer; self._timer=None
        if timer is not None:timer.cancel()
        try:
            folder.cleanup()
        except Exception as error:
            record['cleanup_errors'].append(error_details(error))

    def _reap(self,child,record):
        self._try_stop(child,record)
        try:
            stdout,stderr=child.communicate(timeout=5)
            if child.poll() is None: raise RuntimeError('PREVIEW_EXIT_NOT_CONFIRMED')
        except Exception as error:
            record['cleanup_errors'].append(error_details(error))
            return False,'',''
        self._release(child,record)
        return True,stdout,stderr

    def execute_pinned(self,evidence,pin):
        from .controlled_models import verify_pin
        verify_pin(pin)
        return self(evidence,version_pin=pin)

    def prepare_pin(self,pin):
        from .candidate_runtime_policy import configured_policy,WdlRuntimePolicy,require
        if not any('training' in v['content'] for v in pin['tasks'].values()):return pin
        policy=self.candidate_policy or configured_policy()
        require(type(policy) is WdlRuntimePolicy,'TRAINING_CANDIDATE_EXECUTION_NOT_QUALIFIED')
        self._policy_namespace(policy)
        return policy.prepare_pin(pin)

    def _policy_namespace(self,policy):
        policy.namespace(self.root)

    def _pinned_startup(self,pin):
        if any('training' in v['content'] for v in pin['tasks'].values()):
            from .candidate_runtime_policy import configured_policy,WdlRuntimePolicy,require
            policy=self.candidate_policy or configured_policy()
            require(type(policy) is WdlRuntimePolicy,'TRAINING_CANDIDATE_EXECUTION_NOT_QUALIFIED')
            self._policy_namespace(policy)
            policy.startup(pin,worker=False)

    def _arm_prepared_timer(self,prepared):
        timer=self._timer_factory(max(0,prepared['deadline']-self._monotonic()),
            lambda:self._expire_prepared(prepared))
        timer.daemon=True
        with self.lock:
            if self._prepared is not prepared or prepared['state'] not in ('preparing','ready','executing'):
                timer.cancel();return
            self._timer=timer
        timer.start()

    def _expire_prepared(self,prepared):
        """An active caller owns the pipes; an idle READY timer may reap them."""
        with self.lock:
            if self._prepared is not prepared or prepared['state'] not in ('preparing','ready','executing'):return
            early=self._monotonic()<prepared['deadline']
            if not early:
                prepared['state']='expired'
                record=prepared['record'];record['failure']='PREVIEW_TIMEOUT'
                record['original_error']=error_details(subprocess.TimeoutExpired('prepared preview',120))
                child=self.child;active=self._active
                if child is not None and not active:self._active=True
        if early:
            self._arm_prepared_timer(prepared);return
        if child is None:return
        if active:
            self._try_stop(child,record);return
        try:self._reap(child,record)
        finally:
            record['elapsed_seconds']=self._monotonic()-prepared['started']
            with self.lock:self._active=False

    def _check_prepared_live(self,prepared):
        # The caller already owns _active; this check never collects pipes.
        with self.lock:
            if self._closed:raise RuntimeError('PREVIEW_RUNTIME_CLOSED')
            if self._prepared is not prepared:raise RuntimeError('PREVIEW_BINDING_MISMATCH')
            if prepared['state']=='expired' or self._monotonic()>=prepared['deadline']:
                raise subprocess.TimeoutExpired('prepared preview',120)
            if prepared['state']=='discarded':raise RuntimeError('PREVIEW_PREPARATION_DISCARDED')

    def _prepared_failure(self,prepared,error):
        record=prepared['record']
        failure=('PREVIEW_TIMEOUT' if isinstance(error,subprocess.TimeoutExpired) else str(error)
            if str(error) in ('PREVIEW_CHILD_FAILED','PREVIEW_BINDING_MISMATCH','PREVIEW_RUNTIME_CLOSED',
                'PREVIEW_PREPARATION_DISCARDED','PREVIEW_READY_INVALID') else 'PREVIEW_EXECUTION_FAILED')
        record.update(original_error=error_details(error),failure=failure)
        with self.lock:
            if prepared['state'] not in ('expired','discarded'):prepared['state']='failed'
            timer=self._timer;self._timer=None
            child=self.child
        if timer is not None:timer.cancel()
        if child is not None:
            confirmed,_,stderr=self._reap(child,record)
            record['worker_diagnostic']=stderr[-16000:]
        else:
            confirmed=True
            with self.lock:
                folder=self._folder;self._folder=None;self._record=None
            if folder is not None:
                try:folder.cleanup()
                except Exception as cleanup_error:record['cleanup_errors'].append(error_details(cleanup_error))
            record['cleanup_confirmed']=True
        code=failure if confirmed else 'PREVIEW_CLEANUP_UNCONFIRMED'
        return PreviewProcessError(code,error,record['cleanup_errors'])

    def prepare(self,pin,*,started=None):
        """Load one pinned runtime without accepting prediction input or reading stdout."""
        entered=self._monotonic()
        if started is None:started=entered
        if type(started) not in (int,float) or not math.isfinite(started) or not 0<=started<=entered:
            raise ValueError('PREVIEW_PREPARE_CLOCK_INVALID')
        record={'mode':'prepared','limit_seconds':120,'cleanup_errors':[],'cleanup_confirmed':False}
        prepared={'state':'preparing','started':started,'deadline':started+120,'record':record,
            'nonce':secrets.token_hex(32)}
        with self.lock:
            if self.child is not None or self._active:
                raise RuntimeError('PREVIEW_PROCESS_BUSY' if self._active else
                    'PREVIEW_PREPARED_RUNTIME_HELD' if self._prepared and self._prepared['state']=='ready' else 'PREVIEW_CLEANUP_UNCONFIRMED')
            if self._closed:raise RuntimeError('PREVIEW_RUNTIME_CLOSED')
            self._active=True;self._prepared=prepared;self._record=record
            self.records.append(record)
        owns_reader=True
        try:
            self._arm_prepared_timer(prepared)
            from .controlled_models import verify_pin
            pinned=deepcopy(pin);verify_pin(pinned);prepared['pin']=pinned
            self._pinned_startup(pinned)  # Same authorization, before directory or child.
            self._check_prepared_live(prepared)
            directory=self.root/'.runtime/fr3-development-preview/jobs';directory.mkdir(parents=True,exist_ok=True)
            env=os.environ.copy()
            env.update({name:'1' for name in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS')})
            env['PYTHONPATH']=self._worker_paths(pinned)
            for name in ('FOOTBALL_DATA_API_KEY','ODDSPAPI_API_KEY','FYP_ADMIN_PASSWORD_HASH'):env.pop(name,None)
            self._folder=tempfile.TemporaryDirectory(prefix='preview-',dir=directory)
            target=Path(self._folder.name).resolve()
            if target.parent!=directory.resolve():raise ValueError('INVALID_JOB_DIRECTORY')
            path=target/'input.json'
            path.write_text(json.dumps({'schema_version':'preview-prepare-v1','nonce':prepared['nonce'],
                'version_pin':pinned},allow_nan=False),encoding='utf-8')
            with self.lock:
                if self._closed:raise RuntimeError('PREVIEW_RUNTIME_CLOSED')
                if prepared['state']=='discarded':raise RuntimeError('PREVIEW_PREPARATION_DISCARDED')
                if prepared['state']=='expired' or self._monotonic()>=prepared['deadline']:
                    raise subprocess.TimeoutExpired('prepared preview',120)
                self.child=subprocess.Popen([str(self.python_executable),'-B','-m',
                    'fyp_replay_api.preview_worker',str(path)],cwd=self.root,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,text=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                child=self.child
                record['launcher_pid']=child.pid
            ready_path=target/'ready.json'
            while True:
                self._check_prepared_live(prepared)
                if child.poll() is not None:raise RuntimeError('PREVIEW_CHILD_FAILED')
                if ready_path.exists():
                    with ready_path.open('rb') as source:raw=source.read(1_000_001)
                    if len(raw)>1_000_000:raise RuntimeError('PREVIEW_READY_INVALID')
                    try:ready=_protocol_json(raw)
                    except (ValueError,UnicodeError):raise RuntimeError('PREVIEW_READY_INVALID') from None
                    if (not isinstance(ready,dict) or set(ready)!={'schema_version','nonce','version_pin_sha256','loading','child_pid'}
                        or ready['schema_version']!='preview-ready-v1' or ready['nonce']!=prepared['nonce']
                        or ready['version_pin_sha256']!=pinned['pin_sha256'] or type(ready['loading'])is not dict
                        or type(ready['child_pid'])is not int or ready['child_pid']<=0):raise RuntimeError('PREVIEW_READY_INVALID')
                    artifacts=ready['loading'].get('artifacts')
                    if (type(artifacts)is not dict or set(artifacts)!={'wdl','ou','goals'}
                        or any(type(artifacts[t])is not dict or artifacts[t].get('loaded')is not True
                            or not sha(artifacts[t].get('sha256'))
                            or artifacts[t]['sha256']!=pinned['tasks'][t]['content']['binding']['pipelines'][0]['artifact']['sha256']
                            for t in ('wdl','ou','goals'))):raise RuntimeError('PREVIEW_READY_INVALID')
                    self._check_prepared_live(prepared)
                    with self.lock:
                        if self._closed:raise RuntimeError('PREVIEW_RUNTIME_CLOSED')
                        if prepared['state']=='expired' or self._monotonic()>=prepared['deadline']:
                            raise subprocess.TimeoutExpired('prepared preview',120)
                        if prepared['state']!='preparing':raise RuntimeError('PREVIEW_PREPARATION_DISCARDED')
                        prepared['ready_metadata']=ready;prepared['state']='ready'
                        record.update(ready=True,version_pin_sha256=ready['version_pin_sha256'],
                            child_pid=ready['child_pid'],loading=deepcopy(ready['loading']))
                        # Publish READY and transfer pipe ownership atomically.
                        # An expiry after this point must reap the idle child;
                        # the prepare caller must not clear a timer's ownership.
                        self._active=False;owns_reader=False
                    break
                time.sleep(min(0.01,max(0,prepared['deadline']-self._monotonic())))
        except Exception as error:
            raise self._prepared_failure(prepared,error) from error
        finally:
            record['elapsed_seconds']=self._monotonic()-started
            if owns_reader:
                with self.lock:self._active=False
        return self.prepared_status

    def discard_prepared(self):
        with self.lock:
            prepared=self._prepared
            if prepared is None or self._record is not prepared['record']:return self.child is None and not self._active
            if prepared['state']!='expired':prepared['state']='discarded'
            timer=self._timer;self._timer=None
            child=self.child;active=self._active;record=prepared['record']
            if child is not None and not active:self._active=True
        if timer is not None:timer.cancel()
        if child is None:return not active
        if active:
            self._try_stop(child,record);return False
        try:return self._reap(child,record)[0]
        finally:
            record['elapsed_seconds']=self._monotonic()-prepared['started']
            with self.lock:self._active=False

    def cancel_prepared(self):
        return self.discard_prepared()

    def execute_prepared(self,evidence,pin,job_revision):
        with self.lock:
            if self._closed:raise RuntimeError('PREVIEW_RUNTIME_CLOSED')
            if self._active:raise RuntimeError('PREVIEW_PROCESS_BUSY')
            prepared=self._prepared
            if prepared is None or prepared['state']!='ready' or self.child is None:
                raise RuntimeError('PREVIEW_CLEANUP_UNCONFIRMED' if self.child is not None else 'PREVIEW_NOT_READY')
            self._active=True;prepared['state']='executing'
            child=self.child;record=prepared['record']
        try:
            self._check_prepared_live(prepared)
            from .controlled_models import verify_pin,pin_result_association
            pinned=deepcopy(pin);verify_pin(pinned)
            if pinned!=prepared['pin']:raise RuntimeError('PREVIEW_BINDING_MISMATCH')
            self._pinned_startup(pinned)  # Recheck authorization at GO, never cold fallback.
            from .execution_processing import execution_binding, execution_input
            data=execution_input(evidence)
            body={'input':data,'input_sha256':digest(data),
                'input_revision':execution_binding(evidence),
                'job_revision':job_revision,'version_pin':pinned}
            if not sha(body['input_revision']) or not sha(job_revision):raise RuntimeError('PREVIEW_BINDING_MISMATCH')
            self._check_prepared_live(prepared)
            message=json.dumps({'schema_version':'preview-go-v1','nonce':prepared['nonce'],'request':body},allow_nan=False)+'\n'
            if len(message.encode('utf-8'))>1_000_000:raise RuntimeError('PREVIEW_BINDING_MISMATCH')
            self._check_prepared_live(prepared)
            remaining=prepared['deadline']-self._monotonic()
            if remaining<=0:raise subprocess.TimeoutExpired('prepared preview',120)
            stdout,stderr=child.communicate(input=message,timeout=remaining)
            if child.poll() is None:raise RuntimeError('PREVIEW_EXIT_NOT_CONFIRMED')
            self._check_prepared_live(prepared)
            self._release(child,record)
            if child.returncode or len(stdout)>1_000_000:
                record['worker_diagnostic']=stderr[-16000:]
                raise RuntimeError('PREVIEW_CHILD_FAILED')
            result=_protocol_json(stdout)
            if (any(result.get(k)!=body[k] for k in ('input_revision','input_sha256','job_revision'))
                or result.get('processing_capture',{}).get('input_sha256')!=body['input_sha256']
                or result.get('processing_capture',{}).get('input_binding_sha256')!=body['input_revision']
                or any(result.get(k)!=v for k,v in pin_result_association(pinned).items())
                or result.get('loading')!=prepared['ready_metadata']['loading']):raise RuntimeError('PREVIEW_BINDING_MISMATCH')
            record.update(thread_limit=1,input_revision=body['input_revision'],input_sha256=body['input_sha256'],
                job_revision=job_revision,loading=result['loading'],threadpools=result['threadpools'],fit_calls=result['fit_calls'],
                transforms={k:v.get('transforms') for k,v in result['tasks'].items()},
                output_validation={k:'passed' if v['status']=='computed' else 'unavailable' for k,v in result['tasks'].items()},
                task_states={k:v['status'] for k,v in result['tasks'].items()})
            # Reaping is necessary but not a successful result admission. The
            # same preparation deadline also covers parsing/binding validation.
            with self.lock:
                if self._closed:raise RuntimeError('PREVIEW_RUNTIME_CLOSED')
                accepted=self._monotonic()
                if prepared['state']=='expired' or accepted>=prepared['deadline']:
                    raise subprocess.TimeoutExpired('prepared preview',120)
                if prepared['state']!='executing':raise RuntimeError('PREVIEW_PREPARATION_DISCARDED')
                prepared['state']='consumed'
                record['result_accepted_monotonic']=accepted
            return result
        except Exception as error:
            raise self._prepared_failure(prepared,error) from error
        finally:
            record['elapsed_seconds']=self._monotonic()-prepared['started']
            with self.lock:self._active=False

    def __call__(self,evidence,*,version_pin=None):
        with self.lock:
            if self._prepared is not None:
                raise RuntimeError('PREVIEW_PREPARED_RUNTIME_HELD')
            if self.child is not None or self._active:
                raise RuntimeError('PREVIEW_PROCESS_BUSY' if self._active else 'PREVIEW_CLEANUP_UNCONFIRMED')
            if self._closed: raise RuntimeError('PREVIEW_RUNTIME_CLOSED')
            self._active=True
        record={'limit_seconds':120,'cleanup_errors':[],'cleanup_confirmed':False}
        self.records.append(record)
        started=time.monotonic()
        try:
            return self._run(evidence,record,started,version_pin=version_pin)
        except Exception as error:
            record.update(original_error=error_details(error),failure='PREVIEW_TIMEOUT' if isinstance(error,subprocess.TimeoutExpired)
                else str(error) if str(error) in ('PREVIEW_CHILD_FAILED','PREVIEW_BINDING_MISMATCH','PREVIEW_RUNTIME_CLOSED') else 'PREVIEW_EXECUTION_FAILED')
            with self.lock: child=self.child
            if child is not None:
                confirmed,_,stderr=self._reap(child,record)
                record['worker_diagnostic']=stderr[-16000:]
            else:
                confirmed=True
                if self._folder is not None:
                    folder=self._folder; self._folder=None
                    try: folder.cleanup()
                    except Exception as cleanup_error: record['cleanup_errors'].append(error_details(cleanup_error))
                record['cleanup_confirmed']=True
            code=record['failure'] if confirmed else 'PREVIEW_CLEANUP_UNCONFIRMED'
            raise PreviewProcessError(code,error,record['cleanup_errors']) from error
        finally:
            record['elapsed_seconds']=time.monotonic()-started
            with self.lock: self._active=False

    def _run(self,evidence,record,started,*,version_pin=None):
        if version_pin is not None and any('training' in v['content'] for v in version_pin['tasks'].values()):
            from .candidate_runtime_policy import configured_policy,WdlRuntimePolicy,require
            policy=self.candidate_policy or configured_policy()
            require(type(policy) is WdlRuntimePolicy,'TRAINING_CANDIDATE_EXECUTION_NOT_QUALIFIED')
            self._policy_namespace(policy)
            policy.startup(version_pin,worker=False)  # Before request directory or worker creation.
        from .execution_processing import execution_binding, execution_input
        data=execution_input(evidence)
        body={'input':data,'input_sha256':digest(data),'input_revision':execution_binding(evidence)}
        if version_pin is not None: body['version_pin']=version_pin
        directory=self.root/'.runtime/fr3-development-preview/jobs'; directory.mkdir(parents=True,exist_ok=True)
        env=os.environ.copy()
        env.update({name:'1' for name in ('OMP_NUM_THREADS','OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','NUMEXPR_NUM_THREADS')})
        env['PYTHONPATH']=self._worker_paths(version_pin)
        for name in ('FOOTBALL_DATA_API_KEY','ODDSPAPI_API_KEY','FYP_ADMIN_PASSWORD_HASH'): env.pop(name,None)
        self._folder=tempfile.TemporaryDirectory(prefix='preview-',dir=directory)
        target=Path(self._folder.name).resolve()
        if target.parent != directory.resolve(): raise ValueError('INVALID_JOB_DIRECTORY')
        path=target/'input.json'; path.write_text(json.dumps(body,allow_nan=False),encoding='utf-8')
        with self.lock:
            if self._closed: raise RuntimeError('PREVIEW_RUNTIME_CLOSED')
            self.child=subprocess.Popen([str(self.python_executable),'-B','-m',
                'fyp_replay_api.preview_worker',str(path)],cwd=self.root,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,
                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            child=self.child; self._record=record
        stdout,stderr=child.communicate(timeout=120)
        if child.poll() is None: raise RuntimeError('PREVIEW_EXIT_NOT_CONFIRMED')
        self._release(child,record)
        if child.returncode or len(stdout)>1_000_000:
            record['worker_diagnostic']=stderr[-16000:]
            raise RuntimeError('PREVIEW_CHILD_FAILED')
        result=json.loads(stdout)
        if result['input_revision']!=body['input_revision']: raise RuntimeError('PREVIEW_BINDING_MISMATCH')
        if version_pin is not None:
            from .controlled_models import pin_result_association
            if any(result.get(k)!=v for k,v in pin_result_association(version_pin).items()):raise RuntimeError('PREVIEW_BINDING_MISMATCH')
        record.update({'elapsed_seconds':time.monotonic()-started,
                'thread_limit':1,'input_revision':body['input_revision'],'loading':result['loading'],
                'threadpools':result['threadpools'],'fit_calls':result['fit_calls'],
                'transforms':{k:v.get('transforms') for k,v in result['tasks'].items()},
                'output_validation':{k:'passed' if v['status']=='computed' else 'unavailable' for k,v in result['tasks'].items()},
                'task_states':{k:v['status'] for k,v in result['tasks'].items()}})
        return result
