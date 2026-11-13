"""Fixed retained OU JSON projection. No numerical, provider or execution imports."""
import json
import math
from pathlib import Path
import stat
from uuid import UUID

from fastapi import APIRouter,Depends,Request
from fastapi.responses import JSONResponse
from .admin_auth import require_admin
from .wdl_shap_display import (RECORD,EXECUTION,DOCUMENT,BACKGROUND,FEATURES,ATOL,Invalid,
    require,finite,instant,vector,digest,sha,unique,reject,strict_number)

MODEL='lr_ou_C_sigmoid'
MODEL_SHA='3b6de29f29c7ec74dbea7c2da5957f9e1b75061738ce0e3ba31c172e387ba7e9'
OU='.runtime/ou-shap-20261023/evidence/ou-explanation-v1/'
REF='.runtime/wdl-shap-20261023/evidence/training-reference-v2/'
FILES={'local':(OU+'local-explanation.json','019ecb5d009a0dc3629d29e7f0bd2d070650ad10a9e792c7b3870b3d8e571ca8'),
 'global':(OU+'global-summary.json','5a652695ba30096a8c04c00958e82be8a95ca07b34a70ecb80dfc32112629f6e'),
 'computation':(OU+'computation.json','66a60d797ecfb0198534e5ca175627d86f798b0bf5119ac064dc2ae65070532a'),
 'process':(OU+'process.json','fc75f014bf472c16c31de7ed754173451ba943ae60be6da764b28acb87783dbf'),
 'readback':('.ou-shap/retained-verification.json','d128c4871a0a00d7d0616dbadc34f52986872a340fa6902486cb41c2ee0bdfe2'),
 'capture':(REF+'capture-manifest.json','656baf475b84a10d56471d61887efdc435cca752e6283637cf393eae214e0e38'),
 'provenance':(REF+'training-capture.json','50da3e9dcc3a6dc86fbf640c4af21ad72bd6017ec1194809a5b9946d01678617'),
 'binding':(REF+'local-binding.json','d0760c28491533f5d9aa5dd6c643b36c331c1181c90ada42ba3535e9e4b2d2fa')}
MAX_BYTES=65536


def sigmoid(value):
    require(finite(value))
    if value>=0:return 1/(1+math.exp(-value))
    e=math.exp(value);return e/(1+e)


def pair(value):
    vector(value,2);require(value[0]==-value[1])


def matrix(value,n,*,negation=False):
    require(isinstance(value,list) and len(value)==n)
    for row in value:
        vector(row,2)
        if negation:pair(row)


