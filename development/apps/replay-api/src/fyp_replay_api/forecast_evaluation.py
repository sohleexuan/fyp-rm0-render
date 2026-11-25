"""Read-only saved prospective cohorts. No source, features or inference imports."""
from collections import Counter
from datetime import date,datetime,time,timedelta,timezone
import re

from fastapi import APIRouter,Depends,Request
from fastapi.responses import JSONResponse

from .admin_auth import require_admin
from .development_history_db import HistoryError
from .forecast_metrics import RULES,VERSION,calculate,finite,probabilities
from .provider_input import digest
from .result_linking_db import result_evidence_kind,statuses,verified_execution
from .upcoming import timestamp,utc_now

TASKS=('wdl','ou','goals');SHA=re.compile('[a-f0-9]{64}')
REASONS={
    'REAL_EXECUTION_REQUIRED':'Synthetic or unverified execution.',
    'VERIFIED_RESULT_REQUIRED':'No verified final result association.',
    'RESULT_CONFLICT':'An unresolved result conflict exists.',
    'PREDICTION_TIME_UNKNOWN':'Prediction time evidence is unknown.',
    'SOURCE_KICKOFF_UNKNOWN':'Adopted result kickoff evidence is unknown.',
    'INPUT_CUTOFF_AFTER_GENERATION':'Input cutoff is after generation.',
    'GENERATION_AFTER_SAVE':'Generation is after saving.',
    'SAVE_NOT_BEFORE_SOURCE_KICKOFF':'Saving was not strictly before source kickoff.',
    'TASK_UNAVAILABLE':'This task output is unavailable.',
    'TASK_OUTPUT_INVALID':'This task output or its model/source binding is invalid.',
    'MODEL_EVIDENCE_UNKNOWN':'Model artifact authentication or identity is unknown.',
    'RECORD_CONTENT_INVALID':'Saved content digest or identity is invalid.',
    'RESULT_INVALID':'Verified-result identity or final score is invalid.',
    'OUTSIDE_PERIOD':'Generation completion is outside the selected UTC period.',
    'SUPERSEDED':'A newer eligible prediction exists for this match/task/pipeline.',
    'ELIGIBILITY_NOT_ESTABLISHED':'Per-prediction eligibility has not been established.',
}


def instant(value):
    try:return timestamp(value)
    except (ValueError,TypeError,OverflowError):return None


def pipeline_identity(document,task):
    model=document.get('models',{}).get(task,{})
    config=document.get('input',{})
    identity={'task':task,'model_id':model.get('model_id'),'artifact_sha256':model.get('artifact_sha256'),
        'processing':model.get('processing'),'source':model.get('source'),
        'feature_configuration_version':config.get('configuration_version'),
        'feature_order_sha256':digest(config.get('feature_names',[]))}
    # Dataset content/revision and per-match snapshot digest are trace evidence,
    # never model grouping keys. Model byte changes and calibration stay separate.
    return {'pipeline_id':digest(identity),**identity}


def task_value(document,task,*,synthetic=False):
    item=document.get('preview',{}).get('tasks',{}).get(task,{})
    if item.get('status')!='computed':return None,'TASK_UNAVAILABLE'
    model=document.get('models',{}).get(task,{})
    if (not isinstance(model.get('model_id'),str) or not model['model_id'] or
        not isinstance(document.get('input',{}).get('configuration_version'),str) or
        not synthetic and (model.get('artifact_evidence')!='authenticated_at_execution' or not SHA.fullmatch(str(model.get('artifact_sha256',''))))):
        return None,'MODEL_EVIDENCE_UNKNOWN'
    try:
        output=item['output'];processing=model['processing']
        if not isinstance(output,dict) or item['model_id']!=model['model_id'] or item['processing']!=processing:raise ValueError()
        if task=='goals':
            if (model['source']!='poisson_and_poisson_derived' or processing!='raw' or output['origin']!='selected_poisson_role' or
                output.get('calibration')!='none' or output['derived_wdl_origin']!='poisson_derived' or output['derived_ou_origin']!='poisson_derived'):raise ValueError()
            values=(output['expected_home_goals'],output['expected_away_goals'])
            if any(not finite(v) or v<=0 for v in values):raise ValueError()
            return values,None
        if (model['source']!='selected_classifier' or processing not in ('raw','sigmoid') or output['origin']!='selected_classifier_role' or
            output['task']!=task or output['calibration']!=('sigmoid' if processing=='sigmoid' else 'none') or
            output['labels']!=(['H','D','A'] if task=='wdl' else ['Under','Over']) or
            not output.get('component_ids') or output['component_ids'][-1]!=model['model_id']):raise ValueError()
        return probabilities(output['probabilities'],3 if task=='wdl' else 2),None
    except (KeyError,TypeError,ValueError):return None,'TASK_OUTPUT_INVALID'


