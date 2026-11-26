"""Admin-only save/DB history, separate from replay catalogs and dispatch."""
from copy import deepcopy
import math
import os
import re
from uuid import UUID

from fastapi import APIRouter,Depends,Query,Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from .admin_auth import require_admin
from .development_history_db import HistoryError,receipt
from .execution_processing import LOCAL_STRICT_RECORD, MODELS as TASK_MODELS, validate_local_strict_record
from .provider_input import digest
from .upcoming import timestamp



def build_document(job,evidence,public,result,checked_at):
    strict = job.get('strict') is True
    snapshot=evidence.declaration.snapshot
    values=list(snapshot.feature_values);names=list(snapshot.feature_names)
    if len(names)!=27 or len(values)!=27 or any(v is not None and (type(v)not in (int,float) or not math.isfinite(v)) for v in values):
        raise ValueError('INVALID_SAVED_INPUT')
    kind='synthetic_test' if result.get('evidence_kind')=='synthetic_test' else 'selected_model_execution'
    artifacts=result.get('loading',{}).get('artifacts',{})
    models={}
    for task,model_id in TASK_MODELS.items():
        item=public['tasks'][task];artifact=artifacts.get(task,{})
        verified=artifact.get('loaded') is True and re.fullmatch('[a-f0-9]{64}',str(artifact.get('sha256',''))) is not None
        if kind!='synthetic_test' and not verified:kind='unknown'
        models[task]={'model_id':model_id,'artifact_sha256':artifact.get('sha256') if verified else None,
            'artifact_evidence':'authenticated_at_execution' if verified else 'synthetic_not_loaded' if result.get('evidence_kind')=='synthetic_test' else 'unknown',
            'processing':item['processing'],'source':'poisson_and_poisson_derived' if task=='goals' else 'selected_classifier'}
        if item['model_id']!=model_id or item['status'] not in ('computed','unavailable'):raise ValueError('INVALID_SAVED_TASK')
        if item['status']=='unavailable' and item['output'] is not None:raise ValueError('INVALID_SAVED_TASK')
        item['reason']=None if item['status']=='computed' else 'TASK_EXECUTION_OR_OUTPUT_INVALID'
    preview={'schema_version':'development-preview-v1','mode':'development_preview','provider_match_id':job['fixture']['provider_match_id'],
        'selection_scope':'supported_season_window','state':job['state'],'reason_code':None,'predictions_available':False,
        'publishable':False,'strict_snapshot_passed':False,'checked_at_utc':checked_at.isoformat(),
        'execution_id':job['execution_id'],'input_revision':job['revision'],'fixture':deepcopy(job['fixture']),**deepcopy(public)}
    document = {'schema_version':'development-preview-record-v1','mode':'development_preview','publishable':False,
        'predictions_available':False,'strict_snapshot_passed':False,'execution_id':job['execution_id'],
        'evidence_kind':kind,'fixture':deepcopy(job['fixture']),'preview':preview,'models':models,
        'input':{'revision':job['revision'],'feature_snapshot_sha256':evidence.declaration.feature_snapshot_sha256,
            'dataset_version':evidence.declaration.dataset_version,'configuration_version':evidence.declaration.configuration_version,
            'feature_names':names,'feature_values':values,'missing_features':[name for name,value in zip(names,values,strict=True) if value is None]},
        'record_purpose':'immutable_development_preview_not_current_forecast'}
    if not strict:
        document['application_policy'] = evidence.local_data.provider_observed.model_dump(mode='json')
        document['unknown_evidence'] = {'source_authenticity':'unknown','actual_completion_time':'unknown',
            'original_publication_time':'unknown','independent_history_coverage':'unknown'}
    if getattr(evidence, 'source_archive', None) is not None:
        from .source_archive import validate_binding
        validate_binding(evidence.source_archive, fixture=job['fixture'],
            snapshot_sha=evidence.declaration.feature_snapshot_sha256,
            cutoff=snapshot.information_cutoff_utc)
        document['source_archive'] = deepcopy(evidence.source_archive)
    if job.get('version_pin') is not None:
        from .controlled_models import verify_execution_result
        verify_execution_result(job['version_pin'], result)
        document['version_association'] = deepcopy(job['version_pin'])
    if strict:
        if (kind != 'selected_model_execution' or evidence.declaration.evidence_mode != 'prospective_unverified'
            or timestamp(public['input_cutoff_utc']) != snapshot.information_cutoff_utc
            or public.get('feature_snapshot_sha256') != evidence.declaration.feature_snapshot_sha256
            or public.get('started_at_utc') != result.get('started_at_utc')
            or public.get('completed_at_utc') != result.get('completed_at_utc')):
            raise ValueError('INVALID_SAVED_STRICT_EXECUTION')
        pin = document['version_association']
        for task, model in models.items():
            assigned = pin['tasks'][task]
            model.update(version_id=assigned['version_id'],
                         model_version_id=assigned['content']['binding']['model_version_id'])
        document.update(evidence_kind=LOCAL_STRICT_RECORD, record_purpose='immutable_local_strict_prediction',
                        local_strict_prediction={
                            'schema_version':'local-strict-prediction-record-v1',
                            'snapshot_checks_passed':True,
                            'input_cutoff_utc':public['input_cutoff_utc'],
                            'feature_snapshot_sha256':evidence.declaration.feature_snapshot_sha256,
                            'execution_started_at_utc':public['started_at_utc'],
                            'execution_completed_at_utc':public['completed_at_utc'],
                            'complete_outputs':{task:deepcopy(result['tasks'][task]['output']) for task in TASK_MODELS},
                        })
        validate_local_strict_record(document)
    return document


