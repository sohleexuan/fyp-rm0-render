"""Explicit offline OU-only post-hoc computation; never registered in an app."""
from collections import Counter
from contextlib import ExitStack
import csv
from datetime import date
import io
import os
from pathlib import Path
import sys
from unittest.mock import patch

from .wdl_shap_capture import (N,SEASONS,DOCUMENT_SHA,FEATURE_SHA,MANIFEST_SHA,metadata,bind_document,
    bounded,strict_json,sha,digest,canonical,write_json,check,utc)
from .wdl_shap_worker import verify_capture,versions,array_digest,event

MODEL_ID='lr_ou_C_sigmoid'
MODEL_SHA='3b6de29f29c7ec74dbea7c2da5957f9e1b75061738ce0e3ba31c172e387ba7e9'
MODEL_PATH='artifacts/increment2-v1/validation-selection-v1-review/ou.joblib'
CAPTURE_SHA='656baf475b84a10d56471d61887efdc435cca752e6283637cf393eae214e0e38'


def reference(root,original):
    directory=root/'.runtime/wdl-shap-20261023/evidence/training-reference-v2'
    capture=verify_capture(directory,CAPTURE_SHA)
    manifest,spec,recorded=metadata(original)
    selected=manifest['selected_components']['ou']
    check(selected['id']==MODEL_ID and selected['feature_set']=='C' and selected['variant']=='sigmoid'
        and selected['family']=='lr' and manifest['artifact_hashes']['ou']==MODEL_SHA
        and manifest['output_orders']['ou']==[0,1] and manifest['feature_columns']['ou']==spec['feature_sets']['C'],'OU_SELECTION_MISMATCH')
    p=strict_json(bounded(directory/'training-capture.json'))
    roster=strict_json(bounded(directory/'training-roster.json',1048576))
    operands=strict_json(bounded(directory/'training-operands.json',8*1024*1024))
    check(p['rows']==roster['rows']==operands['rows']==N and p['seasons']==roster['seasons']==list(SEASONS)
        and digest(roster)==p['roster_sha256'] and digest(operands)==p['operands_sha256'],'OU_REFERENCE_BINDING')
    items=roster['items'];ids=[r['match_id'] for r in items]
    check(len(items)==len(set(ids))==len(operands['values'])==N and ids==operands['match_ids']
        and operands['feature_names']==spec['feature_sets']['C'] and operands['missing_representation'] is None,'OU_REFERENCE_COLUMNS')
    check(Counter(r['season'] for r in items)==dict.fromkeys(SEASONS,380)
        and all(r['split']=='train' and date.fromisoformat(r['match_date']).isoformat()==r['match_date'] for r in items)
        and [(r['season'],r['match_date'],r['match_id']) for r in items]==sorted((r['season'],r['match_date'],r['match_id']) for r in items)
        and items[0]['match_date']=='2015-08-08' and items[-1]['match_date']=='2023-05-28','OU_REFERENCE_ROSTER')
    # Only retained captured prefixes are parsed. Original mixed CSVs are never opened.
    rows=list(csv.DictReader(io.StringIO(bounded(directory/'features-prefix.csv',2*1024*1024).decode('utf-8-sig'))))
    splits=list(csv.DictReader(io.StringIO(bounded(directory/'splits-prefix.csv',1048576).decode('utf-8-sig'))))
    check(len(rows)==len(splits)==N,'OU_REFERENCE_PREFIX_COUNT')
    import math
    for f,s,r,values in zip(rows,splits,items,operands['values'],strict=True):
        check(all(f[k]==s[k]==r[k] for k in ('match_id','season','match_date')) and s['split']==r['split']=='train','OU_REFERENCE_ALIGNMENT')
        check(len(values)==21 and all(v is None or type(v)in(int,float) and math.isfinite(v) for v in values)
            and values==[None if f[n]=='' else float(f[n]) for n in operands['feature_names']],'OU_REFERENCE_VALUES_OR_MISSINGNESS')
    for source in p['sources'].values():check(source['whole_file_hash_reverified'] is False and source['later_rows_read']==0,'OU_REFERENCE_PROVENANCE')
    doc=strict_json(bounded(directory/'saved-server-document.json'));envelope=strict_json(bounded(directory/'saved-record-envelope.json'))
    bound=bind_document(doc,envelope,spec,recorded['configuration.json'])
    check(digest(doc)==DOCUMENT_SHA and sha(bounded(original/'data/processed/increment1-v1/configuration.json'))==recorded['configuration.json'],'OU_SAVED_CONFIGURATION')
    # Compare retained previous delivery too; never query a database.
    check(digest(strict_json(bounded(root/'.fr3-selected-preview/live-1-server-document.json')))==DOCUMENT_SHA,'OU_SAVED_DOCUMENT_CHANGED')
    check(doc['models']['ou']=={'model_id':MODEL_ID,'artifact_sha256':MODEL_SHA,'artifact_evidence':'authenticated_at_execution','processing':'sigmoid','source':'selected_classifier'},'OU_SAVED_MODEL_BINDING')
    task=doc['preview']['tasks']['ou'];result=task['output']
    check(task['status']=='computed' and task['model_id']==MODEL_ID and task['processing']=='sigmoid'
        and result['task']=='ou' and result['labels']==['Under','Over'] and result['calibration']=='sigmoid'
        and result['component_ids']==['lr_ou_C_raw',MODEL_ID] and result['origin']=='selected_classifier_role','OU_SAVED_OUTPUT_BINDING')
    from .forecast_metrics import probabilities
    probabilities(result['probabilities'],2)
    bound['saved_probabilities']=result['probabilities']
    return manifest,spec,p,roster,operands,bound,capture


