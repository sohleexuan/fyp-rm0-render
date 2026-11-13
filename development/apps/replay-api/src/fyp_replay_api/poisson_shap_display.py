"""Pinned retained Poisson JSON projection; no computation/runtime imports."""
import json
import math
from pathlib import Path
import stat
from uuid import UUID
from fastapi import APIRouter,Depends,Request
from fastapi.responses import JSONResponse
from .admin_auth import require_admin
from .wdl_shap_display import RECORD,EXECUTION,DOCUMENT,FEATURES,ATOL,require,finite,instant,vector,digest,sha,unique,reject,strict_number

MODEL='poisson_goals_CS_raw'
MODEL_SHA='e4b7ebc2e69931867a8bc6fefe1a06cf6b881098f2f15d55c1646bc3765ffca7'
TARGETS=['home_goals','away_goals']
CS=(*FEATURES,'home_shots_avg_5','away_shots_avg_5','home_shots_on_target_avg_5','away_shots_on_target_avg_5')
BASE='.runtime/poisson-shap-20261023/evidence/'
OLD='.runtime/wdl-shap-20261023/evidence/training-reference-v2/'
FILES={
 'local':(BASE+'poisson-explanation-v1/local-explanation.json','7b7eb8409aef388640015e75a404594a313933690d68738c75ecd0d71fbb466d',65536),
 'global':(BASE+'poisson-explanation-v1/global-summary.json','b7045553836ef96901df576fd8f24ea6a13b06fa480eba2921fe96bacfff1165',65536),
 'computation':(BASE+'poisson-explanation-v1/computation.json','a9f8c24e45af7283ba71e70467f1aeeac5204b704d3d022efd32c57826e30215',65536),
 'process':(BASE+'poisson-explanation-v1/process.json','cb33f044bd14623ef454f72a6546594f4f2b6189294c963976d27fcc8b426cf8',16384),
 'readback':('.poisson-shap/retained-verification-single-thread.json','f6bbeefa5bbb2b975cf8e05a59bb668d8d4a7195c92b8bc65dc492a1dd31bae1',16384),
 'reference':(BASE+'cs-reference-v1/reference-manifest.json','8ea062edd7f0d1ff7e44bb3580088f85c34c4d81339ca1ba1cac455c28ccd8dc',16384),
 'binding':(BASE+'cs-reference-v1/local-binding.json','95edefade42f10fda1b06bce395bc446fcc7c8f76e2316c68fb0a7337b569c64',65536),
 'capture':(OLD+'capture-manifest.json','656baf475b84a10d56471d61887efdc435cca752e6283637cf393eae214e0e38',16384),
 'provenance':(OLD+'training-capture.json','50da3e9dcc3a6dc86fbf640c4af21ad72bd6017ec1194809a5b9946d01678617',16384)}


def matrix(value,n):
    require(isinstance(value,list) and len(value)==n)
    for row in value:vector(row,2)


def hash_value(value):require(isinstance(value,str) and len(value)==64 and all(c in '0123456789abcdef' for c in value))


def errors(values):
    require(isinstance(values,dict) and values)
    for value in values.values():require(finite(value) and 0<=value<=ATOL)


