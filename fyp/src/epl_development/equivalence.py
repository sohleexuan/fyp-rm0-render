"""Fixed comparisons; no fitting, threshold choice or tolerance adaptation."""
import math

import numpy as np
import pandas as pd
from scipy.stats import poisson

from epl_models.features import feature_columns
from epl_models.metrics import classification_metrics, goal_metrics
from epl_models.poisson import score_distribution
from epl_prediction.development import predict_development
from epl_prediction.prediction import _frame
from epl_prediction.serialization import to_primitive

from .reference import inference_reference, reference_single, selection_partition, verify_reload

ATOL = 1e-12
RTOL = 1e-10
METRIC_ATOL = 1e-10


class Comparison:
    def __init__(self, stage, *, bindings=None):
        self.stage=stage
        self.bindings=bindings or {}
        self.compared=0
        self.exact=0
        self.max_absolute_error=0.
        self.max_relative_error=0.
        self.mismatches=[]

    def add(self, case_id, component, coordinate, expected, actual, *,
            exact=False, metric=False, partition='validation_selection'):
        if isinstance(expected,np.ndarray):
            expected=expected.tolist()
        if isinstance(actual,np.ndarray):
            actual=actual.tolist()
        if isinstance(expected,(list,tuple)) or isinstance(actual,(list,tuple)):
            if not isinstance(expected,(list,tuple)) or not isinstance(actual,(list,tuple)) or len(expected)!=len(actual):
                self._record(case_id,component,coordinate,expected,actual,None,None,0,0,partition,'shape')
                self.compared+=1
                return
            for i,(a,b) in enumerate(zip(expected,actual)):
                self.add(case_id,component,f'{coordinate}/{i}',a,b,exact=exact,metric=metric,partition=partition)
            return
        if isinstance(expected,np.generic): expected=expected.item()
        if isinstance(actual,np.generic): actual=actual.item()
        self.compared+=1
        numeric=type(expected) in (int,float) and type(actual) in (int,float)
        absolute=relative=None
        atol,rtol=(0.,0.) if exact else (METRIC_ATOL,0.) if metric else (ATOL,RTOL)
        if numeric and math.isfinite(expected) and math.isfinite(actual):
            absolute=abs(actual-expected)
            relative=absolute/abs(expected) if expected else (0. if not absolute else None)
            self.max_absolute_error=max(self.max_absolute_error,absolute)
            if relative is not None: self.max_relative_error=max(self.max_relative_error,relative)
            same=expected==actual
            ok=absolute<=atol+rtol*abs(expected)
        else:
            same=type(expected) is type(actual) and expected==actual
            ok=same and (not numeric or math.isfinite(expected) and math.isfinite(actual))
        self.exact+=int(same)
        if not ok:
            self._record(case_id,component,coordinate,expected,actual,absolute,relative,atol,rtol,partition,'value')

    def _record(self,case_id,component,coordinate,expected,actual,absolute,relative,atol,rtol,partition,reason):
        def safe(value):
            if type(value) is float and not math.isfinite(value): return repr(value)
            if isinstance(value,(tuple,list)): return [safe(v) for v in value]
            return value
        self.mismatches.append(dict(case_id=case_id,partition=partition,component=component,stage=self.stage,
            coordinate=coordinate,expected=safe(expected),actual=safe(actual),
            expected_null=expected is None,actual_null=actual is None,absolute_error=absolute,
            relative_error=relative,atol=atol,rtol=rtol,reason=reason,bindings=self.bindings))

    def report(self, *, cases=None):
        return dict(stage=self.stage,status='pass' if not self.mismatches else 'fail',cases=cases,
            compared_cells=self.compared,exact_equal_cells=self.exact,mismatch_count=len(self.mismatches),
            max_absolute_error=self.max_absolute_error,max_relative_error=self.max_relative_error,
            first_mismatch=self.mismatches[0] if self.mismatches else None,mismatches=self.mismatches,
            tolerances=dict(atol=ATOL,rtol=RTOL,metric_atol=METRIC_ATOL),final_test_authorized=False)