def project(data,record):
    l,g,c,p,r,a,t,b=[data[k] for k in ('local','global','computation','process','readback','capture','provenance','binding')]
    require(record['record_id']==RECORD and record['execution_id']==EXECUTION and record['content_sha256']==DOCUMENT)
    doc=record['document'];require(digest(doc)==DOCUMENT and doc['execution_id']==EXECUTION and doc['evidence_kind']=='selected_model_execution')
    require(l['schema_version']=='ou-local-shap-v1' and g['schema_version']=='ou-global-shap-v1')
    require(l['record_id']==b['record_id']==RECORD and l['execution_id']==b['execution_id']==EXECUTION and l['saved_document_sha256']==b['document_sha256']==DOCUMENT)
    inp=doc['input']
    require(b['match_id']==doc['fixture']['provider_match_id']==record['provider_match_id'] and b['dataset_version']==inp['dataset_version']
        and b['configuration_version']==inp['configuration_version'])
    require(l['input_revision']==b['input_revision']==inp['revision'] and l['raw_input_sha256']==b['raw_input_sha256']==digest(inp)
        and l['recorded_feature_snapshot_sha256']==b['recorded_feature_snapshot_sha256']==inp['feature_snapshot_sha256'])
    require(l['raw_feature_names_snapshot']==b['feature_names']==inp['feature_names'] and len(inp['feature_names'])==27 and inp['feature_names'][:21]==list(FEATURES)
        and l['raw_feature_values_snapshot']==b['feature_values']==inp['feature_values'] and len(inp['feature_values'])==27
        and all(v is None or finite(v) for v in inp['feature_values'])
        and l['missing_features']==b['missing_features']==inp['missing_features']==[n for n,v in zip(inp['feature_names'],inp['feature_values'],strict=True) if v is None])
    require(doc['models']['ou']=={'model_id':MODEL,'artifact_sha256':MODEL_SHA,'artifact_evidence':'authenticated_at_execution','processing':'sigmoid','source':'selected_classifier'})
    require(c['schema_version']=='ou-shap-computation-v1' and c['state']=='completed' and c['model_load_attempts']==c['shap_explainer_instances']==1
        and c['shap_calls']==2 and c['local_rows']==1 and c['global_rows']==3040 and c['model_components_loaded']==['ou'] and c['wdl_poisson_artifacts_opened'] is False
        and c['estimator_preprocessor_calibrator_fit_calls']==c['provider_requests']==c['database_operations']==c['prospective_predictions_generated']==0
        and c['absolute_tolerance']==ATOL and c['relative_tolerance']==0)
    require(c['files']['local-explanation.json']==FILES['local'][1] and c['files']['global-summary.json']==FILES['global'][1])
    require(p['close_confirmed'] is True and p['cleanup_pending'] is False and len(p['records'])==1)
    process=p['records'][0];require(process['cleanup_confirmed'] is True and process['cleanup_errors']==[] and process['exit_code']==0
        and finite(process['elapsed_seconds']) and 0<process['elapsed_seconds']<=120 and process['lineage_confirmed'] is True
        and process['worker_pid']==c['worker_pid'] and process['owned_root_pid']==c['worker_parent_pid'])
    require([x['action'] for x in process['actions']]==['spawn_owned_child','pipes_reaped_exit_confirmed','tracking_released_after_reap','close','close_result'])
    require(r['retained_readback']=='passed' and r['allow_pickle'] is False and r['rows']==3040 and r['raw_features']==21 and r['transformed_channels']==42
        and r['real_worker_attempts']==r['ou_loads']==1 and r['shap_calls']==2 and r['fit_calls']==0 and r['worker_pid']==c['worker_pid']
        and r['background_sha256']==BACKGROUND and r['saved_probability_max_abs_difference']==c['saved_probability_max_abs_difference'])
    require(a['state']=='captured' and a['rows']==t['rows']==3040 and t['labels_opened'] is False and t['mixed_season_loader_called'] is False
        and a['files']['training-capture.json']==FILES['provenance'][1] and a['files']['local-binding.json']==FILES['binding'][1])
    seasons=[f'{y}/{str(y+1)[-2:]}' for y in range(2015,2023)]
    for source in t['sources'].values():require(source['whole_file_hash_reverified'] is False and source['later_rows_read']==source['read_ahead_bytes']==0 and source['rows']==3040 and source['season_counts']==dict.fromkeys(seasons,380))
    mapping=[{'feature':n,'value_channel':i,'missing_channel':i+21} for i,n in enumerate(FEATURES)]
    for v in (l,g):
        require(v['model_id']==MODEL and v['model_artifact_sha256']==MODEL_SHA and v['task']=='ou' and v['event_order']==['Under','Over']
            and v['class_code_mapping']=={'0':'Under','1':'Over'} and v['library_explained_event']=='Over' and v['output_scale']=='calibrated_over_versus_under_log_odds'
            and v['raw_feature_names']==list(FEATURES) and v['transformed_channel_names']==list(FEATURES)+[n+'__missing' for n in FEATURES] and v['feature_mapping']==mapping
            and v['method']=='shap.LinearExplainer' and v['shap_version']=='0.48.0' and v['link']=='identity' and v['masker']=='shap.maskers.Independent'
            and v['background_sha256']==v['masker_background_sha256']==BACKGROUND and v['masker_max_samples']==v['masker_actual_rows']==3040 and v['masker_equals_all_reference_rows'] is True
            and v['capture_manifest_sha256']==FILES['capture'][1] and v['training_roster_sha256']==t['roster_sha256'] and v['training_operands_sha256']==t['operands_sha256']
            and v['post_hoc'] is True and instant(v['computed_at_utc'])==instant(c['completed_at_utc'])
            and instant(process['started_at_utc'])<=instant(v['started_at_utc'])<=instant(v['computed_at_utc'])<=instant(process['exited_at_utc']))
        for flag in ('publishable','predictions_available','strict_snapshot_passed'):require(v[flag] is False and doc[flag] is False)
        pair(v['baselines']);checks=v['verification'];require(checks['passed'] is True and checks['absolute_tolerance']==ATOL and checks['relative_tolerance']==0)
        for key in ('formula_max_abs_error','baseline_max_abs_error','max_abs_grouping_residual','max_abs_additivity_residual','selected_affine_score_max_abs_error',
            'base_margin_max_abs_error','calibrated_affine_max_abs_error','inverse_sigmoid_max_abs_error','selected_log_odds_max_abs_error','complement_max_abs_error'):
            require(finite(checks[key]) and 0<=checks[key]<=ATOL)
    for key in ('preprocessing_sha256','feature_config_sha256','selection_manifest_sha256','runtime_lock_sha256'):
        require(l[key]==g[key] and isinstance(l[key],str) and len(l[key])==64)
    require(l['feature_config_sha256']==b['feature_config_sha256']==t['feature_config_sha256'] and l['calibration_derivation']==g['calibration_derivation'])
    derivation=l['calibration_derivation']
    for k in ('a','b','base_intercept','intercept'):require(finite(derivation[k]))
    vector(derivation['coefficients'],42);vector(derivation['base_coefficients'],42)
    require(derivation['sign_of_a_assumed'] is False and r['a']==derivation['a'] and r['b']==derivation['b']
        and abs(derivation['intercept']+derivation['a']*derivation['base_intercept']+derivation['b'])<=ATOL
        and all(abs(v+derivation['a']*base)<=ATOL for v,base in zip(derivation['coefficients'],derivation['base_coefficients'],strict=True)))
    require(l['original_generated_at_utc']==doc['preview']['completed_at_utc'] and instant(l['original_saved_at_utc'])==instant(record['saved_at_utc'])
        and b['original_generated_at_utc']==l['original_generated_at_utc'] and instant(b['original_saved_at_utc'])==instant(record['saved_at_utc'])
        and instant(l['computed_at_utc'])>instant(record['saved_at_utc']) and instant(a['captured_at_utc'])<instant(l['computed_at_utc']))
    pair(l['scores']);pair(l['reconstructed_scores']);matrix(l['channel_contributions'],42,negation=True);matrix(l['grouped_contributions'],21,negation=True)
    vector(l['transformed_values'],42)
    for i in range(21):
        require(l['transformed_values'][i+21]==int(inp['feature_values'][i] is None))
        for j in range(2):require(abs(l['grouped_contributions'][i][j]-l['channel_contributions'][i][j]-l['channel_contributions'][i+21][j])<=ATOL)
    for j in range(2):require(abs(l['baselines'][j]+math.fsum(row[j] for row in l['grouped_contributions'])-l['scores'][j])<=ATOL
        and abs(l['scores'][j]-l['reconstructed_scores'][j])<=ATOL and l['baselines'][j]==g['baselines'][j])
    require(finite(l['base_margin']) and abs(l['scores'][1]+derivation['a']*l['base_margin']+derivation['b'])<=ATOL)
    task=doc['preview']['tasks']['ou'];output=task['output']
    require(task['status']=='computed' and task['model_id']==MODEL and task['processing']=='sigmoid' and output['task']=='ou'
        and output['labels']==['Under','Over'] and output['calibration']=='sigmoid' and output['origin']=='selected_classifier_role' and output['component_ids']==['lr_ou_C_raw',MODEL])
    probs=output['probabilities'];vector(probs,2);vector(l['selected_probabilities'],2)
    require(l['probability_absolute_tolerance']==1e-6 and l['saved_probability_max_abs_difference']==c['saved_probability_max_abs_difference']==0)
    require(probs==l['saved_probabilities_unchanged'] and all(0<=v<=1 for v in probs) and abs(math.fsum(probs)-1)<=1e-6)
    require(all(abs(sigmoid(l['scores'][j])-probs[j])<=1e-6 and abs(l['selected_probabilities'][j]-probs[j])<=1e-6 for j in range(2)))
    matrix(g['importance'],21)
    require(all(row[0]==row[1] and all(v>=0 for v in row) for row in g['importance']) and g['rows']==3040 and g['seasons']==t['seasons']==seasons
        and g['recorded_first_match_date']=='2015-08-08' and g['recorded_last_match_date']=='2023-05-28' and g['background_and_explained_cohort_same'] is True
        and g['cohort']=='training_only_retrospective_model_behavior' and g['aggregation']=='mean(abs(phi_value + phi_missing)) per feature and Under/Over log-odds target'
        and g['performance_claim'] is False and g['label_data_used'] is False)
    return {'model_id':MODEL,'model_sha256':MODEL_SHA,'preprocessing_sha256':l['preprocessing_sha256'],'background_sha256':BACKGROUND,
        'method':'shap.LinearExplainer','shap_version':'0.48.0','masker':'Independent','link':'identity','event_order':['Under','Over'],
        'output_scale':'calibrated_event_log_odds','source_target':'Over versus Under','under_derivation':'Complete Over explanation negated; not a second independent SHAP computation.',
        'computed_at_utc':l['computed_at_utc'],'absolute_tolerance':ATOL,
        'local':{'execution_id':EXECUTION,'document_sha256':DOCUMENT,'input_revision':l['input_revision'],'raw_input_sha256':l['raw_input_sha256'],
            'snapshot_sha256':l['recorded_feature_snapshot_sha256'],'generated_at_utc':l['original_generated_at_utc'],'saved_at_utc':l['original_saved_at_utc'],
            'baselines':l['baselines'],'scores':l['scores'],'saved_probabilities':probs,
            'features':[{'name':n,'value':inp['feature_values'][i],'missing':inp['feature_values'][i] is None,'contributions':l['grouped_contributions'][i]} for i,n in enumerate(FEATURES)]},
        'global':{'rows':3040,'seasons':seasons,'first_match_date':g['recorded_first_match_date'],'last_match_date':g['recorded_last_match_date'],
            'aggregation':g['aggregation'],'features':[{'name':n,'importance':g['importance'][i]} for i,n in enumerate(FEATURES)]},
        'limitations':['Captured ordered training prefixes and aligned split metadata; original training membership is not independently authenticated.',
            'Recorded whole-source hashes were not reverified. Dates are training match dates, not publication times.',
            'Independent masking breaks feature dependencies. Contributions are not causal effects or probability percentage points.',
            'Global magnitudes describe training-only model behavior, not direction or predictive performance.']}