def period_bounds(start,end):
    def bound(value):
        if value is None:return None
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',value):raise ValueError()
        return datetime.combine(date.fromisoformat(value),time(),timezone.utc)
    first,last=bound(start),bound(end)
    if first and last and first>last:raise ValueError()
    return first,last+timedelta(days=1) if last else None


def aggregate(rows,*,task=None,pipeline=None,start=None,end=None,computed_at=None,synthetic_test=False):
    """Synthetic test mode is internal arithmetic validation, never an API option.

    It accepts ONLY labeled synthetic records and never produces formal metrics.
    """
    if task is not None and task not in TASKS:raise ValueError('INVALID_TASK')
    if synthetic_test and any(r['document'].get('evidence_kind')!='synthetic_test' for r in rows):raise ValueError('SYNTHETIC_ONLY')
    first,last=period_bounds(start,end);computed_at=computed_at or utc_now()
    buckets={};options={}
    for row in rows:
        document=row['document'];status=row['result_status'];evaluation=status.get('evaluation_eligibility',{})
        real=verified_execution(document)
        generated=instant(document.get('preview',{}).get('completed_at_utc'));saved=instant(row['saved_at_utc'])
        for selected in TASKS:
            identity=pipeline_identity(document,selected);pid=identity['pipeline_id'];options[pid]=identity
            if task and selected!=task or pipeline and pid!=pipeline:continue
            bucket=buckets.setdefault(pid,{'pipeline':identity,'rows':[]})
            reasons=list(evaluation.get('reason_codes',[]))
            if synthetic_test:reasons=[code for code in reasons if code!='REAL_EXECUTION_REQUIRED']
            elif not real and 'REAL_EXECUTION_REQUIRED' not in reasons:reasons.append('REAL_EXECUTION_REQUIRED')
            if status.get('state')!='verified_result_linked':reasons.append('RESULT_CONFLICT' if status.get('state')=='result_conflict' else 'VERIFIED_RESULT_REQUIRED')
            if (evaluation.get('timing_state')!='passed' or not synthetic_test and status.get('eligible_for_completed_evaluation') is not True) and not reasons:reasons.append('ELIGIBILITY_NOT_ESTABLISHED')
            if digest(document)!=row['content_sha256'] or row['provider_match_id']!=document.get('fixture',{}).get('provider_match_id'):reasons.append('RECORD_CONTENT_INVALID')
            if generated is None or saved is None:reasons.append('PREDICTION_TIME_UNKNOWN')
            elif first and generated<first or last and generated>=last:reasons.append('OUTSIDE_PERIOD')
            value,error=task_value(document,selected,synthetic=synthetic_test)
            if error:reasons.append(error)
            result=status.get('result');actual=None
            if result:
                f=document['fixture'];identity_result=result.get('identity',{})
                if (result.get('evidence_kind')!=result_evidence_kind(document.get('evidence_kind')) or
                    any(identity_result.get(k)!=v for k,v in {'provider_match_id':f['provider_match_id'],'season_id':f['season_id'],
                        'home_team_id':f['home_team']['provider_id'],'away_team_id':f['away_team']['provider_id']}.items()) or
                    any(type(result.get(k))is not int or not 0<=result[k]<=100 for k in ('home_goals','away_goals'))):reasons.append('RESULT_INVALID')
                else:
                    home,away=result['home_goals'],result['away_goals']
                    actual=('H' if home>away else 'A' if away>home else 'D') if selected=='wdl' else ('Under' if home+away<=2 else 'Over') if selected=='ou' else (home,away)
            bucket['rows'].append({'row':row,'generated':generated,'saved':saved,'actual':actual,'value':value,'reasons':set(reasons)})
    groups=[]
    for pid,bucket in sorted(buckets.items()):
        candidates=bucket['rows'];chosen={}
        # Select solely by generation, save time, record UUID. No actual outcome
        # or error is consulted, and unavailable tasks cannot shadow valid ones.
        for candidate in candidates:
            if candidate['reasons']:continue
            match=candidate['row']['provider_match_id'];key=(candidate['generated'],candidate['saved'],candidate['row']['record_id'])
            old=chosen.get(match)
            if old is None or key>(old['generated'],old['saved'],old['row']['record_id']):chosen[match]=candidate
        for candidate in candidates:
            if not candidate['reasons'] and chosen[candidate['row']['provider_match_id']] is not candidate:candidate['reasons'].add('SUPERSEDED')
        excluded=[c for c in candidates if c['reasons']];counts=Counter(code for c in excluded for code in c['reasons'])
        samples=sorted(chosen.values(),key=lambda c:(c['generated'],c['row']['record_id']))
        selected_task=bucket['pipeline']['task'];values=calculate(selected_task,[(c['actual'],c['value']) for c in samples])
        groups.append({'task':selected_task,'pipeline':bucket['pipeline'],'eligible_matches':len(samples),'candidate_records':len(candidates),
            'excluded_records':len(excluded),'excluded_matches':len({c['row']['provider_match_id'] for c in excluded}),
            'exclusion_reasons':dict(sorted(counts.items())),'metrics':values,'empty_reason':None if samples else 'NO_ELIGIBLE_COMPLETED_MATCHES',
            'period':{'from':start,'to':end,'basis':'prediction_generation_completed_utc','end_inclusive':True,
                'observed_generation_from_utc':samples[0]['generated'].isoformat() if samples else None,
                'observed_generation_to_utc':samples[-1]['generated'].isoformat() if samples else None},
            'metric_rules_version':VERSION,'computed_at_utc':computed_at.isoformat(),
            'samples':[{'record_id':c['row']['record_id'],'provider_match_id':c['row']['provider_match_id'],
                'generated_at_utc':c['generated'].isoformat(),'saved_at_utc':c['saved'].isoformat(),
                'input_snapshot_sha256':c['row']['document']['input'].get('feature_snapshot_sha256'),
                'prediction_content_sha256':c['row']['content_sha256'],'result_id':c['row']['result_status']['result']['result_id']} for c in samples]})
    return {'schema_version':'saved-forecast-evaluation-v1','mode':'development_preview','publishable':False,'predictions_available':False,
        'cohort':'synthetic_test_only' if synthetic_test else 'saved_prospective_forecasts','computed_at_utc':computed_at.isoformat(),
        'has_eligible_samples':any(g['eligible_matches'] for g in groups),
        'empty_reason':None if any(g['eligible_matches'] for g in groups) else 'NO_ELIGIBLE_COMPLETED_MATCHES',
        'filters':{'task':task,'pipeline_id':pipeline,'from':start,'to':end},'period_basis':'prediction_generation_completed_utc',
        'groups':groups,'pipeline_options':sorted(options.values(),key=lambda p:(p['task'],p['model_id'] or '',p['pipeline_id'])),
        'rules':RULES,'exclusion_definitions':REASONS,
        'selection_rule':'Latest eligible generation within the selected period per match/task/pipeline; saved time then record ID descending break ties.',
        'exclusion_count_basis':'Records; reasons can overlap. Eligible sample sizes count distinct matches per group.',
        'retrospective_included':False}