def load_ou(original,manifest,output):
    raw=bounded(original/MODEL_PATH,5245)
    check(len(raw)==5245 and sha(raw)==MODEL_SHA==manifest['artifact_hashes']['ou'],'OU_ARTIFACT_DIGEST_MISMATCH')
    import joblib
    event(output,'ou_load_started',task='ou',bytes=len(raw),artifact_sha256=sha(raw))
    artifact=joblib.load(io.BytesIO(raw))
    event(output,'ou_deserialized',task='ou')
    from .model_runtime import inspect_graphs
    from .ou_shap_compute import inspect_target
    inspection=inspect_graphs({'ou':artifact},manifest)
    target=inspect_target(artifact)
    return artifact,inspection,target


def run(request):
    root=Path(request['root']).resolve();original=root.parent/'fyp';output=Path(request['output']).resolve()
    check(output.parent==(root/'.runtime/ou-shap-20261023/evidence').resolve() and output.is_dir()
        and request['capture_manifest_sha256']==CAPTURE_SHA,'OU_REQUEST_SCOPE')
    event(output,'started',worker_pid=os.getpid(),worker_parent_pid=os.getppid(),absolute_tolerance=1e-10,relative_tolerance=0)
    runtime=versions(root)
    manifest,spec,provenance,roster,operands,local,capture=reference(root,original)
    import numpy as np
    import pandas as pd
    import shap
    import numba
    from scipy.special import expit
    from sklearn.calibration import CalibratedClassifierCV,_SigmoidCalibration
    from sklearn.linear_model import LogisticRegression
    from sklearn.preprocessing import StandardScaler
    from sklearn.frozen import FrozenEstimator
    from epl_models.preprocessing import ModelPreprocessor
    from threadpoolctl import threadpool_limits,threadpool_info
    from .ou_shap_compute import build_explainer,explain,selected_output,OUTPUT_SCALE,ATOL,RTOL
    from .forecast_metrics import PROBABILITY_SUM_TOLERANCE
    def forbidden(*a,**k):raise RuntimeError('OU_FIT_FORBIDDEN')
    started=utc()
    with threadpool_limits(limits=1),ExitStack() as stack:
        guards=[stack.enter_context(patch.object(cls,method,side_effect=forbidden)) for cls,methods in
            ((ModelPreprocessor,('fit','fit_transform')),(StandardScaler,('fit','fit_transform')),
             (LogisticRegression,('fit',)),(CalibratedClassifierCV,('fit',)),(_SigmoidCalibration,('fit',)),(FrozenEstimator,('fit',))) for method in methods]
        artifact,inspection,target=load_ou(original,manifest,output)
        prep=artifact['base_pipeline'].named_steps['preprocess'];columns=spec['feature_sets']['C'];channels=list(prep.get_feature_names_out())
        check(channels==columns+[n+'__missing' for n in columns],'OU_TRANSFORM_MAPPING')
        raw=pd.DataFrame(operands['values'],columns=columns,dtype=float,index=pd.Index(operands['match_ids'],name='match_id'))
        local_map=dict(zip(local['feature_names'],local['feature_values'],strict=True))
        frame=pd.DataFrame([[local_map[n] for n in columns]],columns=columns,dtype=float)
        transform_before=digest(prep.summary())
        with patch.object(prep,'transform',wraps=prep.transform) as transforms:
            bg=prep.transform(raw);z=prep.transform(frame)
            check(bg.shape==(N,42) and z.shape==(1,42) and np.isfinite(bg).all() and np.isfinite(z).all()
                and np.array_equal(bg[:,21:],raw.isna().to_numpy(dtype=float))
                and np.array_equal(z[:,21:],frame.isna().to_numpy(dtype=float)),'OU_FITTED_TRANSFORM_INVALID')
            selected_local=selected_output(artifact,frame,z,target);selected_global=selected_output(artifact,raw,bg,target)
            transform_count=transforms.call_count
        explainer=build_explainer(target,bg,channels)
        before_bg=bg.copy();before_z=z.copy()
        event(output,'local_shap_started',rows=1,channels=42,target=OUTPUT_SCALE)
        local_result=explain(target,explainer,bg,z)
        event(output,'global_shap_started',rows=N,channels=42,target=OUTPUT_SCALE)
        global_result=explain(target,explainer,bg,bg)
        from .wdl_shap_compute import maximum_error
        for r,s in ((local_result,selected_local),(global_result,selected_global)):
            r['verification']['selected_affine_score_max_abs_error']=maximum_error(r['scores'][:,1],s['scores'],'OU_TARGET_MODEL_MISMATCH')
        over=float(expit(local_result['reconstructed_scores'][0,1]))
        probability_error=float(np.max(np.abs(np.array([1-over,over])-np.asarray(local['saved_probabilities']))))
        check(probability_error<=PROBABILITY_SUM_TOLERANCE,'OU_SAVED_PROBABILITY_MISMATCH')
        check(np.array_equal(bg,before_bg) and np.array_equal(z,before_z) and digest(prep.summary())==transform_before,'OU_OPERAND_OR_PREPROCESSOR_MUTATED')
        check(all(g.call_count==0 for g in guards),'OU_FIT_CALLED')
        pools=[{'user_api':p['user_api'],'num_threads':p['num_threads']} for p in threadpool_info()]
        check(all(p['num_threads']==1 for p in pools) and numba.get_num_threads()==1,'OU_THREAD_LIMIT')
    completed=utc()
    np.savez_compressed(output/'transformed-operands.npz',reference=bg,local=z,base_coefficients=target['base_coefficients'],
        base_intercept=np.array(target['base_intercept']),a=np.array(target['a']),b=np.array(target['b']),
        affine_coefficients=target['coefficients'],affine_intercept=np.array(target['intercept']),background_mean=explainer.mean)
    np.savez_compressed(output/'global-contributions.npz',channels=global_result['channels'],grouped=global_result['grouped'],
        scores=global_result['scores'],reconstructed_scores=global_result['reconstructed_scores'],residuals=global_result['residuals'],
        base_margin=selected_global['base_margin'],selected_probabilities=selected_global['probabilities'])
    derivation={k:v.tolist() if isinstance(v,np.ndarray) else v for k,v in target.items()}
    derivation.update(base_margin='eta(z) = base_intercept + base_coefficients dot z',calibrated_probability='P(Over) = expit(-(a * eta + b)); P(Under) = 1 - P(Over)',
        explained_target='s(z) = log(P(Over)/P(Under)) = -(a * eta(z) + b)',
        affine_derivation='coefficients = -a * base_coefficients; intercept = -a * base_intercept - b',
        under_derivation='Under-versus-Over log odds, baseline and all contributions are the exact negation of the complete Over explanation; no separate SHAP call.',
        sign_of_a_assumed=False)
    common={'task':'ou','model_id':MODEL_ID,'model_artifact_sha256':MODEL_SHA,'selection_manifest_sha256':MANIFEST_SHA,
        'feature_config_sha256':FEATURE_SHA,'preprocessing_sha256':transform_before,
        'preprocessing_source_sha256':manifest['provenance']['source_and_config_hashes']['src/epl_models/preprocessing.py'],
        'background_sha256':array_digest(bg),'masker_background_sha256':array_digest(explainer.masker.data),
        'background_digest_basis':'SHA256(canonical JSON {dtype:<f8,shape:[3040,42],order:C} + LF + little-endian float64 C-order bytes)',
        'capture_manifest_sha256':CAPTURE_SHA,'training_roster_sha256':provenance['roster_sha256'],'training_operands_sha256':provenance['operands_sha256'],
        'runtime_lock_sha256':sha(bounded(root/'apps/replay-api/requirements-wdl-shap.lock')),
        'method':'shap.LinearExplainer','shap_version':shap.__version__,'link':'identity','masker':'shap.maskers.Independent',
        'masker_max_samples':N,'masker_actual_rows':len(explainer.masker.data),'masker_equals_all_reference_rows':True,
        'event_order':['Under','Over'],'class_code_mapping':{'0':'Under','1':'Over'},'library_explained_event':'Over','output_scale':OUTPUT_SCALE,
        'raw_feature_names':columns,'transformed_channel_names':channels,
        'feature_mapping':[{'feature':n,'value_channel':i,'missing_channel':i+21} for i,n in enumerate(columns)],
        'calibration_derivation':derivation,'started_at_utc':started,'computed_at_utc':completed,'post_hoc':True,
        'mode':'development_explanation','publishable':False,'predictions_available':False,'strict_snapshot_passed':False,
        'interpretation':'Additive calibrated event log-odds contributions, not base margins, probability changes, percentage points or causal effects. Never apply sigmoid to individual contributions.',
        'dependence_limitation':'Independent masking breaks feature dependencies. Captured training membership is not independently authenticated; recorded whole-source hashes were not reverified.'}
    local_output={**common,'schema_version':'ou-local-shap-v1','record_id':local['record_id'],'execution_id':local['execution_id'],
        'saved_document_sha256':DOCUMENT_SHA,'input_revision':local['input_revision'],'raw_input_sha256':local['raw_input_sha256'],
        'recorded_feature_snapshot_sha256':local['recorded_feature_snapshot_sha256'],'original_generated_at_utc':local['original_generated_at_utc'],
        'original_saved_at_utc':local['original_saved_at_utc'],'raw_feature_names_snapshot':local['feature_names'],'raw_feature_values_snapshot':local['feature_values'],
        'missing_features':local['missing_features'],'transformed_values':z[0].tolist(),'baselines':local_result['baselines'][0].tolist(),
        'scores':local_result['scores'][0].tolist(),'reconstructed_scores':local_result['reconstructed_scores'][0].tolist(),
        'base_margin':float(selected_local['base_margin'][0]),'channel_contributions':local_result['channels'][0].tolist(),
        'grouped_contributions':local_result['grouped'][0].tolist(),'additivity_residuals':local_result['residuals'][0].tolist(),
        'verification':{**local_result['verification'],**selected_local['verification']},'saved_probabilities_unchanged':local['saved_probabilities'],
        'selected_probabilities':selected_local['probabilities'][0].tolist(),'inverse_sigmoid_of_complete_over_score':float(expit(local_result['reconstructed_scores'][0,1])),
        'saved_probability_max_abs_difference':probability_error,'probability_absolute_tolerance':PROBABILITY_SUM_TOLERANCE}
    global_output={**common,'schema_version':'ou-global-shap-v1','cohort':'training_only_retrospective_model_behavior','rows':N,'seasons':list(SEASONS),
        'recorded_first_match_date':roster['items'][0]['match_date'],'recorded_last_match_date':roster['items'][-1]['match_date'],
        'period_meaning':'Captured training match dates; not original publication or acquisition dates.','background_and_explained_cohort_same':True,
        'aggregation':'mean(abs(phi_value + phi_missing)) per feature and Under/Over log-odds target','importance':np.mean(np.abs(global_result['grouped']),axis=0).tolist(),
        'baselines':global_result['baselines'][0].tolist(),'verification':{**global_result['verification'],**selected_global['verification']},'performance_claim':False,'label_data_used':False}
    write_json(output/'local-explanation.json',local_output);write_json(output/'global-summary.json',global_output)
    result={'schema_version':'ou-shap-computation-v1','state':'completed','request_sha256':digest(request),'completed_at_utc':completed,
        'worker_pid':os.getpid(),'worker_parent_pid':os.getppid(),'versions':runtime,'graph_inspection':inspection,
        'source_sha256':{n:sha(bounded(root/'apps/replay-api/src/fyp_replay_api'/n)) for n in ('ou_shap_compute.py','ou_shap_worker.py','model_runtime.py','wdl_shap_worker.py','wdl_shap_capture.py','wdl_shap_compute.py')},
        'model_load_attempts':1,'model_components_loaded':['ou'],'wdl_poisson_artifacts_opened':False,'shap_explainer_instances':1,'shap_calls':2,
        'local_rows':1,'global_rows':N,'library_explained_outputs':N+1,'under_outputs_derived_by_negation':N+1,
        'fitted_transform_calls':transform_count,'selected_predict_proba_calls':2,'base_decision_function_calls':2,'calibrator_predict_calls':2,
        'calibrator_input':'Observed base decision margin; base predict_proba prohibited during verification',
        'estimator_preprocessor_calibrator_fit_calls':0,'provider_requests':0,'database_operations':0,'prospective_predictions_generated':0,
        'threadpools':pools,'numba_num_threads':numba.get_num_threads(),'absolute_tolerance':ATOL,'relative_tolerance':RTOL,
        'maximum_additivity_residual':max(r['verification']['max_abs_additivity_residual'] for r in (local_result,global_result)),
        'maximum_inverse_sigmoid_residual':max(s['verification']['inverse_sigmoid_max_abs_error'] for s in (selected_local,selected_global)),
        'saved_probability_max_abs_difference':probability_error,'source_provenance_limit':provenance['membership_basis'],
        'files':{name:sha((output/name).read_bytes()) for name in ('transformed-operands.npz','global-contributions.npz','local-explanation.json','global-summary.json')}}
    write_json(output/'computation.json',result);event(output,'completed',model_loads=1,shap_calls=2,worker_pid=os.getpid())
    return result


def main():
    request=strict_json(bounded(Path(sys.argv[1])))
    try:
        import json
        print(json.dumps(run(request),allow_nan=False))
    except Exception as error:
        event(Path(request['output']),'failed',reason=str(error),error_type=type(error).__name__,worker_pid=os.getpid())
        raise


if __name__=='__main__':main()