def project(data,record):
    l,g,c,p,r,a,b,cap,t=[data[k] for k in ('local','global','computation','process','readback','reference','binding','capture','provenance')]
    require(record['record_id']==RECORD and record['execution_id']==EXECUTION and record['content_sha256']==DOCUMENT)
    doc=record['document'];require(digest(doc)==DOCUMENT and doc['execution_id']==EXECUTION and doc['evidence_kind']=='selected_model_execution')
    inp=doc['input'];names=inp['feature_names'];values=inp['feature_values']
    expected_names=list(FEATURES)+['home_shots_avg_5','home_shots_on_target_avg_5','home_opponent_adjusted_ppg_5','away_shots_avg_5','away_shots_on_target_avg_5','away_opponent_adjusted_ppg_5']
    require(names==expected_names and len(values)==27 and all(v is None or finite(v) for v in values))
    projected=dict(zip(names,values,strict=True));cs_values=[projected[n] for n in CS]
    require(l['schema_version']=='poisson-local-shap-v1' and g['schema_version']=='poisson-global-shap-v1')
    require(l['record_id']==b['record_id']==RECORD and l['execution_id']==b['execution_id']==EXECUTION and l['saved_document_sha256']==b['document_sha256']==DOCUMENT)
    require(b['match_id']==doc['fixture']['provider_match_id']==record['provider_match_id'] and b['configuration_version']==inp['configuration_version']
        and b['dataset_version']==inp['dataset_version'] and l['input_revision']==b['input_revision']==inp['revision']
        and l['raw_input_sha256']==b['raw_input_sha256']==digest(inp) and l['recorded_feature_snapshot_sha256']==b['recorded_feature_snapshot_sha256']==inp['feature_snapshot_sha256'])
    require(l['raw_feature_names_snapshot']==b['feature_names']==names and l['raw_feature_values_snapshot']==b['feature_values']==values
        and l['cs_feature_values']==b['cs_feature_values']==cs_values and b['cs_feature_names']==list(CS)
        and l['missing_features']==b['missing_features']==inp['missing_features']==[n for n,v in zip(names,values,strict=True) if v is None])
    require(doc['models']['goals']=={'model_id':MODEL,'artifact_sha256':MODEL_SHA,'artifact_evidence':'authenticated_at_execution','processing':'raw','source':'poisson_and_poisson_derived'})
    task=doc['preview']['tasks']['goals'];output=task['output']
    require(task['status']=='computed' and task['model_id']==MODEL and task['processing']=='raw' and output['origin']=='selected_poisson_role'
        and output['calibration']=='none' and output['derived_wdl_origin']==output['derived_ou_origin']=='poisson_derived')
    saved=[output['expected_home_goals'],output['expected_away_goals']];vector(saved,2);require(all(v>0 for v in saved))
    require(l['saved_goals_output_unchanged']==b['saved_goals_output']==output and l['saved_goals_output_sha256']==b['saved_goals_output_sha256']==digest(output)
        and l['saved_rates_unchanged']==b['saved_rates']==saved and b['target_order']==TARGETS)
    require(c['schema_version']=='poisson-shap-computation-v1' and c['state']=='completed' and c['model_components_loaded']==['goals'] and c['wdl_ou_artifacts_opened'] is False
        and c['model_load_attempts']==1 and c['shap_explainer_instances']==2 and c['shap_calls']==4 and c['local_rows_per_target']==1 and c['global_rows_per_target']==3040
        and c['explained_row_target_outputs']==6082 and c['fitted_transform_calls']==8 and c['pipeline_predict_calls']==4 and c['new_capture'] is False
        and c['estimator_preprocessor_fit_calls']==c['provider_requests']==c['database_operations']==c['prospective_predictions_generated']==0
        and c['absolute_tolerance']==ATOL and c['relative_tolerance']==0)
    require(c['versions']['shap']=='0.48.0' and c['numba_num_threads']==1 and all(pool['num_threads']==1 for pool in c['threadpools']))
    require(c['files']['local-explanation.json']==FILES['local'][1] and c['files']['global-summary.json']==FILES['global'][1])
    for target in TARGETS:require(c['target_counts'][target]=={'fitted_transform_calls':4,'pipeline_predict_calls':2,'shap_batches':2,'explainer_instances':1})
    require(p['close_confirmed'] is True and p['cleanup_pending'] is False and len(p['records'])==1)
    process=p['records'][0];require(process['cleanup_confirmed'] is True and process['cleanup_errors']==[] and process['exit_code']==0
        and finite(process['elapsed_seconds']) and 0<process['elapsed_seconds']<=120 and process['lineage_confirmed'] is True
        and process['worker_pid']==c['worker_pid'] and process['owned_root_pid']==c['worker_parent_pid']==process['worker_parent_pid'])
    require([x['action'] for x in process['actions']]==['spawn_owned_child','pipes_reaped_exit_confirmed','tracking_released_after_reap','close','close_result'])
    require(r['schema_version']=='poisson-shap-retained-readback-v1' and r['retained_readback']=='passed' and r['allow_pickle'] is False
        and r['model_loads']==r['shap_calls']==0 and r['rows']==3040 and r['raw_features']==25 and r['transformed_channels']==50 and r['target_order']==TARGETS
        and r['worker_pid']==c['worker_pid'] and r['owned_root_pid']==process['owned_root_pid'] and r['cleanup_confirmed'] is True
        and r['absolute_tolerance']==ATOL and r['relative_tolerance']==0)
    require(all(pool['num_threads']==1 for pool in r['threadpools']))
    errors({'aggregation':r['global_aggregation_error'],'saved_rate':r['saved_rate_max_abs_difference']})
    for scope in ('local','global'):
        for target in TARGETS:errors(r['residuals'][scope][target])
    require(cap['state']=='captured' and cap['rows']==t['rows']==3040 and cap['files']['training-capture.json']==FILES['provenance'][1]
        and t['labels_opened'] is False and t['mixed_season_loader_called'] is False)
    require(a['schema_version']=='poisson-cs-derived-reference-v1' and a['state']=='derived' and a['rows']==3040 and a['new_capture'] is False
        and a['labels_opened'] is False and a['later_rows_opened'] is False and a['whole_source_hash_reverified'] is False
        and a['source_capture_manifest_sha256']==FILES['capture'][1] and a['source_member_hashes']==cap['files']
        and a['files']['local-binding.json']==FILES['binding'][1] and a['files']['training-roster.json']==cap['files']['training-roster.json']
        and a['roster_sha256']==t['roster_sha256'] and a['source_c_operands_sha256']==t['operands_sha256'] and a['saved_document_sha256']==DOCUMENT)
    seasons=[f'{y}/{str(y+1)[-2:]}' for y in range(2015,2023)]
    require(a['seasons']==t['seasons']==seasons)
    for source in t['sources'].values():require(source['whole_file_hash_reverified'] is False and source['later_rows_read']==source['read_ahead_bytes']==0
        and source['rows']==3040 and source['season_counts']==dict.fromkeys(seasons,380))
    mapping=[{'feature':n,'value_channel':i,'missing_channel':i+25} for i,n in enumerate(CS)]
    for v,scope in ((l,'local'),(g,'global')):
        require(v['task']=='goals' and v['model_id']==MODEL and v['model_artifact_sha256']==MODEL_SHA and v['target_order']==TARGETS and v['output_scale']=='log_expected_goals'
            and v['raw_feature_names']==list(CS) and v['transformed_channel_names']==list(CS)+[n+'__missing' for n in CS] and v['feature_mapping']==mapping
            and v['method']=='shap.LinearExplainer' and v['shap_version']=='0.48.0' and v['link']=='identity' and v['masker']=='shap.maskers.Independent'
            and v['masker_max_samples_per_target']==3040 and v['masker_actual_rows_per_target']==dict.fromkeys(TARGETS,3040) and v['masker_equals_all_reference_rows_per_target'] is True
            and v['capture_manifest_sha256']==FILES['capture'][1] and v['derived_reference_manifest_sha256']==FILES['reference'][1]
            and v['training_roster_sha256']==a['roster_sha256'] and v['cs_operands_sha256']==a['cs_operands_sha256']
            and v['feature_config_sha256']==a['feature_config_sha256']==b['feature_config_sha256']==t['feature_config_sha256']
            and v['selection_manifest_sha256']==a['selection_manifest_sha256']==t['selection_manifest_sha256']
            and v['post_hoc'] is True and instant(v['computed_at_utc'])==instant(c['completed_at_utc'])
            and instant(process['started_at_utc'])<=instant(v['started_at_utc'])<=instant(v['computed_at_utc'])<=instant(process['exited_at_utc']))
        require(v['verification']==c['residuals'][scope])
        for flag in ('publishable','predictions_available','strict_snapshot_passed'):require(v[flag] is False and doc[flag] is False)
        vector(v['baselines'],2)
        for target in TARGETS:
            hash_value(v['preprocessing_sha256'][target]);hash_value(v['background_sha256'][target])
            require(v['background_sha256'][target]==v['masker_background_sha256'][target])
            checks=v['verification'][target];require(checks['passed'] is True and checks['absolute_tolerance']==ATOL and checks['relative_tolerance']==0)
            errors({k:checks[k] for k in ('formula_max_abs_error','baseline_max_abs_error','max_abs_grouping_residual','max_abs_additivity_residual',
                'rate_reconstruction_max_abs_error','pipeline_predict_max_abs_error','reconstructed_pipeline_max_abs_error')})
        for key in ('preprocessing_sha256','background_sha256','runtime_lock_sha256','observed_equality'):require(v[key]==l[key])
    errors({target:l['verification'][target]['saved_rate_max_abs_error'] for target in TARGETS})
    require(l['original_generated_at_utc']==b['original_generated_at_utc']==doc['preview']['completed_at_utc']
        and instant(l['original_saved_at_utc'])==instant(b['original_saved_at_utc'])==instant(record['saved_at_utc'])
        and instant(l['original_generated_at_utc'])<=instant(record['saved_at_utc'])<instant(l['computed_at_utc'])
        and instant(cap['captured_at_utc'])<=instant(a['derived_at_utc'])<=instant(process['started_at_utc']))
    matrix(l['transformed_values'],50);matrix(l['channels'],50);matrix(l['grouped'],25)
    for key in ('scores','reconstructed_scores','rates','selected_rates','residuals'):vector(l[key],2)
    for i,value in enumerate(cs_values):
        require(l['transformed_values'][i+25]==[int(value is None)]*2)
        for j in range(2):require(abs(l['grouped'][i][j]-l['channels'][i][j]-l['channels'][i+25][j])<=ATOL)
    for j in range(2):
        require(abs(l['baselines'][j]+math.fsum(f[j] for f in l['grouped'])-l['scores'][j])<=ATOL
            and abs(l['scores'][j]-l['reconstructed_scores'][j])<=ATOL and l['baselines'][j]==g['baselines'][j]
            and abs(l['residuals'][j]-(l['reconstructed_scores'][j]-l['scores'][j]))<=ATOL)
        rate=math.exp(l['reconstructed_scores'][j]);require(finite(rate) and rate>0 and l['rates'][j]>0 and l['selected_rates'][j]>0
            and abs(rate-l['rates'][j])<=ATOL and abs(rate-l['selected_rates'][j])<=ATOL and abs(rate-saved[j])<=ATOL)
    observed=l['observed_equality'];require(observed==r['preprocessing_equality'] and observed['preprocessor_objects_distinct'] is True
        and observed['preprocessing_summaries_equal']==(l['preprocessing_sha256'][TARGETS[0]]==l['preprocessing_sha256'][TARGETS[1]])
        and observed['transformed_backgrounds_equal']==(l['background_sha256'][TARGETS[0]]==l['background_sha256'][TARGETS[1]])
        and observed['transformed_local_inputs_equal']==all(row[0]==row[1] for row in l['transformed_values']))
    matrix(g['importance'],25)
    require(all(v>=0 for row in g['importance'] for v in row) and g['rows']==3040 and g['seasons']==seasons
        and g['recorded_first_match_date']=='2015-08-08' and g['recorded_last_match_date']=='2023-05-28' and g['background_and_explained_cohort_same'] is True
        and g['cohort']=='training_only_retrospective_model_behavior' and g['aggregation']=='mean(abs(phi_value + phi_missing)) per feature and independent home/away log-rate target'
        and g['performance_claim'] is False and g['label_data_used'] is False)
    return {'model_id':MODEL,'model_sha256':MODEL_SHA,'preprocessing_sha256':l['preprocessing_sha256'],'background_sha256':l['background_sha256'],
        'reference_manifest_sha256':FILES['reference'][1],'cs_operands_sha256':a['cs_operands_sha256'],'training_roster_sha256':a['roster_sha256'],
        'method':'shap.LinearExplainer','shap_version':'0.48.0','masker':'Independent','link':'identity','target_order':TARGETS,'output_scale':'log_expected_goals',
        'computed_at_utc':l['computed_at_utc'],'absolute_tolerance':ATOL,
        'local':{'execution_id':EXECUTION,'document_sha256':DOCUMENT,'input_revision':l['input_revision'],'raw_input_sha256':l['raw_input_sha256'],
            'snapshot_sha256':l['recorded_feature_snapshot_sha256'],'generated_at_utc':l['original_generated_at_utc'],'saved_at_utc':l['original_saved_at_utc'],
            'saved_goals_output_sha256':l['saved_goals_output_sha256'],'baselines':l['baselines'],'scores':l['scores'],'reconstructed_scores':l['reconstructed_scores'],
            'saved_rates':saved,'reconstructed_rates':l['rates'],'features':[{'name':n,'value':cs_values[i],'missing':cs_values[i] is None,'contributions':l['grouped'][i]} for i,n in enumerate(CS)]},
        'global':{'rows':3040,'seasons':seasons,'first_match_date':g['recorded_first_match_date'],'last_match_date':g['recorded_last_match_date'],
            'aggregation':g['aggregation'],'features':[{'name':n,'importance':g['importance'][i]} for i,n in enumerate(CS)]},
        'limitations':['Captured training prefixes and retained metadata support the cohort; original training membership is not independently authenticated.',
            'Recorded original whole-source hashes were not reverified. Training match dates are not publication times.',
            'Independent masking breaks feature dependencies. Contributions are not causal effects, additive goals or probability percentage points.',
            'Global magnitudes describe training-only model behavior, not direction or predictive performance. Derived WDL, O/U and scoreline probabilities are not explained.']}