class EvaluationService:
    def __init__(self,history):self.history=history

    def read(self,**filters):
        self.history.guard()
        try:
            with self.history.store.database.connect() as connection:
                connection.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
                rows=connection.execute('SELECT record_id,provider_match_id,saved_at,content_sha256,document FROM fr3_preview.records').fetchall()
                linked=statuses(connection,[str(r[0]) for r in rows])
                captured=[{'record_id':str(r[0]),'provider_match_id':r[1],'saved_at_utc':r[2].isoformat(),
                    'content_sha256':r[3],'document':r[4],'result_status':linked[str(r[0])]} for r in rows]
                result=aggregate(captured,**filters)
            return result
        except Exception:raise HistoryError('EVALUATION_READ_FAILED') from None


router=APIRouter(dependencies=[Depends(require_admin)])


@router.get('/api/v1/forecast-evaluation')
def evaluation(request:Request,task:str|None=None,pipeline_id:str|None=None,date_from:str|None=None,date_to:str|None=None):
    try:
        if (set(request.query_params)-{'task','pipeline_id','date_from','date_to'} or
            any(len(request.query_params.getlist(key))!=1 for key in request.query_params) or
            task is not None and task not in TASKS or pipeline_id is not None and not SHA.fullmatch(pipeline_id)):raise ValueError()
        period_bounds(date_from,date_to)
    except (ValueError,TypeError,OverflowError):return JSONResponse({'error':'INVALID_EVALUATION_QUERY'},status_code=400)
    try:return EvaluationService(request.app.state.development_history).read(task=task,pipeline=pipeline_id,start=date_from,end=date_to)
    except HistoryError as error:return JSONResponse({'error':error.code},status_code=error.status)
