"""Pinned retained WDL explanations. Standard library only; no execution imports."""
from datetime import datetime,timezone
import hashlib
import json
import math
from pathlib import Path
import stat
from uuid import UUID

from fastapi import APIRouter,Depends,Request
from fastapi.responses import JSONResponse
from .admin_auth import require_admin

RECORD='0e518674-423a-45b4-9a5c-7214062a82d8'
EXECUTION='7bb73712-24e1-4ad0-9301-2645e932bf82'
DOCUMENT='80bb0d4c1742643c8bc1ea4e34026ceae416b9ced9724df0e01e5469b0ad63b8'
MODEL='lr_wdl_C_raw'
MODEL_SHA='9f649f2102727bf7ce6d3df7e79df2ea1e580e8c47abc240ac7dc67c87b274a2'
BACKGROUND='3b555b376f0244757b085b8e780ce291a2be614b4ba3366de1a54c118e344359'
FEATURES=('home_form_ppg_5','home_goals_for_avg_5','home_goals_against_avg_5','home_venue_ppg_5',
 'home_venue_goals_for_avg_5','home_venue_goals_against_avg_5','home_season_ppg','home_rest_days_epl',
 'home_opponent_strength_avg_5','away_form_ppg_5','away_goals_for_avg_5','away_goals_against_avg_5',
 'away_venue_ppg_5','away_venue_goals_for_avg_5','away_venue_goals_against_avg_5','away_season_ppg',
 'away_rest_days_epl','away_opponent_strength_avg_5','form_ppg_diff','season_ppg_diff','rest_days_epl_diff')
FILES={'local':('wdl-explanation-v1/local-explanation.json','9713809f3fe79d195ea0e0fdc5f6f548abd71de0dcaf707f9a129d4c878b6cac'),
 'global':('wdl-explanation-v1/global-summary.json','95ebe937f7462938c9fb7a0e6d802095e2503ebffaba5fb43752065d2162859a'),
 'computation':('wdl-explanation-v1/computation.json','7692769edadea4d9749514f5579b7476fa4201cbc2aed8bff7eda9e7261e1bd0'),
 'process':('wdl-explanation-v1/process.json','561a63edc7c814e44f8ffbcbe0e2023080f95a1f4e98e93b0c8de654072d3f4a'),
 'capture':('training-reference-v2/capture-manifest.json','656baf475b84a10d56471d61887efdc435cca752e6283637cf393eae214e0e38'),
 'provenance':('training-reference-v2/training-capture.json','50da3e9dcc3a6dc86fbf640c4af21ad72bd6017ec1194809a5b9946d01678617'),
 'binding':('training-reference-v2/local-binding.json','d0760c28491533f5d9aa5dd6c643b36c331c1181c90ada42ba3535e9e4b2d2fa')}
MAX_BYTES=65536
ATOL=1e-10


class Invalid(ValueError):pass


def require(value):
    if not value:raise Invalid()


def sha(raw):return hashlib.sha256(raw).hexdigest()


