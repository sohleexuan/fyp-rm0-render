"""Selected-match, local development previews. No ordinary prediction dispatch.

Only an authenticated explicit refresh acquires provider data. Preview execution
is injected, bounded and asynchronous; public requests never select model paths.
"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import timedelta
import json
import math
from pathlib import Path
from threading import RLock
import time
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from .admin_auth import require_admin
from .provider_input import digest
from .execution_processing import public_task,project_execution_processing
from .refresh_status import empty_counts, public_attempt, safe_reason, unavailable_status
from .current_validation import empty_status
from .controlled_models import VersionError, verify_pin
from .upcoming import (UpcomingFixture, UpcomingResponse, ProviderFailure, check_match_conditions,
                       project, schedule_allows_preparation, timestamp)


def fixture_identity(fixture):
    return (fixture.provider_match_id, fixture.season_id, fixture.season_start_date.isoformat(),
        fixture.season_end_date.isoformat(), fixture.home_team.provider_id, fixture.away_team.provider_id,
        fixture.home_team.canonical_team_id, fixture.away_team.canonical_team_id)


def fixture_revision(fixture):
    return digest([fixture_identity(fixture), fixture.status, fixture.provider_utc_date.isoformat() if fixture.provider_utc_date else None,
                   fixture.provider_updated_at_utc.isoformat() if fixture.provider_updated_at_utc else None])


class ObservedSchedule:
    """The actual captured season list, including its real acquisition time."""
    def __init__(self, results, anchor, clock):
        self.results, self.anchor, self.clock, self.aliases = results, anchor, clock, results.aliases

    def fixtures(self, query=''):
        view = self.results.read_cached(self.anchor)
        now = self.clock(); start = now.date(); end = start + timedelta(days=14)
        items, warnings = project(view.payload, self.aliases) if view.payload else ([], [])
        selected = []
        for item in items:
            when = item.provider_utc_date
            if when is not None and not start <= when.date() < end: continue
            if item.status == 'TIMED' and when is not None and when <= now: continue
            if query.strip().casefold() not in (item.home_team.name + ' ' + item.away_team.name).casefold(): continue
            selected.append(UpcomingFixture(**item.model_dump(), condition_checks=check_match_conditions(item, now)))
        selected.sort(key=lambda f: (f.provider_utc_date or now, f.provider_match_id))
        fetched = view.summary.fetched_at_utc
        state = 'unavailable' if view.payload is None else 'stale' if view.summary.state != 'available' else 'available' if selected else 'empty'
        return UpcomingResponse(state=state, issue=view.summary.issue if state in ('stale','unavailable') else None,
            retrieved_at_utc=fetched, checked_at_utc=now, next_refresh_at_utc=(fetched + timedelta(seconds=300)) if fetched else now,
            window_start_date=start, window_end_date_exclusive=end, cached=True, warnings=warnings, items=selected)

    cached_fixtures = fixtures


class PreviewService:
    def __init__(self, schedule, reader, *, enabled=False, runner=None, monotonic=time.monotonic,
                 max_runs=2, model_control=None, strict_preflight=None, per_fixture_limit=False):
        self.schedule, self.reader, self.clock = schedule, reader, schedule.clock
        self.enabled, self.runner, self.monotonic = enabled, runner, monotonic
        self.model_control = model_control
        self.strict_preflight = strict_preflight
        self.history_service = None
        self.anchor = getattr(schedule, 'anchor', None)
        self.season_identity = ((self.anchor.season_id, self.anchor.season_start_date, self.anchor.season_end_date)
                                if self.anchor is not None else None)
        self.identities = {f.provider_match_id:fixture_identity(f) for f in schedule.cached_fixtures().items}
        self._lock, self._pool = RLock(), ThreadPoolExecutor(max_workers=1, thread_name_prefix='development-preview')
        self.generation, self.runs, self.max_runs = 0, 0, max_runs
        self.fixture_runs = {} if per_fixture_limit else None
        self.refreshing, self.last_attempt, self.last_refresh = False, None, None
        self.running_refresh = None
        # Completed jobs survive selecting another match.
        self.jobs, self.executions, self.active = {}, {}, None
        # A preparation belongs to one existing run position, never to a user or
        # HTTP retry. Failed/expired preparations cannot silently become cold runs.
        self._preparations, self._preparing = {}, None

    def close(self):
        if hasattr(self.runner, 'close'): self.runner.close()
        self._pool.shutdown(wait=True, cancel_futures=True)

    def run_limit_reached(self, match_id):
        counts = getattr(self, 'fixture_runs', None)
        return (counts.get(match_id, 0) if counts is not None else self.runs) >= self.max_runs

    def base(self, match_id, state, reason=None):
        return dict(schema_version='development-preview-v1', mode='development_preview',
            provider_match_id=match_id, selection_scope='supported_season_window', state=state, reason_code=reason,
            predictions_available=False, publishable=False, strict_snapshot_passed=False,
            checked_at_utc=self.clock().isoformat(), tasks=None)

    def resolve(self, match_id):
        """Server cache/window only; never infer fixtures from client fields."""
        try:listing = self.schedule.cached_fixtures()
        except ProviderFailure as error:return None,None,error.code
        except (ValueError,KeyError,TypeError):return None,None,'SCHEDULE_INVALID'
        fixture = next((f for f in listing.items if f.provider_match_id == match_id), None)
        if fixture is None: return None, listing, 'FIXTURE_NOT_UPCOMING'
        if self.season_identity is not None and (
                (fixture.season_id, fixture.season_start_date, fixture.season_end_date) != self.season_identity):
            return None, listing, 'UNSUPPORTED_SEASON'
        identity=fixture_identity(fixture)
        if self.identities.get(match_id,identity)!=identity: return None, listing, 'FIXTURE_IDENTITY_CHANGED'
        self.identities.setdefault(match_id,identity)
        return fixture, listing, None

    def preflight(self, match_id):
        if not self.enabled: return None, None, 'DEVELOPMENT_MODE_DISABLED'
        fixture, listing, reason = self.resolve(match_id)
        if reason: return None, None, reason
        conditions=check_match_conditions(fixture,self.clock())
        if not conditions.all_passed:
            if self.strict_preflight is not None and conditions.match_status.status == 'blocked':
                return None, None, conditions.match_status.reason_code
            reason=next(c.reason_code for c in (conditions.kickoff,conditions.match_status,conditions.team_mapping) if c.status!='passed')
            return None, None, reason
        if not schedule_allows_preparation(listing, strict=self.strict_preflight is not None):
            return None, None, 'SCHEDULE_NOT_FRESH'
        if self.strict_preflight is not None:
            evidence, reason = self.strict_preflight(match_id, fixture)
            if reason:
                return None, None, reason
            declaration = getattr(evidence, 'declaration', None)
            if declaration is None or declaration.evidence_mode != 'prospective_unverified' or evidence.local_data is not None:
                return None, None, 'STRICT_INPUT_CHECKS_INCOMPLETE'
            revision = digest([self.generation, fixture_revision(fixture), declaration.feature_snapshot_sha256])
            return evidence, revision, None
        evidence = self.reader.read(fixture)
        local = evidence.local_data
        if evidence.declaration is None or local is None or local.provider_observed is None:
            return None, None, 'INPUT_EVIDENCE_MISSING'
        policy = local.provider_observed
        if policy.status != 'passed': return evidence, None, ','.join(policy.reasons)
        revision_parts = [self.generation, fixture_revision(fixture), policy.response_sha256,
            local.current_season.fetched_at_utc.isoformat(), policy.projection_sha256, policy.mapping_sha256,
            policy.configuration_sha256, evidence.declaration.snapshot.feature_names,
            evidence.declaration.snapshot.feature_values]
        if getattr(evidence, 'source_archive', None) is not None:
            revision_parts.append(digest(evidence.source_archive['captures']))
        revision = digest(revision_parts)
        return evidence, revision, None

    def status(self, match_id):
        with self._lock:
            if getattr(self,'_preparing',None) is not None: return self.base(match_id,'blocked','PREVIEW_BUSY')
            job = self.jobs.get(match_id)
            # A failed commit retains the original execution for a save retry.
            # Do not resolve a newer model or schedule another inference for it.
            if job and job['state'] in ('saving','save_failed'):
                return {**self.base(match_id,job['state'],job.get('reason')),
                    'input_revision':job['revision'],'fixture':job['fixture'],'execution_id':job['execution_id']}
            if self.refreshing: return self.base(match_id, 'blocked', 'INPUT_REFRESH_IN_PROGRESS')
            evidence, revision, reason = self.preflight(match_id)
            if reason:
                body = self.base(match_id, 'disabled' if not self.enabled else 'blocked', reason)
                if evidence: body['application_policy'] = evidence.local_data.provider_observed.model_dump(mode='json')
                return body
            job = self.jobs.get(match_id)
            pin = None
            control = getattr(self, 'model_control', None)
            if self.strict_preflight is not None and (control is None or not control.enabled):
                return self.base(match_id, 'blocked', 'CONTROLLED_EXECUTION_NOT_AUTHORIZED')
            # An existing running job owns its binding even if activation changes.
            if control is not None and control.enabled and not (job and job['state']=='running' and job['revision']==revision):
                try:
                    pin = control.resolve(evidence.declaration.snapshot.feature_names,evidence.declaration.configuration_version)
                    if not hasattr(self.runner, 'execute_pinned'): raise VersionError('PINNED_RUNNER_UNAVAILABLE')
                except VersionError as error: return self.base(match_id, 'blocked', error.code)
            held_pin=(job or {}).get('version_pin',{})
            held_base=held_pin.get('runtime_binding',{}).get('base_pin_sha256',held_pin.get('pin_sha256'))
            model_changed = pin is not None and (job is None or held_base != pin['pin_sha256'])
            if job is None or job['revision'] != revision or model_changed:
                if self.active is not None: return self.base(match_id, 'blocked', 'PREVIEW_BUSY')
                if getattr(self, 'fixture_runs', None) is not None and self.run_limit_reached(match_id):
                    return self.base(match_id, 'blocked', 'DEVELOPMENT_RUN_LIMIT')
                fixture=next(f for f in self.schedule.cached_fixtures().items if f.provider_match_id==match_id)
                return {**self.base(match_id, 'idle'), 'input_revision':revision, 'fixture':fixture.model_dump(mode='json')}
            body = {**self.base(match_id, job['state'], job.get('reason')), 'input_revision':revision, 'fixture':job['fixture'], 'execution_id':job['execution_id']}
            if job['state'] in ('complete','partial'):
                body.update(job['public'])
                body['processing_context']=deepcopy(job.get('processing_context'))
                body['save_receipt']=deepcopy(job['save_receipt'])
            return body

    def prepare(self, match_id):
        """Trusted host method only; no HTTP/status action loads a model.

        Admission failures open no child. Once runner preparation is attempted,
        this run position is permanently recorded, including failures. Preparing
        does not increment runs, create an execution, predict or save anything.
        """
        started=self.monotonic()
        with self._lock:
            slot=self.runs
            if slot in self._preparations: return self.base(match_id,'blocked','PREVIEW_PREPARE_USED')
            status=self.status(match_id)
            if status['state']!='idle': return status
            if self.run_limit_reached(match_id):return self.base(match_id,'blocked','DEVELOPMENT_RUN_LIMIT')
            if self.history_service is None or self.history_service.store is None:return self.base(match_id,'blocked','HISTORY_NOT_CONFIGURED')
            if self.active is not None or self._preparing is not None:return self.base(match_id,'blocked','PREVIEW_BUSY')
            if self.runner is None or not callable(getattr(self.runner,'prepare',None)) or not callable(getattr(self.runner,'execute_prepared',None)) or not callable(getattr(self.runner,'discard_prepared',None)):
                return self.base(match_id,'blocked','MODEL_RUNTIME_UNAVAILABLE')
            if getattr(self.runner,'cleanup_pending',False):return self.base(match_id,'blocked','PREVIEW_CLEANUP_UNCONFIRMED')
            evidence,revision,reason=self.preflight(match_id)
            if reason:return self.base(match_id,'blocked',reason)
            control=self.model_control
            if control is None or not control.enabled:return self.base(match_id,'blocked','CONTROLLED_EXECUTION_NOT_AUTHORIZED')
            try:
                pin=control.resolve(evidence.declaration.snapshot.feature_names,evidence.declaration.configuration_version)
                if pin is None:raise VersionError('CONTROLLED_EXECUTION_NOT_AUTHORIZED')
                if any('training' in v['content'] for v in pin['tasks'].values()):pin=self.runner.prepare_pin(pin)
            except ValueError as error:return self.base(match_id,'blocked',str(error))
            entry={'state':'loading','match_id':match_id,'revision':revision,'version_pin':deepcopy(pin)}
            self._preparations[slot]=entry;self._preparing=entry
        try:
            ready=self.runner.prepare(deepcopy(pin),started=started)
            if not ready.get('ready',ready.get('state')=='ready'):
                raise RuntimeError('PREVIEW_READY_UNAVAILABLE')
            with self._lock:
                entry.update(state='ready',ready=deepcopy(ready))
            return self.base(match_id,'ready')
        except Exception:
            with self._lock:entry.update(state='failed',reason='PREVIEW_PREPARE_FAILED')
            # The runner owns child tracking even when collection fails.
            try:entry['cleanup_confirmed']=self.runner.discard_prepared()
            except Exception:entry['cleanup_confirmed']=False
            return self.base(match_id,'blocked','PREVIEW_PREPARE_FAILED')
        finally:
            with self._lock:
                if self._preparing is entry:self._preparing=None

    def _abandon_unstarted(self, job):
        """Executor cancellation is a consumed attempt, not permission to retry."""
        with self._lock:
            job.update(state='failed',reason='PREVIEW_EXECUTION_FAILED')
        try:
            if job.get('prepared'):
                try:job['prepared_cleanup_confirmed']=self.runner.discard_prepared()
                except Exception:job['prepared_cleanup_confirmed']=False
        finally:
            with self._lock:
                if self.active is job:self.active=None

    def wait_for_scheduled(self, execution_id):
        with self._lock:
            future=self.executions.get(execution_id,{}).get('scheduled_future')
        if future is not None:future.result()

    def retry_scheduled(self, match_id, execution_id):
        with self._lock:
            job=self.jobs.get(match_id)
            if job and job['execution_id']==execution_id and job['state']=='failed' and self.active is not job:
                self.jobs.pop(match_id)

    def generate(self, match_id, *, scheduled_execution_id=None):
        discard=False
        try:
          with self._lock:
            entry=getattr(self,'_preparations',{}).get(getattr(self,'runs',0))
            status = self.status(match_id)
            if status['state'] not in ('idle',):
                if (entry and entry['state']=='ready' and entry['match_id']==match_id
                    and status['state'] in ('blocked','disabled')):
                    entry.update(state='failed',reason='PREVIEW_READY_UNAVAILABLE');discard=True
                return status
            if self.run_limit_reached(match_id): return self.base(match_id, 'blocked', 'DEVELOPMENT_RUN_LIMIT')
            if getattr(self,'_preparations',{}) and entry is None:
                return self.base(match_id,'blocked','PREVIEW_READY_UNAVAILABLE')
            if self.history_service is None or self.history_service.store is None:
                return self.base(match_id,'blocked','HISTORY_NOT_CONFIGURED')
            evidence, revision, reason = self.preflight(match_id)
            if reason: return self.base(match_id, 'blocked', reason)
            if self.runner is None: return self.base(match_id, 'blocked', 'MODEL_RUNTIME_UNAVAILABLE')
            if getattr(self.runner,'cleanup_pending',False): return self.base(match_id,'blocked','PREVIEW_CLEANUP_UNCONFIRMED')
            if self.active is not None: return self.base(match_id,'blocked','PREVIEW_BUSY')
            pin = None
            control = getattr(self, 'model_control', None)
            if control is not None and control.enabled:
                try: pin = control.resolve(evidence.declaration.snapshot.feature_names,evidence.declaration.configuration_version)
                except VersionError as error: return self.base(match_id, 'blocked', error.code)
            if self.strict_preflight is not None and pin is None:
                return self.base(match_id, 'blocked', 'CONTROLLED_EXECUTION_NOT_AUTHORIZED')
            if pin is not None and any('training' in v['content'] for v in pin['tasks'].values()):
                from .candidate_runtime_policy import RuntimePolicyError
                if not callable(getattr(self.runner,'prepare_pin',None)):return self.base(match_id,'blocked','MODEL_RUNTIME_UNAVAILABLE')
                try: pin=self.runner.prepare_pin(pin)
                except (RuntimePolicyError,VersionError) as error:return self.base(match_id,'blocked',str(error))
            if entry is not None:
                ready=getattr(self.runner,'prepared_status',{'ready':True})
                if (entry['state']!='ready' or not ready.get('ready') or entry['match_id']!=match_id
                    or entry['revision']!=revision or entry['version_pin']!=pin):
                    entry.update(state='failed',reason='PREVIEW_READY_MISMATCH');discard=True
                    return self.base(match_id,'blocked','PREVIEW_READY_MISMATCH')
            fixture, _, reason = self.resolve(match_id)
            if reason:
                return self.base(match_id, 'blocked', reason)
            admitted = self.clock()
            conditions = check_match_conditions(fixture, admitted)
            if not conditions.all_passed:
                reason = next(check.reason_code for check in (conditions.kickoff, conditions.match_status,
                                                               conditions.team_mapping) if check.status != 'passed')
                return self.base(match_id, 'blocked', reason)
            if self.strict_preflight is not None and revision != digest(
                    [self.generation, fixture_revision(fixture), evidence.declaration.feature_snapshot_sha256]):
                return self.base(match_id, 'blocked', 'FIXTURE_IDENTITY_CHANGED')
            self.runs += 1
            if getattr(self, 'fixture_runs', None) is not None:
                self.fixture_runs[match_id] = self.fixture_runs.get(match_id, 0) + 1
            job = {'revision':revision, 'state':'running', 'generation':self.generation, 'fixture':fixture.model_dump(mode='json'),'execution_id':scheduled_execution_id or str(uuid4())}
            if self.strict_preflight is not None:
                job['strict'] = True
                job['admitted_at_utc'] = admitted
            if pin is not None: job['version_pin'] = deepcopy(pin)
            if entry is not None:job['prepared']=True;entry['state']='consumed'
            self.jobs[match_id] = job; self.executions[job['execution_id']] = job; self.active = job
            try:future=self._pool.submit(self._execute, job, evidence)
            except Exception:
                job.update(state='failed',reason='PREVIEW_EXECUTION_FAILED')
                discard=bool(job.get('prepared'))
                if not discard and self.active is job:self.active=None
                return {**self.base(match_id,'failed',job['reason']),'execution_id':job['execution_id'],'input_revision':revision}
            if scheduled_execution_id is not None:job['scheduled_future']=future
            body={**self.base(match_id, 'running'), 'input_revision':revision, 'fixture':job['fixture'],'execution_id':job['execution_id']}
          future.add_done_callback(lambda completed:self._abandon_unstarted(job) if completed.cancelled() else None)
          return body
        finally:
            if discard:
                try:confirmed=self.runner.discard_prepared()
                except Exception:confirmed=False
                if 'job' in locals():
                    job['prepared_cleanup_confirmed']=confirmed
                    with self._lock:
                        if self.active is job:self.active=None

    def _execute(self, job, evidence):
        try:
            pin = job.get('version_pin')
            if job.get('prepared'):
                from .controlled_models import verify_execution_result
                verify_pin(pin)
                result=self.runner.execute_prepared(evidence,deepcopy(pin),job_revision=job['revision'])
                verify_execution_result(pin,result)
            elif pin is None: result = self.runner(evidence)
            else:
                from .controlled_models import verify_execution_result
                verify_pin(pin)
                result = self.runner.execute_pinned(evidence,deepcopy(pin))
                verify_execution_result(pin,result)
            completed = timestamp(result['completed_at_utc'])
            cutoff = evidence.declaration.snapshot.information_cutoff_utc
            kickoff = evidence.declaration.snapshot.fixture.kickoff_at_utc
            if not cutoff <= completed <= self.clock() < kickoff: raise ValueError()
            tasks = result['tasks']
            if set(tasks) != {'wdl','ou','goals'}: raise ValueError()
            count = sum(task['status']=='computed' for task in tasks.values())
            # Only the validated worker payload is exposed, never paths or raw
            # exception strings. The result remains a development preview.
            public_tasks = {}
            for task, value in tasks.items():
                public_tasks[task] = public_task(value,task)
            shot_names = ('home_shots_avg_5','away_shots_avg_5','home_shots_on_target_avg_5','away_shots_on_target_avg_5')
            public = {'tasks':public_tasks, 'completed_at_utc':result['completed_at_utc'],
                      'input_cutoff_utc':cutoff.isoformat(),
                      'missing_shot_features':sum(evidence.declaration.snapshot.feature_map[name] is None for name in shot_names)}
            if job.get('strict'):
                started = timestamp(result['started_at_utc'])
                if not cutoff <= job['admitted_at_utc'] <= started <= completed:
                    raise ValueError('STRICT_EXECUTION_TIME_INVALID')
                if count != len(tasks):
                    raise ValueError('STRICT_MODEL_OUTPUTS_INCOMPLETE')
                public.update(
                    execution_scope='local_strict_forecast', snapshot_checks_passed=True,
                    started_at_utc=result['started_at_utc'],
                    data_fetched_at_utc=evidence.declaration.snapshot.fixture.observation.first_observed_at.isoformat(),
                    feature_snapshot_sha256=evidence.declaration.feature_snapshot_sha256,
                )
            else:
                public.update(data_fetched_at_utc=evidence.local_data.current_season.fetched_at_utc.isoformat(),
                              application_policy=evidence.local_data.provider_observed.model_dump(mode='json'))
            processing=project_execution_processing(job,evidence,result,public)
            if job.get('strict') and (
                    not processing['input_binding_verified']
                    or any(task['state'] != 'recorded' for task in processing['tasks'].values())):
                raise ValueError('STRICT_MODEL_BINDING_UNVERIFIED')
            with self._lock:
                if job['generation'] != self.generation: return
                job.update(state='complete' if count==3 else 'partial' if count else 'failed',
                           public=public,processing_context=processing,reason=None if count else 'ALL_TASKS_UNAVAILABLE')
                if count:
                    from .development_history import build_document
                    job['save_document']=build_document(job,evidence,deepcopy(public),result,self.clock())
                    job.update(state='saving',reason=None)
            if count:
                try:
                    self.history_service.save(job['fixture']['provider_match_id'],job['execution_id'])
                    if job['state'] not in ('complete','partial'):raise ValueError('SAVE_RECEIPT_NOT_CONFIRMED')
                except Exception:
                    with self._lock:
                        job.update(state='save_failed',reason='PREVIEW_SAVE_FAILED')
        except Exception as error:
            with self._lock:
                code=str(error) if str(error) in ('PREVIEW_TIMEOUT','PREVIEW_CHILD_FAILED','PREVIEW_BINDING_MISMATCH',
                    'PREVIEW_CLEANUP_UNCONFIRMED','PREVIEW_PROCESS_BUSY','PREVIEW_RUNTIME_CLOSED',
                    'STRICT_EXECUTION_TIME_INVALID','STRICT_MODEL_OUTPUTS_INCOMPLETE',
                    'STRICT_MODEL_BINDING_UNVERIFIED','PINNED_EXECUTION_BINDING_MISMATCH') else 'PREVIEW_EXECUTION_FAILED'
                if job['generation'] == self.generation: job.update(state='failed', reason=code)
        finally:
            with self._lock:
                if self.active is job: self.active=None

    def confirm_saved(self,execution_id,receipt):
        """Only the existing history service's committed receipt completes a job."""
        with self._lock:
            job=self.executions.get(execution_id)
            if (job is not None and receipt.get('committed') is True and receipt.get('execution_id')==execution_id
                and receipt.get('schema_version')=='development-preview-save-v1'
                and receipt.get('provider_match_id')==job['fixture']['provider_match_id']
                and receipt.get('content_sha256')==digest(job['save_document'])):
                job.update(state=job['save_document']['preview']['state'],reason=None,save_receipt=deepcopy(receipt))

    def validation_warnings(self):
        with self._lock:
            if not self.enabled or self.anchor is None: return empty_status()
            if self.refreshing:
                body = empty_status(True)
                body['state'] = 'busy'
                return body
            return self.schedule.results.validation_warnings(self.anchor)

    def refresh_status(self):
        """Acquisition metadata and supported cached targets, without preflight."""
        with self._lock:
            if self.refreshing:
                body = deepcopy(self.running_refresh)
                body['provider_gets'] = getattr(self.schedule.results.client, 'request_count', None)
                return body
            body = unavailable_status()
            if not self.enabled or self.anchor is None: return body
            body.update(enabled=True, state='ready', reason_code=None,
                target_season=dict(season_id=self.anchor.season_id, season_label=self.anchor.season_label),
                provider_gets=getattr(self.schedule.results.client, 'request_count', None))
            try:
                listing = self.schedule.cached_fixtures()
                body['targets'] = [dict(provider_match_id=f.provider_match_id, season_id=f.season_id,
                    season_label=f.season_label, home_team=f.home_team.name, away_team=f.away_team.name)
                    for f in listing.items if (f.season_id, f.season_start_date, f.season_end_date) == self.season_identity
                    and fixture_identity(f) == self.identities.get(f.provider_match_id, fixture_identity(f))]
                body.update(self.schedule.results.acquisition_status(self.anchor))
            except Exception:
                body.update(state='unavailable', reason_code='REFRESH_UNAVAILABLE')
                return body
            if body['provider_gets'] is not None and body['provider_gets'] >= 2:
                body.update(state='limited', reason_code='DEVELOPMENT_GET_LIMIT')
            elif getattr(self.schedule.results.client, 'halted', False):
                body.update(state='unavailable', reason_code=safe_reason(getattr(self.schedule.results.client, '_halt_reason', None)))
            elif self.last_attempt is not None and self.monotonic() - self.last_attempt < 60:
                body.update(state='cooldown', reason_code='REFRESH_COOLDOWN',
                    retry_after_seconds=max(1, math.ceil(60 - (self.monotonic() - self.last_attempt))))
            # Honor the acquisition adapter's existing provider retry deadline.
            due = self.schedule.results.refresh_retry_at(self.anchor)
            last = body['last_attempt']
            if due and last and last['state'] == 'failed' and due > self.clock() and body['state'] in ('ready', 'cooldown'):
                body.update(state='cooldown', reason_code='REFRESH_COOLDOWN',
                    retry_after_seconds=max(body['retry_after_seconds'] or 0, math.ceil((due-self.clock()).total_seconds())))
            return body

    def refresh(self, match_id):
        with self._lock:
            if not self.enabled: return self.base(match_id, 'disabled', 'DEVELOPMENT_MODE_DISABLED')
            if self.anchor is None:
                return self.base(match_id, 'blocked', 'STRICT_ARCHIVE_REFRESH_UNAVAILABLE')
            if self.strict_preflight is not None and (self.active is not None or self._preparing is not None):
                return self.base(match_id, 'blocked', 'PREVIEW_BUSY')
            # Resolve reads the cache lock held during acquisition. Coalesce
            # before resolving, so duplicate actions and status remain prompt.
            if self.refreshing: return self.base(match_id, 'refreshing', 'REFRESH_ALREADY_RUNNING')
            fixture,_,reason=self.resolve(match_id)
            if reason: return self.base(match_id,'blocked',reason)
            if self.last_attempt is not None and self.monotonic() - self.last_attempt < 60:
                body={**self.last_refresh,'provider_match_id':match_id,'fixture':fixture.model_dump(mode='json'),'coalesced':True}
                # Acquisition failures apply to the season. A successful fetch's
                # selection-specific reason must not leak to another match.
                if body['state']=='refreshed' and body.get('reason_code') in ('FIXTURE_NOT_UPCOMING', 'FIXTURE_IDENTITY_CHANGED'):
                    body['reason_code']=None
                return body
            if getattr(self.schedule.results.client,'request_count',0)>=2:
                return self.base(match_id,'blocked','DEVELOPMENT_GET_LIMIT')
            if getattr(self.schedule.results.client,'halted',False):
                return self.base(match_id,'blocked',safe_reason(getattr(self.schedule.results.client,'_halt_reason',None)))
            # Honor the acquisition adapter's provider retry deadline, not its
            # successful-cache TTL (an explicit refresh is still allowed).
            due = self.schedule.results.refresh_retry_at(fixture)
            if due and due > self.clock():
                return self.base(match_id,'blocked','REFRESH_COOLDOWN')
            before = self.refresh_status()
            self.generation += 1; self.jobs.clear()
            self.refreshing = True; self.last_attempt = self.monotonic()
            started = self.clock()
            self.running_refresh = {**before, 'state':'busy', 'reason_code':'REFRESH_ALREADY_RUNNING',
                'last_attempt':dict(schema_version='refresh-attempt-v1', state='running', season_id=fixture.season_id,
                    reason_code=None, started_at_utc=started.isoformat(), completed_at_utc=None,
                    duration_seconds=None, counts=empty_counts())}
        try:
            # One full selected-season response updates results AND rechecks the
            # selected schedule. No separate schedule GET is necessary.
            view = self.schedule.results.refresh(fixture)
            listing = self.schedule.cached_fixtures()
            selected = next((f for f in listing.items if f.provider_match_id == match_id),None)
            acquisition = public_attempt(view.acquisition)
            # A committed cache with a journal-write problem is partial, not a
            # rejected retrieval. Its stale issue still blocks preview policy.
            committed = acquisition is not None and acquisition['state'] in ('successful', 'partial') and \
                acquisition['counts']['persisted_inventory_records'] == view.summary.response_count
            success = view.summary.state == 'available' or committed
            reason = view.summary.issue
            if success and selected is None: reason = 'FIXTURE_NOT_UPCOMING'
            elif success and fixture_identity(selected) != self.identities[match_id]: reason = 'FIXTURE_IDENTITY_CHANGED'
            body = {**self.base(match_id,'refreshed' if success else 'failed',reason),
                'coalesced':False, 'fetched_at_utc':view.summary.fetched_at_utc.isoformat() if view.summary.fetched_at_utc else None,
                'provider_gets':getattr(self.schedule.results.client,'request_count',None),
                'attempt':acquisition,
                'fixture':selected.model_dump(mode='json') if selected else None}
        except Exception:
            body = self.base(match_id,'failed','REFRESH_FAILED')
        with self._lock:
            self.refreshing=False; self.running_refresh=None; self.last_refresh=body
            body['refresh_status']=self.refresh_status()
            return body