def history_read_mode(enabled,value=None):
    """Independent, explicit reads; retain legacy/default-off behaviour if unset."""
    if value is None:
        flag=os.environ.get('FYP_DEVELOPMENT_HISTORY_READ_ENABLED')
        if flag is None:return enabled
        if flag not in ('0','1'):raise ValueError('INVALID_HISTORY_READ_MODE')
        value=flag=='1'
    if type(value)is not bool:raise ValueError('INVALID_HISTORY_READ_MODE')
    return value


class HistoryService:
    def __init__(self,enabled,store,preview=None,*,read_enabled=None):
        self.enabled,self.store,self.preview=enabled,store,preview
        self.read_enabled=enabled if read_enabled is None else read_enabled
        if type(enabled)is not bool or type(self.read_enabled)is not bool:raise ValueError('INVALID_HISTORY_READ_MODE')

    def guard(self,*,read=False):
        if not (self.read_enabled if read else self.enabled):raise HistoryError('DEVELOPMENT_MODE_DISABLED')
        if self.store is None:raise HistoryError('HISTORY_NOT_CONFIGURED')

    def save(self,match_id,execution_id):
        value=self._save(match_id,execution_id)
        if self.preview is not None and callable(getattr(self.preview,'confirm_saved',None)):
            self.preview.confirm_saved(execution_id,value)
        return value

    def _save(self,match_id,execution_id):
        self.guard()
        existing=self.store.execution(execution_id)
        if existing:
            if existing['provider_match_id']!=match_id:raise HistoryError('EXECUTION_IDENTITY_CONFLICT',409)
            job=self.preview.executions.get(execution_id) if self.preview else None
            if job and job.get('execution_id')==execution_id and job.get('save_document') and digest(job['save_document'])!=existing['content_sha256']:
                raise HistoryError('EXECUTION_CONTENT_CONFLICT',409)
            return receipt(existing,True)
        if self.preview is None:raise HistoryError('EXECUTION_NOT_HELD',409)
        with self.preview._lock:
            job=self.preview.executions.get(execution_id)
            if job is None or job.get('execution_id')!=execution_id or job['fixture']['provider_match_id']!=match_id:
                raise HistoryError('EXECUTION_NOT_HELD',409)
            if job['state'] not in ('complete','partial','saving','save_failed') or not job.get('save_document'):raise HistoryError('EXECUTION_NOT_COMPLETED',409)
            document=deepcopy(job['save_document'])
            if (document['execution_id']!=execution_id or document['fixture']!=job['fixture'] or
                document['input']['revision']!=job['revision'] or document['preview']['execution_id']!=execution_id):
                raise HistoryError('EXECUTION_IDENTITY_CONFLICT',409)
            if document['evidence_kind']=='unknown':raise HistoryError('MODEL_SAVE_EVIDENCE_MISSING',409)
            def eligible():
                try:_,revision,reason=self.preview.preflight(match_id)
                except Exception:raise HistoryError('PREVIEW_NO_LONGER_SAVE_ELIGIBLE',409) from None
                if self.preview.refreshing or reason or revision!=job['revision'] or (
                    self.preview.jobs.get(match_id) is not job and job.get('version_pin') is None):
                    raise HistoryError('PREVIEW_NO_LONGER_SAVE_ELIGIBLE',409)
                if not timestamp(document['preview']['completed_at_utc'])<=self.preview.clock()<timestamp(document['fixture']['kickoff_at_utc']):
                    raise HistoryError('SAVE_NOT_BEFORE_KICKOFF',409)
            eligible()
            return self.store.save(document,eligible)

    def listing(self,page,size,match_id=None,team_id=None):self.guard(read=True);return self.store.listing(page,size,match_id,team_id)
    def detail(self,record_id):self.guard(read=True);return self.store.detail(record_id)


