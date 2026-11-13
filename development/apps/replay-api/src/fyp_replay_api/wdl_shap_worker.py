"""Explicit offline WDL-only post-hoc worker. No API, provider, DB or mixed loader."""
from contextlib import ExitStack
from datetime import datetime,timezone
import hashlib
import importlib.metadata
import io
import json
from pathlib import Path
import platform
import sys
from unittest.mock import patch

from .wdl_shap_capture import (N,SEASONS,MANIFEST_SHA,FEATURE_SHA,MODEL_ID,WDL_PATH,WDL_SHA,
    DOCUMENT_SHA,metadata,bounded,strict_json,digest,sha,check,write_json,utc,bind_document)


def event(output,phase,**data):
    with (output/'worker-events.jsonl').open('ab') as stream:
        from .wdl_shap_capture import canonical
        stream.write(canonical({'at_utc':utc(),'phase':phase,**data})+b'\n')


def array_digest(value):
    import numpy as np
    from .wdl_shap_capture import canonical
    a=np.ascontiguousarray(value,dtype='<f8')
    return sha(canonical({'dtype':'<f8','shape':list(a.shape),'order':'C'})+b'\n'+a.tobytes(order='C'))


def versions(root):
    expected={}
    for line in (root/'apps/replay-api/requirements-wdl-shap.lock').read_text().splitlines():
        if line and not line.startswith('#'):
            name,tail=line.split('==',1);expected[name]=tail.split()[0]
    actual={name:importlib.metadata.version(name) for name in expected}
    check(actual==expected and platform.python_version()=='3.12.2','DIAGNOSTIC_DEPENDENCY_MISMATCH')
    return {'python':platform.python_version(),**actual}


def load_wdl(original,manifest,output):
    # Only this fixed artifact path is opened; load these SAME verified bytes.
    raw=bounded(original/WDL_PATH,4772)
    check(len(raw)==4772 and sha(raw)==WDL_SHA==manifest['artifact_hashes']['wdl'],'WDL_ARTIFACT_DIGEST_MISMATCH')
    import joblib
    event(output,'wdl_load_started',artifact_sha256=sha(raw),bytes=len(raw),task='wdl')
    artifact=joblib.load(io.BytesIO(raw))
    event(output,'wdl_deserialized',task='wdl')
    from .model_runtime import inspect_graphs
    inspection=inspect_graphs({'wdl':artifact},manifest)
    pipeline=artifact['model']
    check(list(pipeline.classes_)==[0,1,2] and artifact['output_order']==['H','D','A'],'WDL_CLASS_MAPPING')
    return artifact,inspection


def verify_capture(directory,expected_sha):
    manifest_raw=bounded(directory/'capture-manifest.json',1048576)
    check(sha(manifest_raw)==expected_sha,'CAPTURE_MANIFEST_CHANGED')
    manifest=strict_json(manifest_raw)
    check(manifest['state']=='captured' and manifest['rows']==N,'CAPTURE_NOT_READY')
    for name,expected in manifest['files'].items():
        check(name in {'splits-prefix.csv','features-prefix.csv','training-roster.json','training-operands.json',
            'training-capture.json','local-binding.json','saved-server-document.json','saved-record-envelope.json'},'CAPTURE_PATH_NOT_ALLOWED')
        check(sha(bounded(directory/name,8*1024*1024))==expected,'CAPTURE_FILE_CHANGED')
    check(len(manifest['files'])==8,'CAPTURE_FILES_INCOMPLETE')
    return manifest