class EvidenceError(ValueError):
    def __init__(self,code):self.code=code


class OuShapDisplayService:
    def __init__(self,root=None,*,expected_hashes=None):
        self.root=Path(root) if root is not None else Path(__file__).resolve().parents[4]
        self.pins={k:v[1] for k,v in FILES.items()} if expected_hashes is None else dict(expected_hashes)
        if set(self.pins)!=set(FILES):raise ValueError('INVALID_OU_EXPLANATION_PINS')

    def read(self,key):
        path=self.root
        for part in (None,*Path(FILES[key][0]).parts):
            if part is not None:path=path/part
            info=path.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info,'st_file_attributes',0)&0x400:raise OSError()
        require(stat.S_ISREG(info.st_mode))
        with path.open('rb') as stream:raw=stream.read(MAX_BYTES+1)
        if len(raw)>MAX_BYTES:raise EvidenceError('EVIDENCE_TOO_LARGE')
        if sha(raw)!=self.pins[key]:raise EvidenceError('EVIDENCE_CHANGED')
        value=json.loads(raw.decode('utf-8'),object_pairs_hook=unique,parse_constant=reject,parse_float=strict_number)
        require(isinstance(value,dict));return value

    def status(self,record_id,history):
        result={'schema_version':'retained-ou-shap-display-v1','record_id':record_id,'state':'unavailable','reason_code':None,
            'mode':'development_preview','publishable':False,'predictions_available':False,'strict_snapshot_passed':False,'poisson_explanation':'unavailable','explanation':None}
        if not history.enabled:result.update(state='disabled',reason_code='DEVELOPMENT_MODE_DISABLED');return result
        if record_id!=RECORD:result['reason_code']='EXPLANATION_NOT_RETAINED';return result
        try:
            data={key:self.read(key) for key in FILES}
            record=history.detail(record_id)
            projected=project(data,record)
        except FileNotFoundError:result['reason_code']='EVIDENCE_MISSING'
        except EvidenceError as error:result['reason_code']=error.code
        except OSError:result['reason_code']='EVIDENCE_UNREADABLE'
        except (ValueError,TypeError,KeyError,AttributeError,OverflowError,RecursionError):result['reason_code']='EVIDENCE_INCONSISTENT'
        except Exception:result['reason_code']='SAVED_RECORD_UNAVAILABLE'
        else:result.update(state='available',explanation=projected)
        return result


router=APIRouter(dependencies=[Depends(require_admin)])


@router.get('/api/v1/development-previews/{record_id}/ou-explanation')
def explanation(request:Request,record_id:UUID):
    if request.query_params:return JSONResponse({'error':'INVALID_EXPLANATION_QUERY'},status_code=400)
    return request.app.state.ou_shap_display.status(str(record_id),request.app.state.development_history)
