"""Bounded WDL job management. No operational store is configured by default."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime,timezone
import json
import os
from pathlib import Path
from threading import RLock
import time
from uuid import UUID,uuid4
from .controlled_models import ActivationStore,canonical,digest,instant
from .wdl_training_contract import TrainingError,FILES,capture_plan,LIMIT_SECONDS
from .wdl_training_adapter import verify_outputs

MAX_JOBS=16
STATES=('queued','running','succeeded','failed','interrupted')
METADATA_WAIT_SECONDS=2.0
METADATA_RETRY_SECONDS=.01


def uuid(value):
    try:return str(UUID(value))==value
    except (ValueError,TypeError,AttributeError):return False


class TrainingStore:
    def __init__(self,directory):self.directory=Path(directory).absolute();self.file=ActivationStore(self.directory/'wdl-jobs.json')
    def read(self):
        try:
            self.file._safe()
            if not self.file.path.exists():return []
            with self.file.path.open('rb') as f:raw=f.read(2_000_001)
            if len(raw)>2_000_000:raise ValueError()
            d=json.loads(raw);jobs=d['jobs']
            if d['schema_version']!='wdl-training-jobs-v1' or not isinstance(jobs,list) or len(jobs)>MAX_JOBS or digest(jobs)!=d['revision']:raise ValueError()
            seen=set()
            for j in jobs:
                if (not isinstance(j,dict) or not uuid(j['job_id']) or j['job_id'] in seen or not uuid(j['request_id'])
                    or j['state'] not in STATES or type(j['cleanup_confirmed']) is not bool
                    or digest(j['plan'])!=j['plan_sha256'] or not instant(j['created_at_utc'])):raise ValueError()
                seen.add(j['job_id'])
            return jobs
        except (OSError,ValueError,TypeError,KeyError):raise TrainingError('TRAINING_STORE_UNAVAILABLE',503) from None
    def mutate(self,operation,*,wait=False):
        deadline=time.monotonic()+METADATA_WAIT_SECONDS
        lock=self.file.path.with_name(self.file.path.name+'.lock')
        while True:
            acquired=self.file._lock.acquire(blocking=False);fd=None
            try:
                if acquired:
                    self.file._safe()
                    try:fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
                    except FileExistsError:pass
                    if fd is not None:
                        jobs=self.read();previous=digest(jobs);value=operation(jobs);revision=digest(jobs)
                        # Retry only lock acquisition, never a mutation/read/write failure.
                        if revision!=previous:self.file._write(dict(schema_version='wdl-training-jobs-v1',revision=revision,jobs=jobs))
                        return deepcopy(value)
            except TrainingError:raise
            except Exception:raise TrainingError('TRAINING_PERSISTENCE_FAILED',503) from None
            finally:
                if fd is not None:
                    os.close(fd)
                    try:lock.unlink()
                    except OSError:pass
                if acquired:self.file._lock.release()
            if not wait:raise TrainingError('TRAINING_BUSY')
            remaining=deadline-time.monotonic()
            if remaining<=0:raise TrainingError('TRAINING_METADATA_BUSY',503)
            # Hold neither store lock while waiting; keep the same lock order.
            time.sleep(min(METADATA_RETRY_SECONDS,remaining))
    def create(self,job,*,admit=None,prepare=None):
        def change(jobs):
            previous=next((j for j in jobs if j['request_id']==job['request_id']),None)
            if previous:
                if (previous['plan']['task']!=job['plan']['task'] or previous['plan_sha256']!=job['plan_sha256'] or any(previous['plan'][k]!=job['plan'][k]
                    for k in ('plan_id','dataset_snapshot_id','configuration_id'))):raise TrainingError('TRAINING_REQUEST_CONFLICT')
                return dict(reused=True,job=previous)
            if len(jobs)>=MAX_JOBS:raise TrainingError('TRAINING_HISTORY_LIMIT')
            if admit:admit()
            if any(j['state'] in ('queued','running') or not j['cleanup_confirmed'] for j in jobs):raise TrainingError('TRAINING_CLEANUP_UNCONFIRMED')
            if prepare:prepare()
            jobs.append(deepcopy(job));return dict(reused=False,job=job)
        return self.mutate(change)
    def update(self,job_id,**values):
        if set(values)-{'state','reason_code','stage','cleanup_confirmed','started_at_utc','completed_at_utc','duration_seconds',
            'termination_requested_at_utc','counts','outputs'}:raise TrainingError('TRAINING_RECORD_IMMUTABLE')
        def change(jobs):
            j=next(j for j in jobs if j['job_id']==job_id)
            if j['state'] in ('succeeded','failed') and j['cleanup_confirmed']:raise TrainingError('TRAINING_RECORD_IMMUTABLE')
            j.update(deepcopy(values));return j
        return self.mutate(change,wait=True)
    def stage(self,job_id):
        if not uuid(job_id):raise TrainingError('TRAINING_JOB_UNKNOWN',404)
        p=self.directory/'staging'/job_id
        for node in (p,p.parent,self.directory):
            if node.exists() and (node.is_symlink() or getattr(node.lstat(),'st_file_attributes',0)&0x400):raise TrainingError('TRAINING_STORE_UNAVAILABLE',503)
        return p


class TrainingService:
    task='wdl'
    files=FILES
    def __init__(self,plans,*,enabled=False,execution_authorized=False,store=None,runner_factory=None,clock=None,monotonic=time.monotonic):
        if type(enabled) is not bool or type(execution_authorized) is not bool:raise ValueError('INVALID_TRAINING_MODE')
        self.plans=plans;self.enabled=enabled;self.execution_authorized=execution_authorized;self.store=store;self.runner_factory=runner_factory
        self.clock=clock or (lambda:datetime.now(timezone.utc));self.monotonic=monotonic;self._lock=RLock()
        self._pool=None;self.active=None;self.runner=None;self.held={};self._owned=set();self._handler_job_id=None
    def plan(self):return self.plans()
    def guard(self):
        if not self.enabled:raise TrainingError('TRAINING_DISABLED')
        if not self.execution_authorized:raise TrainingError('TRAINING_EXECUTION_NOT_AUTHORIZED')
        if self.store is None:raise TrainingError('TRAINING_STORE_NOT_CONFIGURED',503)
        if self.runner_factory is None:raise TrainingError('TRAINING_RUNNER_UNAVAILABLE',503)
    def _view(self,old):
        j=deepcopy(self.held.get(old['job_id'],old))
        if j['state'] in ('queued','running') and j['job_id'] not in self._owned:
            j.update(state='interrupted',reason_code='TRAINING_PROCESS_INTERRUPTED_RESTART',cleanup_confirmed=False,
                completed_at_utc=None,duration_seconds=None,stage='unknown_after_restart')
        return j
    def _all_jobs(self):return [self._view(j) for j in reversed(self.store.read() if self.store else [])]
    def jobs(self):return [j for j in self._all_jobs() if j['plan']['task']==self.task]
    def _capture(self,plan):return capture_plan(plan)
    def _verify(self,spec,stage,job_id):return verify_outputs(spec,stage,job_id)
    def status(self):
        with self._lock:
            p=self.plan();blockers=p.blockers()
            if not self.enabled:blockers.append('TRAINING_DISABLED')
            if not self.execution_authorized:blockers.append('TRAINING_EXECUTION_NOT_AUTHORIZED')
            if self.store is None:blockers.append('TRAINING_STORE_NOT_CONFIGURED')
            if self.runner_factory is None:blockers.append('TRAINING_RUNNER_UNAVAILABLE')
            all_jobs=self._all_jobs();jobs=[j for j in all_jobs if j['plan']['task']==self.task]
            if any(j['reason_code']=='TRAINING_METADATA_BUSY' for j in jobs):blockers.append('TRAINING_METADATA_BUSY')
            if any(j['state'] in ('queued','running') or not j['cleanup_confirmed'] for j in all_jobs):
                blockers.append('TRAINING_BUSY' if self.active and (self._handler_job_id==self.active['job_id'] or self.active['state'] in ('queued','running')) else 'TRAINING_CLEANUP_UNCONFIRMED')
            return dict(schema_version=self.task+'-controlled-training-v1',enabled=self.enabled,execution_authorized=self.execution_authorized,
                plan=deepcopy(p.spec),plan_sha256=p.fingerprint,blocking_reasons=sorted(set(blockers)),jobs=jobs,history_limit=MAX_JOBS,
                predictions_available=False,strict_snapshot_passed=False,publishable=False)
    def start(self,value,administrator):
        with self._lock:
            self.guard();p=self.plan()
            if p.spec['task']!=self.task:raise TrainingError('TRAINING_CONFIGURATION_UNSUPPORTED')
            if not uuid(value['request_id']):raise TrainingError('TRAINING_REQUEST_INVALID',400)
            current_identity=(p.spec['plan_id'],p.spec['dataset_snapshot_id'],p.spec['configuration_id'],p.fingerprint)
            request_identity=(value['plan_id'],value['dataset_snapshot_id'],value['configuration_id'],value['plan_sha256'])
            spec=deepcopy(p.spec);buffers={}
            # A stale/legacy retry may reuse its exact retained identity. The store
            # decides atomically; only a current identity can create new work.
            for k in ('plan_id','dataset_snapshot_id','configuration_id'):spec[k]=value[k]
            def admit():
                if request_identity!=current_identity:raise TrainingError('TRAINING_PLAN_CHANGED')
                if self.active is not None:raise TrainingError('TRAINING_BUSY' if self._handler_job_id==self.active['job_id'] or self.active['state'] in ('queued','running') else 'TRAINING_CLEANUP_UNCONFIRMED')
            def prepare():
                captured,inputs=self._capture(p)
                if digest(captured)!=digest(spec):raise TrainingError('TRAINING_PLAN_CHANGED')
                buffers.update(inputs)
            job=dict(job_id=str(uuid4()),request_id=value['request_id'],state='queued',reason_code=None,
                created_at_utc=self.clock().isoformat(),started_at_utc=None,completed_at_utc=None,duration_seconds=None,
                termination_requested_at_utc=None,cleanup_confirmed=False,stage='queued',progress_percent=None,
                administrator=administrator,plan=spec,plan_sha256=value['plan_sha256'],counts=deepcopy(spec['counts']),outputs=None)
            claim=self.store.create(job,admit=admit,prepare=prepare)
            if claim['reused']:return dict(accepted=True,reused=True,job=self._view(claim['job']))
            self.held[job['job_id']]=job;self._owned.add(job['job_id']);self.active=job;runner=None
            try:
                stage=self.store.stage(job['job_id']);stage.mkdir(parents=True,exist_ok=False)
                for key,name in self.files.items():(stage/name).write_bytes(buffers[key])
                runner=self.runner_factory();self.runner=runner
                if self._pool is None:self._pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix=self.task+'-training')
                self._handler_job_id=job['job_id']
                self._pool.submit(self._execute,job,stage,runner)
            except Exception:
                self._handler_job_id=None
                self._record(job,state='failed',reason_code='TRAINING_STAGING_FAILED',stage='failed',cleanup_confirmed=True,completed_at_utc=self.clock().isoformat())
                self._release(job,runner)
                raise TrainingError('TRAINING_STAGING_FAILED',503) from None
            return dict(accepted=True,reused=False,job=deepcopy(job))
    def _record(self,job,**values):
        try:
            persisted=self.store.update(job['job_id'],**values);job.update(persisted)
        except TrainingError as error:
            # Keep held failure visible; never claim that an uncommitted success is retained.
            busy=error.code=='TRAINING_METADATA_BUSY'
            job.update(state='failed',reason_code='TRAINING_METADATA_BUSY' if busy else 'TRAINING_PERSISTENCE_FAILED',
                stage='retention_busy' if busy else 'retention_failed',outputs=None)
            raise
    def _release(self,job,runner):
        if job['cleanup_confirmed'] and self._handler_job_id!=job['job_id'] and self.active is job and self.runner is runner:
            self.active=None;self.runner=None
    def _execute(self,job,stage,runner):
        # Runner ownership is pinned before submission, never looked up on entry.
        started=self.monotonic()
        try:
            with self._lock:
                if job['termination_requested_at_utc'] is not None and job['cleanup_confirmed']:
                    self._record(job,state='interrupted',reason_code='TRAINING_INTERRUPTED',stage='interrupted',completed_at_utc=self.clock().isoformat())
                    return
                self._record(job,state='running',started_at_utc=self.clock().isoformat(),stage='worker_running')
            result=runner(dict(job_id=job['job_id'],spec=deepcopy(job['plan']),stage=stage))
            outputs=self._verify(job['plan'],stage,job['job_id'])
            if result.get('outputs')!=outputs:raise TrainingError('TRAINING_OUTPUT_INVALID')
            confirmed=not getattr(runner,'cleanup_pending',False) and getattr(runner,'child',None) is None
            if not confirmed:raise TrainingError('TRAINING_CLEANUP_UNCONFIRMED')
            with self._lock:
                interrupted=job['termination_requested_at_utc'] is not None
                self._record(job,state='interrupted' if interrupted else 'succeeded',reason_code='TRAINING_INTERRUPTED' if interrupted else None,
                    stage='interrupted' if interrupted else 'completed',cleanup_confirmed=True,completed_at_utc=self.clock().isoformat(),
                    duration_seconds=max(0,self.monotonic()-started),counts=deepcopy(job['plan']['counts']),outputs=None if interrupted else outputs)
        except Exception as error:
            confirmed=not getattr(runner,'cleanup_pending',False) and getattr(runner,'child',None) is None
            code=error.code if isinstance(error,TrainingError) else 'TRAINING_TIMEOUT' if 'TIMEOUT' in str(error) else 'TRAINING_EXECUTION_FAILED'
            if not confirmed:code='TRAINING_CLEANUP_UNCONFIRMED'
            with self._lock:
                if isinstance(error,TrainingError) and error.code=='TRAINING_METADATA_BUSY':
                    # The acquisition budget is exhausted. Do not start a second
                    # wait budget or report an uncommitted completion as success.
                    job['cleanup_confirmed']=confirmed
                    if not confirmed:job['reason_code']='TRAINING_CLEANUP_UNCONFIRMED'
                else:
                    try:self._record(job,state='interrupted' if job['termination_requested_at_utc'] else 'failed',reason_code=code,stage='failed',
                        cleanup_confirmed=confirmed,completed_at_utc=self.clock().isoformat() if confirmed else None,
                        duration_seconds=max(0,self.monotonic()-started),outputs=None)
                    except TrainingError:job['cleanup_confirmed']=confirmed
        finally:
            with self._lock:
                if self._handler_job_id==job['job_id']:self._handler_job_id=None
                self._release(job,runner)
    def interrupt(self,job_id):
        with self._lock:
            self.guard()
            if not self.active or self.active['job_id']!=job_id:raise TrainingError('TRAINING_JOB_NOT_HELD')
            job=self.active;runner=self.runner
            if job['termination_requested_at_utc'] is None:self._record(job,termination_requested_at_utc=self.clock().isoformat())
            confirmed=runner.close() if runner else False
            if confirmed:
                self._interrupted_cleanup(job,runner)
            return dict(termination_requested=True,cleanup_confirmed=confirmed,job=deepcopy(job))
    def _interrupted_cleanup(self,job,runner):
        if self._handler_job_id==job['job_id']:
            # The child is clean; its parent is not settled. Retain queued/running
            # admission blocking in the shared store as well as local ownership.
            self._record(job,cleanup_confirmed=True,stage='parent_settling_after_interrupt')
        else:
            self._record(job,state='interrupted',reason_code='TRAINING_INTERRUPTED',stage='interrupted',cleanup_confirmed=True,completed_at_utc=self.clock().isoformat())
        self._release(job,runner)
    def close(self):
        with self._lock:
            if self.active and self.runner:
                job=self.active;runner=self.runner
                when=self.clock().isoformat()
                try:
                    if job['termination_requested_at_utc'] is None:self._record(job,termination_requested_at_utc=when)
                except TrainingError:job['termination_requested_at_utc']=when
                # A retention failure must never skip stopping/reaping our own worker.
                if runner.close():
                    try:
                        self._interrupted_cleanup(job,runner)
                    except TrainingError:job['cleanup_confirmed']=True
                    self._release(job,runner)
        # A queued handler must run its interrupted finalization, not be dropped.
        if self._pool:self._pool.shutdown(wait=True)


def configured_training_service(plan,directory,root,*,enabled=False,execution_authorized=False):
    """Explicit server composition only; no env switch, launcher or storage initialization."""
    factory=None
    if enabled and execution_authorized:
        from .wdl_training_process import TrainingProcess
        factory=lambda:TrainingProcess(root,enabled=True,authorized=True)
    return TrainingService(lambda:plan,enabled=enabled,execution_authorized=execution_authorized,
        store=TrainingStore(directory) if directory is not None else None,runner_factory=factory)