router = APIRouter()


async def empty_body(request):
    if request.query_params: raise HTTPException(400,'MATCH_ID_ONLY')
    raw = b''
    async for chunk in request.stream():
        raw += chunk
        if len(raw)>16: raise HTTPException(400,'MATCH_ID_ONLY')
    if raw not in (b'',b'{}'): raise HTTPException(400,'MATCH_ID_ONLY')


@router.post('/api/v1/admin/upcoming-fixtures/{match_id}/refresh', dependencies=[Depends(require_admin)])
async def refresh(request: Request, match_id: int):
    await empty_body(request)
    return await run_in_threadpool(request.app.state.development_preview.refresh,match_id)


@router.post('/api/v1/upcoming-fixtures/{match_id}/development-preview', dependencies=[Depends(require_admin)])
async def generate(request: Request, match_id: int):
    await empty_body(request)
    body = await run_in_threadpool(request.app.state.development_preview.generate,match_id)
    return JSONResponse(body,status_code=202 if body['state']=='running' else 200)


@router.get('/api/v1/upcoming-fixtures/{match_id}/development-preview', dependencies=[Depends(require_admin)])
def status(request: Request, match_id: int):
    if request.query_params: raise HTTPException(400,'MATCH_ID_ONLY')
    return request.app.state.development_preview.status(match_id)