def digest(value):return sha(json.dumps(value,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode())


def finite(v):return type(v) in (int,float) and math.isfinite(v)


def instant(v):
    require(isinstance(v,str));d=datetime.fromisoformat(v.replace('Z','+00:00'));require(d.utcoffset() is not None);return d


def vector(v,n):require(isinstance(v,list) and len(v)==n and all(finite(x) for x in v))


def matrix(v,n):
    require(isinstance(v,list) and len(v)==n)
    for row in v:vector(row,3)


def unique(pairs):
    result={}
    for k,v in pairs:require(k not in result);result[k]=v
    return result


def reject(_):raise Invalid()


def strict_number(v):
    value=float(v);require(math.isfinite(value));return value


def project(data,record):
    """Validate retained summaries; never read arrays or recompute SHAP."""
    l,g,c,p,a,t,b=[data[k] for k in ('local','global','computation','process','capture','provenance','binding')]
    require(record['record_id']==RECORD and record['execution_id']==EXECUTION and record['content_sha256']==DOCUMENT)
    doc=record['document'];require(digest(doc)==DOCUMENT and doc['execution_id']==EXECUTION and doc['evidence_kind']=='selected_model_execution')
    require(l['schema_version']=='wdl-local-shap-v1' and g['schema_version']=='wdl-global-shap-v1')
    require(l['record_id']==b['record_id']==RECORD and l['execution_id']==b['execution_id']==EXECUTION
        and l['saved_document_sha256']==b['document_sha256']==DOCUMENT)
    require(l['input_revision']==b['input_revision']==doc['input']['revision'] and l['raw_input_sha256']==b['raw_input_sha256']==digest(doc['input'])
        and l['recorded_feature_snapshot_sha256']==b['recorded_feature_snapshot_sha256']==doc['input']['feature_snapshot_sha256'])
    require(l['raw_feature_names_snapshot']==b['feature_names']==doc['input']['feature_names'] and len(doc['input']['feature_names'])==27
        and l['raw_feature_values_snapshot']==b['feature_values']==doc['input']['feature_values'] and len(doc['input']['feature_values'])==27
        and all(v is None or finite(v) for v in doc['input']['feature_values']))
    require(l['missing_features']==b['missing_features']==doc['input']['missing_features']==[n for n,v in zip(doc['input']['feature_names'],doc['input']['feature_values'],strict=True) if v is None])
    require(doc['models']['wdl']=={'model_id':MODEL,'artifact_sha256':MODEL_SHA,'artifact_evidence':'authenticated_at_execution','processing':'raw','source':'selected_classifier'})
    require(c['state']=='completed' and c['model_load_attempts']==1 and c['shap_calls']==2 and c['local_rows']==1 and c['global_rows']==3040
        and c['model_components_loaded']==['wdl'] and c['ou_poisson_artifacts_opened'] is False
        and c['fit_calls']==c['provider_requests']==c['database_operations']==c['prospective_predictions_generated']==0)
    require(p['close_confirmed'] is True and p['cleanup_pending'] is False and len(p['records'])==1)
    process=p['records'][0];require(process['cleanup_confirmed'] is True and process['cleanup_errors']==[] and finite(process['elapsed_seconds']) and 0<process['elapsed_seconds']<=120)
    require(a['state']=='captured' and a['rows']==t['rows']==3040 and t['labels_opened'] is False and t['mixed_season_loader_called'] is False)
    require(a['files']['training-capture.json']==FILES['provenance'][1] and a['files']['local-binding.json']==FILES['binding'][1])
    require(c['files']['local-explanation.json']==FILES['local'][1] and c['files']['global-summary.json']==FILES['global'][1])
    seasons=[f'{y}/{str(y+1)[-2:]}' for y in range(2015,2023)]
    mapping=[{'feature':n,'value_channel':i,'missing_channel':i+21} for i,n in enumerate(FEATURES)]
    for value in (l,g):
        require(value['model_id']==MODEL and value['model_artifact_sha256']==MODEL_SHA and value['task']=='wdl'
            and value['class_order']==['H','D','A'] and value['class_code_mapping']=={'0':'H','1':'D','2':'A'}
            and value['raw_feature_names']==list(FEATURES) and value['transformed_channel_names']==list(FEATURES)+[n+'__missing' for n in FEATURES]
            and value['feature_mapping']==mapping and value['method']=='shap.LinearExplainer' and value['shap_version']=='0.48.0'
            and value['masker']=='shap.maskers.Independent' and value['link']=='identity' and value['feature_perturbation']=='interventional'
            and value['output_scale']=='dimensionless_multinomial_class_score' and value['background_sha256']==value['masker_background_sha256']==BACKGROUND
            and value['masker_actual_rows']==value['masker_max_samples']==3040 and value['masker_equals_all_reference_rows'] is True
            and value['capture_manifest_sha256']==FILES['capture'][1] and value['training_roster_sha256']==t['roster_sha256']
            and value['training_operands_sha256']==t['operands_sha256'] and value['post_hoc'] is True)
        for flag in ('predictions_available','publishable','strict_snapshot_passed'):require(value[flag] is False and doc[flag] is False)
        v=value['verification'];require(v['passed'] is True and v['absolute_tolerance']==ATOL and v['relative_tolerance']==0)
        for k in ('formula_max_abs_error','baseline_max_abs_error','max_abs_additivity_residual','max_abs_grouping_residual'):
            require(finite(v[k]) and 0<=v[k]<=ATOL)
        vector(value['baselines'],3)
        require(instant(value['computed_at_utc'])==instant(c['completed_at_utc']))
    for k in ('preprocessing_sha256','feature_config_sha256','selection_manifest_sha256','runtime_lock_sha256','transformed_operands_artifact_sha256'):
        require(l[k]==g[k] and isinstance(l[k],str) and len(l[k])==64)
    require(l['feature_config_sha256']==b['feature_config_sha256']==t['feature_config_sha256'])
    require(l['original_generated_at_utc']==doc['preview']['completed_at_utc'] and instant(l['original_saved_at_utc'])==instant(record['saved_at_utc'])
        and instant(l['computed_at_utc'])>instant(l['original_generated_at_utc']) and l['raw_feature_names_snapshot'][:21]==list(FEATURES))
    matrix(l['channel_contributions'],42);matrix(l['grouped_contributions'],21)
    vector(l['scores'],3);vector(l['reconstructed_scores'],3);vector(l['transformed_values'],42)
    for i in range(21):
        require(l['transformed_values'][i+21]==int(doc['input']['feature_values'][i] is None))
        for j in range(3):require(abs(l['channel_contributions'][i][j]+l['channel_contributions'][i+21][j]-l['grouped_contributions'][i][j])<=ATOL)
    for j in range(3):require(abs(l['baselines'][j]+math.fsum(r[j] for r in l['grouped_contributions'])-l['scores'][j])<=ATOL and abs(l['reconstructed_scores'][j]-l['scores'][j])<=ATOL and l['baselines'][j]==g['baselines'][j])
    task=doc['preview']['tasks']['wdl'];require(task['status']=='computed' and task['model_id']==MODEL and task['processing']=='raw')
    output=task['output'];require(output['labels']==['H','D','A'] and output['calibration']=='none' and output['component_ids']==[MODEL] and output['origin']=='selected_classifier_role')
    probabilities=output['probabilities'];vector(probabilities,3)
    require(probabilities==l['saved_probabilities_unchanged'] and all(0<=v<=1 for v in probabilities) and abs(math.fsum(probabilities)-1)<=1e-6)
    weights=[math.exp(s-max(l['scores'])) for s in l['scores']]
    require(max(abs(w/math.fsum(weights)-v) for w,v in zip(weights,probabilities,strict=True))<=1e-6)
    matrix(g['importance'],21);require(all(v>=0 for row in g['importance'] for v in row))
    require(g['rows']==3040 and g['seasons']==t['seasons']==seasons and g['cohort']=='training_only_retrospective_model_behavior'
        and g['recorded_first_match_date']=='2015-08-08' and g['recorded_last_match_date']=='2023-05-28'
        and g['aggregation']=='mean(abs(phi_value + phi_missing)) per feature and H/D/A class'
        and g['background_and_explained_cohort_same'] is True and g['label_data_used'] is False and g['performance_claim'] is False)
    for source in t['sources'].values():require(source['later_rows_read']==source['read_ahead_bytes']==0 and source['whole_file_hash_reverified'] is False and source['rows']==3040 and source['season_counts']==dict.fromkeys(seasons,380))
    return {'model_id':MODEL,'model_sha256':MODEL_SHA,'preprocessing_sha256':l['preprocessing_sha256'],'background_sha256':BACKGROUND,
        'method':'shap.LinearExplainer','shap_version':'0.48.0','masker':'Independent','link':'identity','class_order':['H','D','A'],
        'output_scale':l['output_scale'],'computed_at_utc':l['computed_at_utc'],'absolute_tolerance':ATOL,
        'local':{'execution_id':EXECUTION,'document_sha256':DOCUMENT,'input_revision':l['input_revision'],'raw_input_sha256':l['raw_input_sha256'],
            'generated_at_utc':l['original_generated_at_utc'],'saved_at_utc':l['original_saved_at_utc'],'baselines':l['baselines'],'scores':l['scores'],
            'features':[{'name':n,'value':doc['input']['feature_values'][i],'missing':doc['input']['feature_values'][i] is None,'contributions':l['grouped_contributions'][i]} for i,n in enumerate(FEATURES)]},
        'global':{'rows':3040,'seasons':seasons,'first_match_date':g['recorded_first_match_date'],'last_match_date':g['recorded_last_match_date'],
            'aggregation':g['aggregation'],'features':[{'name':n,'importance':g['importance'][i]} for i,n in enumerate(FEATURES)]},
        'limitations':['Captured ordered training prefixes and aligned split metadata; original training membership is not independently authenticated.',
            'Recorded whole-file hashes were not reverified. Dates are training match dates, not publication times.',
            'Independent masking breaks feature dependencies. Contributions are not causal effects or probability percentage points.',
            'Global magnitudes describe training-only retrospective model behavior, not direction or predictive performance.']}


class ShapDisplayService:
    def __init__(self,root=None,*,expected_hashes=None):
        self.root=Path(root) if root is not None else Path(__file__).resolve().parents[4]/'.runtime/wdl-shap-20261023/evidence'
        # Test injection only; no environment/request path or pin overrides.
        self.pins={k:v[1] for k,v in FILES.items()} if expected_hashes is None else dict(expected_hashes)
        if set(self.pins)!=set(FILES):raise ValueError('INVALID_EXPLANATION_PINS')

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
        result={'schema_version':'retained-wdl-shap-display-v1','record_id':record_id,'state':'unavailable','reason_code':None,
            'mode':'development_preview','publishable':False,'predictions_available':False,'strict_snapshot_passed':False,
            'ou_explanation':'unavailable','poisson_explanation':'unavailable','explanation':None}
        if not history.enabled:result.update(state='disabled',reason_code='DEVELOPMENT_MODE_DISABLED');return result
        if record_id!=RECORD:result['reason_code']='EXPLANATION_NOT_RETAINED';return result
        try:
            data={k:self.read(k) for k in FILES}
            record=history.detail(record_id)
            # Fixed adopted hashes are also checked inside project bindings.
            projected=project(data,record)
        except FileNotFoundError:result['reason_code']='EVIDENCE_MISSING'
        except EvidenceError as error:result['reason_code']=error.code
        except OSError:result['reason_code']='EVIDENCE_UNREADABLE'
        except (ValueError,TypeError,KeyError,AttributeError,OverflowError,RecursionError):result['reason_code']='EVIDENCE_INCONSISTENT'
        except Exception:result['reason_code']='SAVED_RECORD_UNAVAILABLE'
        else:result.update(state='available',explanation=projected)
        return result


class EvidenceError(ValueError):
    def __init__(self,code):self.code=code


router=APIRouter(dependencies=[Depends(require_admin)])


@router.get('/api/v1/development-previews/{record_id}/wdl-explanation')
def explanation(request:Request,record_id:UUID):
    if request.query_params:return JSONResponse({'error':'INVALID_EXPLANATION_QUERY'},status_code=400)
    return request.app.state.wdl_shap_display.status(str(record_id),request.app.state.development_history)