class EvidenceError(ValueError):
    def __init__(self,code):self.code=code


class PoissonShapDisplayService:
    def __init__(self,root=None,*,expected_hashes=None):
        self.root=Path(root) if root is not None else Path(__file__).resolve().parents[4]
        self.pins={k:v[1] for k,v in FILES.items()} if expected_hashes is None else dict(expected_hashes)
        if set(self.pins)!=set(FILES):raise ValueError('INVALID_POISSON_EXPLANATION_PINS')

    def read(self,key):
        path=self.root
        for part in (None,*Path(FILES[key][0]).parts):
            if part is not None:path=path/part
            info=path.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info,'st_file_attributes',0)&0x400:raise OSError()
        require(stat.S_ISREG(info.st_mode));limit=FILES[key][2]
        with path.open('rb') as stream:raw=stream.read(limit+1)
        if len(raw)>limit:raise EvidenceError('EVIDENCE_TOO_LARGE')
        if sha(raw)!=self.pins[key]:raise EvidenceError('EVIDENCE_CHANGED')
        value=json.loads(raw.decode('utf-8'),object_pairs_hook=unique,parse_constant=reject,parse_float=strict_number)
        require(isinstance(value,dict));return value

    def status(self,record_id,history):
        result={'schema_version':'retained-poisson-shap-display-v1','record_id':record_id,'state':'unavailable','reason_code':None,
            'mode':'development_preview','publishable':False,'predictions_available':False,'strict_snapshot_passed':False,'explanation':None}
        if not history.enabled:result.update(state='disabled',reason_code='DEVELOPMENT_MODE_DISABLED');return result
        if record_id!=RECORD:result['reason_code']='EXPLANATION_NOT_RETAINED';return result
        try:projected=project({k:self.read(k) for k in FILES},history.detail(record_id))
        except FileNotFoundError:result['reason_code']='EVIDENCE_MISSING'
        except EvidenceError as error:result['reason_code']=error.code
        except OSError:result['reason_code']='EVIDENCE_UNREADABLE'
        except (ValueError,TypeError,KeyError,AttributeError,OverflowError,RecursionError):result['reason_code']='EVIDENCE_INCONSISTENT'
        except Exception:result['reason_code']='SAVED_RECORD_UNAVAILABLE'
        else:result.update(state='available',explanation=projected)
        return result


router=APIRouter(dependencies=[Depends(require_admin)])


@router.get('/api/v1/development-previews/{record_id}/poisson-explanation')
def explanation(request:Request,record_id:UUID):
    if request.query_params:return JSONResponse({'error':'INVALID_EXPLANATION_QUERY'},status_code=400)
    return request.app.state.poisson_shap_display.status(str(record_id),request.app.state.development_history)