def compare_reconstruction(data):
    from .reference_features_v1 import CORE_COLUMNS,EXPERIMENTAL_COLUMNS,QUALITY
    comp=Comparison('feature_reconstruction',bindings={'input_sha256':data.reference_cases[0].source_data_sha256})
    if len(data.reference_features)!=len(data.application_features):
        raise ValueError('RECONSTRUCTION_ROW_COUNT_MISMATCH')
    columns=CORE_COLUMNS+EXPERIMENTAL_COLUMNS
    diagnostics=[f'{side}_{name}' for side in ('home','away') for name in QUALITY]+[
        'core_feature_missing_count','experimental_feature_missing_count','feature_missing_count','core_ready']
    for ref,app,case in zip(data.reference_features,data.application_features,data.reference_cases,strict=True):
        context=dict(partition=case.partition)
        for key in ('match_id','season','match_date','home_team_id','away_team_id'):
            comp.add(ref['match_id'],'features',key,ref[key],app[key],exact=True,**context)
        for key in columns:
            comp.add(ref['match_id'],'features',key,ref[key],app[key],**context)
        for key in diagnostics:
            comp.add(ref['match_id'],'features',key,ref[key],app[key],exact=True,**context)
    return comp.report(cases=len(data.reference_features))


def independent_transform(preprocessor, frame):
    values=frame.to_numpy(dtype=float)
    missing=np.isnan(values)
    filled=np.array([[preprocessor.medians_[j] if missing[i,j] else values[i,j]
                      for j in range(values.shape[1])] for i in range(len(values))])
    scaled=(filled-preprocessor.scaler_.mean_)/preprocessor.scaler_.scale_
    return np.concatenate((scaled,missing.astype(float)),axis=1)


def _poisson_reference(home,away):
    d=score_distribution(home,away)
    coordinates=np.arange(d['K']+1)
    logs=poisson.logpmf(coordinates,home)[:,None]+poisson.logpmf(coordinates,away)[None,:]
    top=[]
    for _ in range(5):
        candidates=np.argwhere(logs>=np.max(logs)-1e-12).tolist()
        h,a=min(candidates,key=lambda pair:(sum(pair),pair[0],pair[1]))
        top.append(dict(home_goals=h,away_goals=a,probability=float(d['matrix'][h,a])))
        logs[h,a]=-np.inf
    return dict(K=d['K'],tail_mass=d['tail_mass'],raw_matrix=d['raw_matrix'],matrix=d['matrix'],
        home_goal_distribution=d['home_goal_distribution'],away_goal_distribution=d['away_goal_distribution'],
        expected_home_goals=home,expected_away_goals=away,wdl=d['wdl'],ou=d['ou'],top_scorelines=top)


