"""One offline goals-only worker. Never imported or registered by an app."""
from contextlib import ExitStack
import io
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

from .wdl_shap_capture import N,SEASONS,DOCUMENT_SHA,FEATURE_SHA,MANIFEST_SHA,bounded,sha,digest,strict_json,check,write_json,utc
from .wdl_shap_worker import versions,array_digest,event
from .poisson_shap_reference import MODEL_ID,MODEL_SHA,MODEL_PATH,TARGETS,CAPTURE_SHA,verify_reference


def load_goals(original,manifest,output):
    raw=bounded(original/MODEL_PATH,6990)
    check(len(raw)==6990 and sha(raw)==MODEL_SHA==manifest['artifact_hashes']['goals'],'POISSON_ARTIFACT_DIGEST_MISMATCH')
    import joblib
    event(output,'goals_load_started',bytes=len(raw),artifact_sha256=sha(raw))
    artifact=joblib.load(io.BytesIO(raw))
    event(output,'goals_deserialized')
    from .model_runtime import inspect_graphs
    from .poisson_shap_compute import inspect_targets
    inspection=inspect_graphs({'goals':artifact},manifest)
    targets=inspect_targets(artifact,manifest['feature_columns']['goals'])
    return artifact,inspection,targets


def run(request):
    root=Path(request['root']).resolve();original=root.parent/'fyp';output=Path(request['output']).resolve()
    reference=root/'.runtime/poisson-shap-20261023/evidence/cs-reference-v1'
    check(output==(root/'.runtime/poisson-shap-20261023/evidence/poisson-explanation-v1').resolve() and output.is_dir()
        and request['capture_manifest_sha256']==CAPTURE_SHA and request['absolute_tolerance']==1e-10 and request['relative_tolerance']==0,'POISSON_REQUEST_SCOPE')
    event(output,'started',worker_pid=os.getpid(),worker_parent_pid=os.getppid(),absolute_tolerance=1e-10,relative_tolerance=0)
    runtime=versions(root)
    checked,derived=verify_reference(root,original,reference,request['derived_reference_sha256'])
    manifest,spec,provenance,roster,operands,local,_=checked
    import numpy as np
    import pandas as pd
    import shap
    import numba
    import joblib
    from sklearn.linear_model import PoissonRegressor
    from sklearn.preprocessing import StandardScaler
    from epl_models.preprocessing import ModelPreprocessor
    from threadpoolctl import threadpool_limits,threadpool_info
    from .poisson_shap_compute import inspect_targets,transform,build_explainer,explain,verify_selected,ATOL,RTOL,OUTPUT_SCALE
    from .wdl_shap_compute import maximum_error
    columns=operands['feature_names'];channels=spec['transformed_columns']['CS']
    raw=pd.DataFrame(operands['values'],columns=columns,dtype=float,index=pd.Index(operands['match_ids'],name='match_id'))
    frame=pd.DataFrame([local['cs_feature_values']],columns=columns,dtype=float)
    check(raw.shape==(N,25) and frame.shape==(1,25) and frame.iloc[0,-4:].isna().all(),'POISSON_RAW_SHAPE')
    def forbidden(*a,**k):raise RuntimeError('POISSON_FIT_FORBIDDEN')
    started=utc();backgrounds={};locals_={};explainers={};results={};selected={};preprocessing={};counts={}
    with threadpool_limits(limits=1),ExitStack() as stack:
        fit_guards=[stack.enter_context(patch.object(cls,method,side_effect=forbidden)) for cls,methods in
            ((ModelPreprocessor,('fit','fit_transform')),(StandardScaler,('fit','fit_transform')),(PoissonRegressor,('fit',))) for method in methods]
        loader=stack.enter_context(patch.object(joblib,'load',wraps=joblib.load))
        artifact,inspection,targets=load_goals(original,manifest,output)
        for name in TARGETS:
            pipeline=artifact['models'][name];prep=pipeline.named_steps['preprocess'];before=digest(prep.summary());preprocessing[name]=before
            with patch.object(prep,'transform',wraps=prep.transform) as transforms,patch.object(pipeline,'predict',wraps=pipeline.predict) as predicts:
                bg=transform(prep,raw,columns);z=transform(prep,frame,columns);backgrounds[name]=bg;locals_[name]=z
                before_bg=bg.copy();before_z=z.copy();explainer=build_explainer(targets[name],bg,channels);explainers[name]=explainer
                event(output,'local_shap_started',rows=1,target=name,channels=50,output_scale=OUTPUT_SCALE)
                local_result=explain(targets[name],explainer,bg,z)
                event(output,'global_shap_started',rows=N,target=name,channels=50,output_scale=OUTPUT_SCALE)
                global_result=explain(targets[name],explainer,bg,bg)
                local_prediction,local_checks=verify_selected(pipeline,frame,z,targets[name],local_result)
                global_prediction,global_checks=verify_selected(pipeline,raw,bg,targets[name],global_result)
                local_checks['saved_rate_max_abs_error']=maximum_error(local_result['rates'],np.array([local['saved_rates'][TARGETS.index(name)]]),'POISSON_SAVED_RATE_MISMATCH')
                local_result['verification'].update(local_checks);global_result['verification'].update(global_checks)
                check(np.array_equal(bg,before_bg) and np.array_equal(z,before_z) and digest(prep.summary())==before,'POISSON_OPERAND_OR_PREPROCESSOR_MUTATED')
                results[name]={'local':local_result,'global':global_result};selected[name]={'local':local_prediction,'global':global_prediction}
                counts[name]={'fitted_transform_calls':transforms.call_count,'pipeline_predict_calls':predicts.call_count,'shap_batches':2,'explainer_instances':1}
                check(transforms.call_count==4 and predicts.call_count==2,'POISSON_EXECUTION_COUNTS')
        check(loader.call_count==1 and all(g.call_count==0 for g in fit_guards),'POISSON_LOAD_OR_FIT_COUNTS')
        check(all(np.array_equal(artifact['models'][name].named_steps['estimator'].coef_,targets[name]['coefficients']) for name in TARGETS),'POISSON_COEFFICIENT_MUTATION')
        pools=[{'user_api':p['user_api'],'num_threads':p['num_threads']} for p in threadpool_info()]
        check(all(p['num_threads']==1 for p in pools) and numba.get_num_threads()==1,'POISSON_THREAD_LIMIT')
    completed=utc()
    stack_values=lambda source:np.stack([source[name] for name in TARGETS],axis=-1)
    local_arrays={key:stack_values({name:results[name]['local'][key] for name in TARGETS}) for key in
        ('channels','grouped','baselines','scores','reconstructed_scores','rates','residuals')}
    global_arrays={key:stack_values({name:results[name]['global'][key] for name in TARGETS}) for key in local_arrays}
    with (output/'transformed-operands.npz').open('xb') as stream:
        np.savez_compressed(stream,reference=stack_values(backgrounds),local=stack_values(locals_),
            coefficients=stack_values({name:targets[name]['coefficients'] for name in TARGETS}),
            intercepts=np.array([targets[name]['intercept'] for name in TARGETS]),
            background_means=stack_values({name:explainers[name].mean for name in TARGETS}),raw_reference=raw.to_numpy(dtype=float),raw_local=frame.to_numpy(dtype=float))
    with (output/'global-contributions.npz').open('xb') as stream:
        np.savez_compressed(stream,**global_arrays,selected_rates=stack_values({name:selected[name]['global'] for name in TARGETS}))
    with (output/'local-contributions.npz').open('xb') as stream:
        np.savez_compressed(stream,**local_arrays,selected_rates=stack_values({name:selected[name]['local'] for name in TARGETS}))
    equality={'preprocessor_objects_distinct':True,'preprocessing_summaries_equal':preprocessing[TARGETS[0]]==preprocessing[TARGETS[1]],
        'transformed_backgrounds_equal':np.array_equal(backgrounds[TARGETS[0]],backgrounds[TARGETS[1]]),
        'transformed_local_inputs_equal':np.array_equal(locals_[TARGETS[0]],locals_[TARGETS[1]]),
        'coefficients_equal':np.array_equal(targets[TARGETS[0]]['coefficients'],targets[TARGETS[1]]['coefficients']),
        'rule':'Equality is measured; each independent pipeline uses its own fitted preprocessor, coefficients, background and explainer.'}
    common={'task':'goals','model_id':MODEL_ID,'model_artifact_sha256':MODEL_SHA,'selection_manifest_sha256':MANIFEST_SHA,
        'feature_config_sha256':FEATURE_SHA,'preprocessing_sha256':preprocessing,'background_sha256':{name:array_digest(backgrounds[name]) for name in TARGETS},
        'masker_background_sha256':{name:array_digest(explainers[name].masker.data) for name in TARGETS},'observed_equality':equality,
        'capture_manifest_sha256':CAPTURE_SHA,'derived_reference_manifest_sha256':request['derived_reference_sha256'],
        'training_roster_sha256':provenance['roster_sha256'],'cs_operands_sha256':derived['cs_operands_sha256'],
        'runtime_lock_sha256':sha(bounded(root/'apps/replay-api/requirements-wdl-shap.lock')),
        'method':'shap.LinearExplainer','shap_version':shap.__version__,'link':'identity','masker':'shap.maskers.Independent',
        'masker_max_samples_per_target':N,'masker_actual_rows_per_target':{name:len(explainers[name].masker.data) for name in TARGETS},
        'masker_equals_all_reference_rows_per_target':True,'target_order':list(TARGETS),'output_scale':OUTPUT_SCALE,
        'raw_feature_names':columns,'transformed_channel_names':channels,'feature_mapping':[{'feature':n,'value_channel':i,'missing_channel':i+25} for i,n in enumerate(columns)],
        'started_at_utc':started,'computed_at_utc':completed,'post_hoc':True,'mode':'development_explanation','publishable':False,'predictions_available':False,'strict_snapshot_passed':False,
        'interpretation':'Independent home/away additive log-expected-goals contributions. Not additive goals, probability changes, complementary classes or causal effects. No explanation of derived WDL/O/U/scorelines.',
        'baseline_meaning':'Expectation on the log-rate scale. Its exponential is not the mean reference predicted rate.',
        'dependence_limitation':'Independent masking breaks feature dependencies. Training membership is not independently authenticated; original whole-source hashes were not reverified.'}
    local_output={**common,'schema_version':'poisson-local-shap-v1','record_id':local['record_id'],'execution_id':local['execution_id'],
        'saved_document_sha256':DOCUMENT_SHA,'input_revision':local['input_revision'],'raw_input_sha256':local['raw_input_sha256'],
        'recorded_feature_snapshot_sha256':local['recorded_feature_snapshot_sha256'],'original_generated_at_utc':local['original_generated_at_utc'],
        'original_saved_at_utc':local['original_saved_at_utc'],'raw_feature_names_snapshot':local['feature_names'],'raw_feature_values_snapshot':local['feature_values'],
        'missing_features':local['missing_features'],'cs_feature_values':local['cs_feature_values'],
        'transformed_values':stack_values(locals_)[0].tolist(),**{key:value[0].tolist() for key,value in local_arrays.items()},
        'selected_rates':stack_values({name:selected[name]['local'] for name in TARGETS})[0].tolist(),
        'saved_rates_unchanged':local['saved_rates'],'saved_goals_output_unchanged':local['saved_goals_output'],'saved_goals_output_sha256':local['saved_goals_output_sha256'],
        'verification':{name:results[name]['local']['verification'] for name in TARGETS}}
    global_output={**common,'schema_version':'poisson-global-shap-v1','cohort':'training_only_retrospective_model_behavior','rows':N,'seasons':list(SEASONS),
        'recorded_first_match_date':roster['items'][0]['match_date'],'recorded_last_match_date':roster['items'][-1]['match_date'],
        'period_meaning':'Captured training match dates, not publication/acquisition times.','background_and_explained_cohort_same':True,
        'aggregation':'mean(abs(phi_value + phi_missing)) per feature and independent home/away log-rate target',
        'importance':np.mean(np.abs(global_arrays['grouped']),axis=0).tolist(),'baselines':global_arrays['baselines'][0].tolist(),
        'verification':{name:results[name]['global']['verification'] for name in TARGETS},'label_data_used':False,'performance_claim':False}
    write_json(output/'local-explanation.json',local_output);write_json(output/'global-summary.json',global_output)
    files=('transformed-operands.npz','global-contributions.npz','local-contributions.npz','local-explanation.json','global-summary.json')
    sources=('poisson_shap_reference.py','poisson_shap_compute.py','poisson_shap_worker.py','model_runtime.py','ou_shap_worker.py','wdl_shap_capture.py','wdl_shap_worker.py','wdl_shap_compute.py')
    result={'schema_version':'poisson-shap-computation-v1','state':'completed','request_sha256':digest(request),'completed_at_utc':completed,
        'worker_pid':os.getpid(),'worker_parent_pid':os.getppid(),'versions':runtime,'graph_inspection':inspection,'target_counts':counts,
        'source_sha256':{name:sha(bounded(root/'apps/replay-api/src/fyp_replay_api'/name)) for name in sources},
        'postprocessing_inspection':{'rates':'Pipeline.predict uses the fitted Poisson log-link inverse; saved runtime passes rates unchanged into score_distribution. No rate clipping or adjustment applied.',
            'derived_outputs':'Retained unchanged, not recomputed or explained.',
            'source_sha256':{name:sha(bounded(original/name)) for name in ('src/epl_models/poisson.py','src/epl_prediction/prediction.py')}},
        'model_load_attempts':loader.call_count,'model_components_loaded':['goals'],'wdl_ou_artifacts_opened':False,
        'shap_explainer_instances':2,'shap_calls':4,'local_rows_per_target':1,'global_rows_per_target':N,'explained_row_target_outputs':2*(N+1),
        'fitted_transform_calls':sum(v['fitted_transform_calls'] for v in counts.values()),'pipeline_predict_calls':sum(v['pipeline_predict_calls'] for v in counts.values()),
        'estimator_preprocessor_fit_calls':0,'provider_requests':0,'database_operations':0,'prospective_predictions_generated':0,'new_capture':False,
        'threadpools':pools,'numba_num_threads':numba.get_num_threads(),'absolute_tolerance':ATOL,'relative_tolerance':RTOL,
        'residuals':{scope:{name:results[name][scope]['verification'] for name in TARGETS} for scope in ('local','global')},
        'source_provenance_limit':provenance['membership_basis'],'files':{name:sha(bounded(output/name,8*1024*1024)) for name in files}}
    write_json(output/'computation.json',result);event(output,'completed',model_loads=1,shap_calls=4,worker_pid=os.getpid());return result


def main():
    request=strict_json(bounded(Path(sys.argv[1])))
    try:print(json.dumps(run(request),allow_nan=False))
    except Exception as error:
        event(Path(request['output']),'failed',reason=str(error),error_type=type(error).__name__,worker_pid=os.getpid());raise


if __name__=='__main__':main()