def run(request):
    root=Path(request['root']).resolve();original=root.parent/'fyp'
    capture=Path(request['capture']).resolve();output=Path(request['output']).resolve()
    owned=root/'.runtime/wdl-shap-20261023/evidence'
    check(owned.resolve() in capture.parents and owned.resolve() in output.parents
        and output!=capture and output.is_dir(),'INVALID_EVIDENCE_DIRECTORY')
    event(output,'started',absolute_tolerance=1e-10,relative_tolerance=0,task='wdl')
    runtime=versions(root)
    verify_capture(capture,request['capture_manifest_sha256'])
    manifest,spec,recorded=metadata(original)
    provenance=strict_json(bounded(capture/'training-capture.json',1048576))
    roster=strict_json(bounded(capture/'training-roster.json',1048576))
    operands=strict_json(bounded(capture/'training-operands.json',8*1024*1024))
    local=strict_json(bounded(capture/'local-binding.json'))
    check(provenance['rows']==roster['rows']==operands['rows']==N and provenance['seasons']==list(SEASONS)
        and digest(roster)==provenance['roster_sha256'] and digest(operands)==provenance['operands_sha256'],'REFERENCE_BINDING_MISMATCH')
    check(operands['feature_names']==spec['feature_sets']['C']
        and operands['match_ids']==[r['match_id'] for r in roster['items']]
        and len(set(operands['match_ids']))==N and all(r['split']=='train' and r['season'] in SEASONS for r in roster['items']),'REFERENCE_ROSTER_MISMATCH')
    doc=strict_json(bounded(capture/'saved-server-document.json'))
    envelope=strict_json(bounded(capture/'saved-record-envelope.json'))
    checked_local=bind_document(doc,envelope,spec,recorded['configuration.json'])
    check({k:v for k,v in local.items() if k!='source_files'}==checked_local,'LOCAL_CAPTURE_BINDING_MISMATCH')

    import numpy as np
    import pandas as pd
    import shap
    import numba
    from threadpoolctl import threadpool_limits,threadpool_info
    from sklearn.linear_model import LogisticRegression
    from sklearn.preprocessing import StandardScaler
    from epl_models.preprocessing import ModelPreprocessor
    from .wdl_shap_compute import build_explainer,explain,global_mean_absolute,CLASS_ORDER,OUTPUT_SCALE,ATOL
    from .forecast_metrics import PROBABILITY_SUM_TOLERANCE
    def forbidden(*args,**kwargs):raise RuntimeError('ESTIMATOR_FIT_FORBIDDEN')
    started=utc()
    with threadpool_limits(limits=1),ExitStack() as stack:
        guards=[stack.enter_context(patch.object(cls,method,side_effect=forbidden))
            for cls,methods in ((ModelPreprocessor,('fit','fit_transform')),(StandardScaler,('fit','fit_transform')),
                (LogisticRegression,('fit',))) for method in methods]
        artifact,inspection=load_wdl(original,manifest,output)
        pipeline=artifact['model'];prep=pipeline.named_steps['preprocess'];estimator=pipeline.named_steps['estimator']
        columns=spec['feature_sets']['C'];channel_names=list(prep.get_feature_names_out())
        raw=pd.DataFrame(operands['values'],columns=columns,dtype=float,index=pd.Index(operands['match_ids'],name='match_id'))
        check(raw.shape==(N,21),'REFERENCE_DIMENSION')
        local_map=dict(zip(local['feature_names'],local['feature_values'],strict=True))
        local_raw=pd.DataFrame([[local_map[n] for n in columns]],columns=columns,dtype=float,
            index=pd.Index([str(local['match_id'])],name='match_id'))
        reference=prep.transform(raw);local_z=prep.transform(local_raw)
        check(reference.shape==(N,42) and local_z.shape==(1,42) and np.isfinite(reference).all()
            and np.isfinite(local_z).all(),'TRANSFORMED_REFERENCE_INVALID')
        check(np.array_equal(reference[:,21:],raw.isna().to_numpy(dtype=float))
            and np.array_equal(local_z[:,21:],local_raw.isna().to_numpy(dtype=float)),'MISSING_INDICATOR_MISMATCH')
        reference_before=reference.copy();local_before=local_z.copy()
        explainer,positions=build_explainer(estimator,reference,channel_names,max_samples=N)
        event(output,'local_shap_started',rows=1,classes=list(CLASS_ORDER),channels=42)
        local_result=explain(estimator,explainer,positions,reference,local_z)
        event(output,'global_shap_started',rows=N,classes=list(CLASS_ORDER),channels=42)
        global_result=explain(estimator,explainer,positions,reference,reference)
        check(np.array_equal(reference,reference_before) and np.array_equal(local_z,local_before),'OPERAND_MUTATION')
        scores=local_result['reconstructed_scores'][0]
        shifted=np.exp(scores-np.max(scores));softmax=shifted/shifted.sum()
        saved=np.array(local['saved_probabilities'])
        probability_error=float(np.max(np.abs(softmax-saved)))
        check(probability_error<=PROBABILITY_SUM_TOLERANCE,'SAVED_WDL_PROBABILITY_MISMATCH')
        check(all(g.call_count==0 for g in guards),'FIT_CALLED')
        pools=[{'user_api':p['user_api'],'num_threads':p['num_threads']} for p in threadpool_info()]
        check(all(p['num_threads']==1 for p in pools) and numba.get_num_threads()==1,'COMPUTATION_THREAD_LIMIT')
    completed=utc()

    # Numeric data only. No object arrays/pickle in retained operands.
    np.savez_compressed(output/'transformed-operands.npz',reference=reference,local=local_z,
        estimator_coef=estimator.coef_,estimator_intercept=estimator.intercept_,
        background_mean=explainer.mean,estimator_class_codes=estimator.classes_)
    np.savez_compressed(output/'global-contributions.npz',channels=global_result['values'],
        grouped=global_result['grouped_values'],scores=global_result['scores'],
        reconstructed_scores=global_result['reconstructed_scores'],residuals=global_result['residuals'])
    source_hashes={name:sha(bounded(root/'apps/replay-api/src/fyp_replay_api'/name)) for name in
        ('wdl_shap_capture.py','wdl_shap_compute.py','wdl_shap_worker.py','model_runtime.py')}
    common={'task':'wdl','model_id':MODEL_ID,'model_artifact_sha256':WDL_SHA,
        'selection_manifest_sha256':MANIFEST_SHA,'feature_config_sha256':FEATURE_SHA,
        'preprocessing_sha256':digest(manifest['preprocessing_metadata']['wdl']['wdl']),
        'recorded_preprocessing_source_sha256':manifest['provenance']['source_and_config_hashes']['src/epl_models/preprocessing.py'],
        'background_sha256':array_digest(reference),'masker_background_sha256':array_digest(explainer.masker.data),
        'background_digest_basis':'SHA256(canonical JSON {dtype:<f8,shape:[3040,42],order:C} + LF + little-endian float64 C-order bytes)',
        'transformed_operands_artifact_sha256':sha((output/'transformed-operands.npz').read_bytes()),
        'runtime_lock_sha256':sha((root/'apps/replay-api/requirements-wdl-shap.lock').read_bytes()),
        'training_roster_sha256':provenance['roster_sha256'],'training_operands_sha256':provenance['operands_sha256'],
        'capture_manifest_sha256':request['capture_manifest_sha256'],'method':'shap.LinearExplainer',
        'shap_version':shap.__version__,'masker':'shap.maskers.Independent','masker_max_samples':N,
        'masker_actual_rows':len(explainer.masker.data),'masker_equals_all_reference_rows':True,
        'link':'identity','feature_perturbation':'interventional','class_order':list(CLASS_ORDER),
        'class_code_mapping':{'0':'H','1':'D','2':'A'},'output_scale':OUTPUT_SCALE,
        'raw_feature_names':columns,'transformed_channel_names':channel_names,
        'feature_mapping':[{'feature':name,'value_channel':i,'missing_channel':i+21} for i,name in enumerate(columns)],
        'started_at_utc':started,'computed_at_utc':completed,'post_hoc':True,'mode':'development_explanation',
        'publishable':False,'predictions_available':False,'strict_snapshot_passed':False,
        'interpretation':'Model class-score behavior relative to this training reference; not probability changes, percentage points, Home-versus-rest log odds or causal effects.',
        'dependence_limitation':'Independent masking breaks feature dependencies, including related form/difference and value/missing channels.'}
    local_output={**common,'schema_version':'wdl-local-shap-v1','record_id':local['record_id'],
        'execution_id':local['execution_id'],'saved_document_sha256':DOCUMENT_SHA,
        'input_revision':local['input_revision'],'recorded_feature_snapshot_sha256':local['recorded_feature_snapshot_sha256'],
        'raw_input_sha256':local['raw_input_sha256'],'original_generated_at_utc':local['original_generated_at_utc'],
        'original_saved_at_utc':local['original_saved_at_utc'],'raw_feature_names_snapshot':local['feature_names'],
        'raw_feature_values_snapshot':local['feature_values'],'missing_features':local['missing_features'],
        'transformed_values':local_z[0].tolist(),'baselines':local_result['base_values'][0].tolist(),
        'scores':local_result['scores'][0].tolist(),'reconstructed_scores':scores.tolist(),
        'channel_contributions':local_result['values'][0].tolist(),'grouped_contributions':local_result['grouped_values'][0].tolist(),
        'additivity_residuals':local_result['residuals'][0].tolist(),'verification':local_result['verification'],
        'saved_probabilities_unchanged':local['saved_probabilities'],'softmax_of_reconstructed_scores':softmax.tolist(),
        'softmax_max_abs_difference':probability_error,'probability_absolute_tolerance':PROBABILITY_SUM_TOLERANCE}
    global_output={**common,'schema_version':'wdl-global-shap-v1','cohort':'training_only_retrospective_model_behavior',
        'rows':N,'seasons':list(SEASONS),'recorded_first_match_date':roster['items'][0]['match_date'],
        'recorded_last_match_date':roster['items'][-1]['match_date'],'period_meaning':'Captured training match dates; not original publication or acquisition dates.',
        'background_and_explained_cohort_same':True,'aggregation':'mean(abs(phi_value + phi_missing)) per feature and H/D/A class',
        'importance':global_mean_absolute(global_result['values']).tolist(),
        'baselines':global_result['base_values'][0].tolist(),'verification':global_result['verification'],
        'performance_claim':False,'label_data_used':False,'uncertainty_bands':'not_computed'}
    write_json(output/'local-explanation.json',local_output);write_json(output/'global-summary.json',global_output)
    result={'schema_version':'wdl-shap-computation-v1','state':'completed','completed_at_utc':completed,
        'request_sha256':digest(request),'versions':runtime,'source_sha256':source_hashes,'graph_inspection':inspection,
        'threadpools':pools,'numba_num_threads':numba.get_num_threads(),'method':'shap.LinearExplainer','model_load_attempts':1,'model_components_loaded':['wdl'],
        'shap_explainer_instances':1,'shap_calls':2,'local_rows':1,'global_rows':N,'explained_row_class_outputs':(N+1)*3,
        'fitted_preprocessor_transform_calls':2,'estimator_decision_function_calls':2,'fit_calls':0,
        'provider_requests':0,'database_operations':0,'prospective_predictions_generated':0,'ou_poisson_artifacts_opened':False,
        'numerical_absolute_tolerance':ATOL,'maximum_additivity_residual':max(local_result['verification']['max_abs_additivity_residual'],
            global_result['verification']['max_abs_additivity_residual']),'saved_probability_max_abs_difference':probability_error,
        'source_provenance_limit':provenance['membership_basis'],
        'files':{name:sha((output/name).read_bytes()) for name in
            ('transformed-operands.npz','global-contributions.npz','local-explanation.json','global-summary.json')}}
    write_json(output/'computation.json',result);event(output,'completed',model_loads=1,shap_calls=2)
    return result


def main():
    request=strict_json(bounded(Path(sys.argv[1])))
    try:
        result=run(request);print(json.dumps(result,allow_nan=False))
    except Exception as error:
        output=Path(request['output']);event(output,'failed',error_type=type(error).__name__,reason=str(error))
        raise


if __name__=='__main__':main()
