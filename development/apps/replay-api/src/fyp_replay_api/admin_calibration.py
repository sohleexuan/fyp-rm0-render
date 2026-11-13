"""FR36: pinned retrospective summaries only; no data/model/runtime dependencies."""
from copy import deepcopy
from datetime import datetime,timezone
import hashlib
import json
import math
from pathlib import Path
import re
import stat

from fastapi import APIRouter,Depends,Request
from fastapi.responses import JSONResponse
from .admin_auth import require_admin

PREFIX='reports/increment2-v1/published/'
FILES={'selection':PREFIX+'selection_manifest-v1.json','validation':PREFIX+'validation_metrics-v1.json',
    'comparison':PREFIX+'calibration_comparison-v1.json','checkpoint':'config/experiments/validation_selection-v1.json',
    'protocol':'config/experiments/increment2-v1.json'}
PINS={'selection':'ab5965ecca7c2db7f4e807a76e7b412f7c0dc9ea0d40b91a882f08701f082973',
    'validation':'76673e9be4a2c55a246d9306efbe4867e407d22ff7f87f584dba3761a361763b',
    'comparison':'5622d1de4dbf9b5d7b98d002ca976e86db502e37a9f362199b986d77a7ec5f19',
    'checkpoint':'6140855c16236284b3e37005fc2b075223aa782cd614f9686db556dcd56894ee',
    'protocol':'f60412871642dc45dfe1b51f8151234c14f9f7fada6f64dd98250205ff75a3f2'}
MAX_BYTES=262144
SHA=re.compile('[a-f0-9]{64}')
SELECTED={'wdl':'lr_wdl_C_raw','ou':'lr_ou_C_sigmoid','goals':'poisson_goals_CS_raw'}
EVENTS={'wdl':{'H':('Home','Home win versus all other outcomes'),'D':('Draw','Draw versus all other outcomes'),
    'A':('Away','Away win versus all other outcomes')},'ou':{'0':('Under','0–2 total goals'),'1':('Over','3 or more total goals')}}
METRICS={'wdl':('log_loss','accuracy','macro_f1','brier'),'ou':('log_loss','accuracy','f1','brier','roc_auc','roc_auc_reason')}
AUDIT_OBSERVATIONS=[
    {'source_name':'validation_data.py','observed_sha256':'9fe5f1b74370c74c3f2ea9cfb13b3ba0b0c900a0c285e4c619ad34adf42a8ce8',
        'recorded_sha256':'92b8e9fa347e477154d5d34f36ab16486acf6d5f12fec9ffb1ab8c2a0b8ed331'},
    {'source_name':'validation_cli.py','observed_sha256':'123638cadf109c7670561d846faae0998c5040e83bb8c23a0a6165d30a76da38',
        'recorded_sha256':'c3a4343b49520c95c8bb8e40798f8da51f95856097b89669f9289248f636a302'}]


class MetadataInvalid(ValueError):pass


def require(condition):
    if not condition:raise MetadataInvalid()


def finite(value):return type(value) in (int,float) and math.isfinite(value)


def strict_float(value):
    number=float(value)
    require(math.isfinite(number));return number


def reject_constant(_):raise MetadataInvalid()


def unique_object(pairs):
    result={}
    for key,value in pairs:
        require(key not in result);result[key]=value
    return result


def integer(value,expected=None):
    require(type(value)is int and value>=0 and (expected is None or value==expected))


def metrics(value,task):
    require(isinstance(value,dict) and set(value)==set(METRICS[task]))
    for name,number in value.items():
        if name=='roc_auc_reason':require(number is None);continue
        require(finite(number) and 0<=number<= (2 if task=='wdl' and name=='brier' else 1_000_000 if name=='log_loss' else 1))
    return deepcopy(value)


def index_by(rows,key):
    require(isinstance(rows,list) and 0<len(rows)<=128)
    output={}
    for row in rows:
        require(isinstance(row,dict) and isinstance(row.get(key),str) and row[key] not in output)
        output[row[key]]=row
    return output