router=APIRouter(dependencies=[Depends(require_admin)])


def respond(call):
    try:return call()
    except HistoryError as error:return JSONResponse({'error':error.code,'committed':False},status_code=error.status)


@router.post('/api/v1/upcoming-fixtures/{match_id}/development-preview/{execution_id}/save')
async def save(request:Request,match_id:int,execution_id:UUID):
    from .development_preview import empty_body
    await empty_body(request)
    return await run_in_threadpool(respond,lambda:request.app.state.development_history.save(match_id,str(execution_id)))


@router.get('/api/v1/development-previews')
def listing(request:Request,page:int=Query(1,ge=1,le=100000),page_size:int=Query(10,ge=1,le=50),
    match_id:int|None=Query(None,ge=1,le=9007199254740991),team_id:int|None=Query(None,ge=1,le=9007199254740991)):
    if (set(request.query_params)-{'page','page_size','match_id','team_id'} or
        any(len(request.query_params.getlist(key))!=1 for key in request.query_params)):
        return JSONResponse({'error':'INVALID_HISTORY_QUERY'},status_code=400)
    return respond(lambda:request.app.state.development_history.listing(page,page_size,match_id,team_id))


@router.get('/api/v1/development-previews/{record_id}')
def detail(request:Request,record_id:UUID):
    if request.query_params:return JSONResponse({'error':'INVALID_HISTORY_QUERY'},status_code=400)
    def read():
        rid = str(record_id)
        record = request.app.state.development_history.detail(rid)
        service = getattr(request.app.state, 'public_predictions', None)
        admissions = getattr(service, 'admission_store', None)
        if admissions is not None and record['document']['evidence_kind'] == LOCAL_STRICT_RECORD:
            record = dict(record, general_viewing=admissions.general_view_admissions(rid).get(rid) == record['content_sha256'])
        return record
    return respond(read)


@router.post('/api/v1/development-previews/{record_id}/general-viewing')
async def allow_general_view(request: Request, record_id: UUID):
    from .development_preview import empty_body
    from .public_predictions import respond as public_response
    await empty_body(request)
    service = getattr(request.app.state, 'public_predictions', None)
    if service is None:
        return JSONResponse({'error':'GENERAL_VIEW_ADMISSION_DISABLED'}, status_code=503)
    return await run_in_threadpool(public_response, lambda: service.allow_general_view(
        str(record_id), request.app.state.development_history))


@router.post('/api/v1/development-previews/{record_id}/verified-result')
async def link_result(request:Request,record_id:UUID):
    # Identifier-only, bounded input; do not import the inference entry point.
    from fastapi import HTTPException
    if request.query_params:raise HTTPException(400,'RECORD_ID_ONLY')
    raw=b''
    async for chunk in request.stream():
        raw+=chunk
        if len(raw)>16:raise HTTPException(400,'RECORD_ID_ONLY')
    if raw not in (b'',b'{}'):raise HTTPException(400,'RECORD_ID_ONLY')
    def invoke():
        request.app.state.development_history.guard()
        service=getattr(request.app.state,'result_linking',None)
        if service is None:raise HistoryError('RESULT_LINKING_DISABLED')
        return service.link(str(record_id))
    body=await run_in_threadpool(respond,invoke)
    if isinstance(body,dict) and body.get('state')=='conflict':return JSONResponse(body,status_code=409)
    return body