def compare_inference(data, acquired, *, expected_metrics=None):
    checkpoints=[dict(phase='before_reference',evidence=acquired.check())]
    partition=selection_partition(data)
    reload_evidence=verify_reload(acquired,partition)
    expected=inference_reference(acquired,partition)
    checkpoints.append(dict(phase='after_reference',evidence=acquired.check()))
    binding=dict(artifact_sha256=dict(acquired.bundle.metadata.artifact_hashes),
                 manifest_sha256=acquired.bundle.metadata.selection_manifest_sha256,
                 input_sha256=data.reference_cases[0].source_data_sha256)
    comparisons={key:Comparison(key,bindings=binding) for key in ('identical','combined')}
    refs={case.fixture_id:case for case in data.reference_cases}
    apps={case.fixture_id:case for case in data.application_cases}
    components={c.metadata.role:c for c in acquired.bundle.components}
    outputs={'identical':[],'combined':[]}
    reference_records=[]
    for identity in partition.features.index:
        base_case=refs[identity]
        reference_poisson=_poisson_reference(*expected['goals'].loc[identity].to_numpy())
        reference_records.append(dict(match_id=identity,
            wdl=expected['wdl'].loc[identity].tolist(),ou=expected['ou'].loc[identity].tolist(),
            goals=expected['goals'].loc[identity].tolist(),
            poisson={k:(v.tolist() if isinstance(v,np.ndarray) else v) for k,v in reference_poisson.items()}))
        comp=comparisons['identical']
        # Independent reference batch versus direct single-row prediction.
        for role in ('wdl','ou','goals'):
            x=partition.features.loc[[identity],feature_columns('CS' if role=='goals' else 'C')]
            single=reference_single(acquired.reference_artifacts[role],x,role)
            comp.add(identity,role,'reference_single_vs_batch',expected[role].loc[identity].to_numpy(),single)
        for role,component in components.items():
            if role=='ou_calibrated': continue
            parent='goals' if role.endswith('goals') else 'wdl' if role=='wdl_classifier' else 'ou'
            ref_artifact=acquired.reference_artifacts[parent]
            ref_pipeline=(ref_artifact['models'][role] if parent=='goals' else
                          ref_artifact.get('base_pipeline',ref_artifact['model']))
            raw=partition.features.loc[[identity],feature_columns(component.metadata.feature_set)]
            application_raw=_frame(base_case,component)
            comp.add(identity,role,'raw_columns',list(raw.columns),list(application_raw.columns),exact=True)
            comp.add(identity,role,'raw_null_mask',raw.isna().to_numpy(),application_raw.isna().to_numpy(),exact=True)
            comp.add(identity,role,'raw_values',raw.astype(object).where(raw.notna(),None).to_numpy(),
                     application_raw.astype(object).where(application_raw.notna(),None).to_numpy())
            prep=component.model.named_steps['preprocess']
            transformed=prep.transform(application_raw)
            reference_transformed=ref_pipeline.named_steps['preprocess'].transform(raw)
            comp.add(identity,role,'transformed',reference_transformed,transformed)
            comp.add(identity,role,'independent_transform',independent_transform(prep,application_raw),transformed)
            comp.add(identity,role,'missing_indicators',application_raw.isna().to_numpy().astype(float),
                     transformed[:,len(raw.columns):],exact=True)
            if parent!='goals':
                comp.add(identity,role,'classes',ref_pipeline.classes_,component.model.classes_,exact=True)
        base=components['ou_base'].model
        base_frame=_frame(base_case,components['ou_base'])
        positions=[list(base.classes_).index(i) for i in (0,1)]
        comp.add(identity,'ou_base','probabilities',expected['ou_base'].loc[identity].to_numpy(),
                 base.predict_proba(base_frame)[0,positions])
        comp.add(identity,'ou_base','decision_score',float(expected['ou_scores'].loc[identity]),
                 float(base.decision_function(base_frame)[0]))
        for key,case in (('identical',base_case),('combined',apps[identity])):
            comp=comparisons[key]
            actual=predict_development(case,acquired.bundle)
            outputs[key].append(actual)
            comp.add(identity,'wdl','probabilities',expected['wdl'].loc[identity].to_numpy(),actual.wdl.probabilities)
            comp.add(identity,'ou','probabilities',expected['ou'].loc[identity].to_numpy(),actual.ou.probabilities)
            for field in ('expected_home_goals','expected_away_goals','K','tail_mass','raw_matrix','matrix',
                          'home_goal_distribution','away_goal_distribution'):
                comp.add(identity,'goals',field,reference_poisson[field],getattr(actual.poisson,field),exact=field=='K')
            for task in ('wdl','ou'):
                comp.add(identity,'poisson_derived',task,reference_poisson[task],getattr(actual.poisson,task).probabilities)
            for i,(ref_score,score) in enumerate(zip(reference_poisson['top_scorelines'],actual.poisson.top_scorelines,strict=True)):
                for field in ('home_goals','away_goals','probability'):
                    comp.add(identity,'goals',f'top_scorelines/{i}/{field}',ref_score[field],getattr(score,field),
                             exact=field!='probability')
            if actual.poisson.tail_mass>1e-10:
                raise ValueError('POISSON_TAIL_LIMIT')
    state=acquired.check()
    checkpoints.append(dict(phase='after_application_comparisons',evidence=state))
    metrics={}
    for key in outputs:
        rows=outputs[key]
        wdl=pd.DataFrame([r.wdl.probabilities for r in rows],index=partition.features.index,columns=['H','D','A'])
        ou=pd.DataFrame([r.ou.probabilities for r in rows],index=partition.features.index,columns=[0,1])
        goals=pd.DataFrame([[r.poisson.expected_home_goals,r.poisson.expected_away_goals] for r in rows],
                           index=partition.features.index,columns=['home_goals','away_goals'])
        metrics[key]=dict(wdl=classification_metrics(partition.labels.result,wdl,order=['H','D','A'],task='wdl'),
                         ou=classification_metrics(partition.labels.over_2_5,ou,order=[0,1],task='ou'),
                         goals=goal_metrics(partition.labels[['home_goals','away_goals']],goals))
        if expected_metrics is not None:
            for role,name in (('wdl','log_loss'),('ou','log_loss'),('goals','mean_poisson_deviance')):
                comparisons[key].add('aggregate',role,name,expected_metrics[role][name],metrics[key][role][name],metric=True)
    return dict(identical=comparisons['identical'].report(cases=len(partition.features)),
        combined=comparisons['combined'].report(cases=len(partition.features)),state=state,
        state_checkpoints=checkpoints,reload=reload_evidence,metrics=metrics,
        reference_results=reference_records,application_results={k:[to_primitive(r) for r in v] for k,v in outputs.items()},
        final_test_authorized=False)