def bins(value,task,positive_counts):
    require(isinstance(value,dict) and set(value)==set(EVENTS[task]))
    for event,rows in value.items():
        require(isinstance(rows,list) and len(rows)==10)
        total=0;positives=[]
        for i,row in enumerate(rows):
            require(isinstance(row,dict) and set(row)=={'bin','lower','upper','upper_inclusive','count','mean_probability','observed_frequency'})
            integer(row['bin'],i);integer(row['count']);require(row['count']<=184)
            require(finite(row['lower']) and finite(row['upper']) and row['lower']==i/10 and row['upper']==(i+1)/10 and row['upper_inclusive'] is (i==9))
            n=row['count'];total+=n
            if not n:require(row['mean_probability'] is None and row['observed_frequency'] is None)
            else:
                p,f=row['mean_probability'],row['observed_frequency']
                require(finite(p) and finite(f) and 0<=f<=1 and row['lower']<=p and (p<=1 if i==9 else p<row['upper']))
                require(math.isclose(f*n,round(f*n),rel_tol=0,abs_tol=1e-9));positives.append(f*n)
        require(total==184 and math.isclose(math.fsum(positives),positive_counts[event],rel_tol=0,abs_tol=1e-8))
    return deepcopy(value)


def project(values,hashes):
    m,v,c,k,p=[values[key] for key in FILES]
    require(m['schema_version']=='validation-selection-v1' and m['status']=='review_pending' and m['validation_selection_completed'] is True)
    require(m['final_test_authorized'] is False and m['final_test_unopened'] is True)
    train=[f'{year}/{str(year+1)[-2:]}' for year in range(2015,2023)]
    require(m['partitions']=={'train':{'rows':3040,'seasons':train},'calibration':{'rows':196,'season':'2023/24','date_operator':'<2024-01-01'},
        'selection':{'rows':184,'season':'2023/24','date_operator':'>=2024-01-01'}})
    for key,count in [('evaluation_rows',184),('training_rows',3040),('calibration_rows',196),('classifier_calibration_configurations',9)]:integer(v[key],count)
    require(v['scope']==c['scope']=='validation_selection')
    for key,count in [('train_rows',3040),('calibration_rows',196),('selection_rows',184),('minimum_calibration_class_count',30),('reliability_bins',10)]:integer(k[key],count)
    require(k['cutoff']=='2024-01-01' and k['reliability_binning']=='equal_width_keep_empty' and k['diagnostics_scope']=='validation_selection_only' and k['base_refit_on_validation'] is False and k['calibration_performance_reported'] is False)
    require(k['calibration_api']=="CalibratedClassifierCV(FrozenEstimator(pipeline), method='sigmoid', ensemble=False, n_jobs=1)")
    require(p['dataset_version']=='increment1-v1' and p['splits']['train']==train and p['splits']['validation']==['2023/24'] and p['wdl_class_order']==['H','D','A'] and p['ou_class_order']==[0,1] and p['ou_positive_class']==1)
    stages=p['validation']
    require(stages['cutoff']=='2024-01-01' and stages['calibration_operator']=='<' and stages['selection_operator']=='>=')
    expected_cal={'n':196,'H':94,'D':36,'A':66,'over':123,'under':73,'earliest':'2023-08-11','latest':'2023-12-31'}
    expected_eval={'n':184,'H':81,'D':46,'A':57,'over':123,'under':61,'earliest':'2024-01-01','latest':'2024-05-19'}
    require(stages['observed_calibration']==expected_cal and stages['observed_selection']==expected_eval)
    for key in ('n','H','D','A','under','over'):
        integer(stages['observed_calibration'][key]);integer(stages['observed_selection'][key])
    provenance=m['provenance']
    require(provenance==v['provenance']==c['provenance'] and provenance['dataset_version']=='increment1-v1')
    require(isinstance(provenance['code_commit'],str) and re.fullmatch('[a-f0-9]{40}',provenance['code_commit']) and provenance['code_commit']==k['base_commit']==provenance['preflight_base_commit'])
    require(type(provenance['working_tree_dirty'])is bool)
    for name in ('matches.csv','features.csv','labels.csv','splits.csv'):require(SHA.fullmatch(provenance['dataset_artifact_hashes'][name]))
    require(provenance['frozen_input_hashes'][FILES['protocol']]==hashes['protocol'])
    require(all(provenance['source_and_config_hashes'][FILES[name]]==hashes[name] for name in ('protocol','checkpoint')))
    candidates=index_by(v['candidates'],'id');comparisons=index_by(c['comparisons'],'candidate_id');require(len(comparisons)==9)
    for task,identity in SELECTED.items():
        selected=m['selected_components'][task];retained=candidates[identity]
        require(selected['id']==identity and selected['task']==task and selected['family']==('poisson' if task=='goals' else 'lr') and selected['variant']==('sigmoid' if task=='ou' else 'raw'))
        integer(selected['feature_count'],25 if task=='goals' else 21)
        require(selected['feature_set']==('CS' if task=='goals' else 'C') and selected['status']=='ok' and selected['eligible'] is True)
        require(all(selected[key]==retained[key] for key in ('id','task','family','variant','feature_set','feature_count','status','eligible','metrics')))
        require(v['selection'][task]['id']==identity and m['artifact_roles'][task]==task and SHA.fullmatch(m['artifact_hashes'][task]))
        pipes=m['preprocessing_metadata'][task];require(set(pipes)==({'home_goals','away_goals'} if task=='goals' else {task}))
        for pipe in pipes.values():integer(pipe['fit_rows'],3040)
    tasks=[]
    for task in ('wdl','ou'):
        prefix='lr_'+task+'_C';comparison=comparisons[prefix];variants=[]
        fit_counts={key:expected_cal[key] for key in ('H','D','A')} if task=='wdl' else {'0':73,'1':123}
        positive_counts={key:expected_eval[key] for key in ('H','D','A')} if task=='wdl' else {'0':61,'1':123}
        require(comparison['status']=='available' and comparison['reason'] is None and comparison['base_unchanged'] is True and comparison['class_counts']==fit_counts)
        integer(comparison['fit_rows'],196)
        for n in comparison['class_counts'].values():integer(n)
        for variant in ('raw','sigmoid'):
            row=candidates[prefix+'_'+variant]
            require(row['id']==prefix+'_'+variant and row['task']==task and row['family']=='lr' and row['variant']==variant and row['feature_set']=='C' and row['status']=='ok' and row['eligible'] is True)
            integer(row['feature_count'],21)
            checked_metrics=metrics(row['metrics'],task);require(checked_metrics==comparison[variant+'_metrics'])
            selected=row['id']==SELECTED[task]
            variants.append({'model_id':row['id'],'variant':variant,'selected':selected,'status':row['status'],
                'metrics':checked_metrics,'bins':bins(row['reliability_bins'],task,positive_counts),
                'artifact_sha256':m['artifact_hashes'][task] if selected else None})
        delta=comparison['raw_minus_sigmoid_log_loss'];require(finite(delta) and math.isclose(delta,variants[0]['metrics']['log_loss']-variants[1]['metrics']['log_loss'],rel_tol=0,abs_tol=1e-12))
        tasks.append({'task':task,'candidate_id':prefix,'selected_model_id':SELECTED[task],
            'selected_variant':'sigmoid' if task=='ou' else 'raw','fit_status':comparison['status'],'fit_rows':196,
            'fit_class_counts':deepcopy(fit_counts),'base_unchanged':True,'raw_minus_sigmoid_log_loss':delta,
            'events':[{'event':event,'label':label,'meaning':meaning,'positive_count':positive_counts[event]} for event,(label,meaning) in EVENTS[task].items()],
            'variants':variants})
    return {'manifest_status':m['status'],'recorded_final_test_authorized':m['final_test_authorized'],
        'recorded_final_test_unopened':m['final_test_unopened'],'recorded_code_commit':provenance['code_commit'],
        'recorded_working_tree_dirty':provenance['working_tree_dirty'],
        'training':{'rows':3040,'seasons':train},
        'calibration':{'rows':196,'season':'2023/24','date_operator':'<','cutoff':'2024-01-01',
            'recorded_first_date':expected_cal['earliest'],'recorded_last_date':expected_cal['latest']},
        'assessment':{'rows':184,'season':'2023/24','date_operator':'>=','cutoff':'2024-01-01',
            'recorded_first_date':expected_eval['earliest'],'recorded_last_date':expected_eval['latest']},'tasks':tasks}


class CalibrationService:
    def __init__(self,root=None,*,enabled=False,expected_hashes=None,clock=None):
        if type(enabled)is not bool:raise ValueError('INVALID_DEVELOPMENT_MODE')
        self.root=(Path(root) if root is not None else Path(__file__).parents[5]/'fyp').absolute()
        self.enabled=enabled
        # Dependency injection is server/test-only. No HTTP/environment override
        # can replace production pins or authorize another path.
        self.pins=dict(PINS if expected_hashes is None else expected_hashes)
        if set(self.pins)!=set(FILES) or any(not isinstance(v,str) or not SHA.fullmatch(v) for v in self.pins.values()):raise ValueError('INVALID_METADATA_PINS')
        self.clock=clock or (lambda:datetime.now(timezone.utc))

    def _metadata(self,relative):
        if relative not in FILES.values():return None,'prohibited_path',None
        try:
            current=self.root
            for part in (None,*Path(relative).parts):
                if part is not None:current=current/part
                info=current.lstat()
                if stat.S_ISLNK(info.st_mode) or getattr(info,'st_file_attributes',0)&0x400:return None,'unreadable',None
            if not stat.S_ISREG(info.st_mode):return None,'unreadable',None
            with current.open('rb') as stream:raw=stream.read(MAX_BYTES+1)
            if len(raw)>MAX_BYTES:return None,'too_large',None
            sha=hashlib.sha256(raw).hexdigest()
            value=json.loads(raw.decode('utf-8'),object_pairs_hook=unique_object,parse_constant=reject_constant,parse_float=strict_float)
            if not isinstance(value,dict):return None,'malformed',sha
            return value,'valid',sha
        except FileNotFoundError:return None,'missing',None
        except OSError:return None,'unreadable',None
        except (ValueError,TypeError,UnicodeError,RecursionError):return None,'malformed',None

    def status(self):
        value={'schema_version':'admin-calibration-assessment-v1','state':'disabled','issue_code':'DEVELOPMENT_MODE_DISABLED',
            'read_at_utc':self.clock().astimezone(timezone.utc).isoformat().replace('+00:00','Z'),
            'scope':'validation_selection','cohort':'retrospective_model_selection','dataset_version':'increment1-v1',
            'date_meaning':'Recorded match dates, not acquisition, actual completion or publication timestamps.',
            'fitted_at_utc':None,'published_at_utc':None,'activated_at_utc':None,
            'source_alignment':{'basis':'dated_audit_observations','audit_date':'2026-10-23','runtime_source_bytes_checked':False,
                'observations':deepcopy(AUDIT_OBSERVATIONS)},
            'binning':{'count':10,'method':'equal_width_keep_empty','rule':'[b/10,(b+1)/10); final bin includes 1; exact interior edges enter the right bin.'},
            'poisson_sigmoid':'not_applicable','independent_final_test':False,'prospective_performance_included':False,
            'manifest_status':None,'recorded_final_test_authorized':None,'recorded_final_test_unopened':None,
            'recorded_code_commit':None,'recorded_working_tree_dirty':None,'training':None,'calibration':None,'assessment':None,'tasks':[],
            'metadata':{key:{'state':'not_read','sha256':None,'expected_sha256':self.pins[key]} for key in FILES}}
        if not self.enabled:return value
        value.update(state='unavailable',issue_code=None);captured={};hashes={}
        for key,relative in FILES.items():
            data,state,sha=self._metadata(relative)
            if state=='valid' and sha!=self.pins[key]:state='changed'
            value['metadata'][key]={'state':state,'sha256':sha,'expected_sha256':self.pins[key]}
            if state!='valid':
                value['issue_code']='METADATA_'+state.upper();return value
            captured[key]=data;hashes[key]=sha
        try:projected=project(captured,hashes)
        except (ValueError,TypeError,KeyError,AttributeError,OverflowError):
            value['issue_code']='METADATA_INCONSISTENT';return value
        value.update(projected,state='available',issue_code=None);return value


router=APIRouter(dependencies=[Depends(require_admin)])


@router.get('/api/v1/admin/calibration')
def calibration(request:Request):
    if request.query_params:return JSONResponse({'error':'INVALID_CALIBRATION_QUERY'},status_code=400)
    return request.app.state.calibration.status()
