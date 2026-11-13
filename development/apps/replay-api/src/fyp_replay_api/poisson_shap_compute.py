"""Offline independent home/away log-rate SHAP. No fitting or request path."""
import numpy as np
from .wdl_shap_compute import ATOL,RTOL,matrix,maximum_error,require
from .poisson_shap_reference import TARGETS

OUTPUT_SCALE='log_expected_goals'


def inspect_targets(artifact,names):
    from sklearn.pipeline import Pipeline
    from sklearn.linear_model import PoissonRegressor
    from sklearn._loss.loss import HalfPoissonLoss
    from sklearn._loss.link import LogLink
    from epl_models.preprocessing import ModelPreprocessor
    require(type(artifact)is dict and artifact['kind']=='goals' and artifact['variant']=='raw'
        and artifact['output_order']==list(TARGETS) and artifact['feature_columns']==names
        and set(artifact['models'])==set(TARGETS),'UNSUPPORTED_POISSON_ARTIFACT')
    require(len(names)==25 and len(set(names))==25,'POISSON_RAW_DIMENSION')
    targets={};preprocessors=[]
    for name in TARGETS:
        pipeline=artifact['models'][name]
        require(type(pipeline)is Pipeline and tuple(pipeline.named_steps)==('preprocess','estimator') and pipeline.memory is None,'UNSUPPORTED_POISSON_PIPELINE')
        prep,est=pipeline.named_steps['preprocess'],pipeline.named_steps['estimator']
        require(type(prep)is ModelPreprocessor and prep.feature_set=='CS' and prep.scale is True
            and list(prep.feature_names_in_)==names and list(prep.get_feature_names_out())==names+[n+'__missing' for n in names],'POISSON_PREPROCESSING_MAPPING')
        require(type(est)is PoissonRegressor and est.n_features_in_==50 and type(est._base_loss)is HalfPoissonLoss
            and type(est._base_loss.link)is LogLink,'UNSUPPORTED_POISSON_ESTIMATOR_OR_LINK')
        coef=np.asarray(est.coef_);intercept=np.asarray(est.intercept_)
        require(coef.shape==(50,) and coef.dtype.kind in 'fiu' and np.isfinite(coef).all() and intercept.shape==()
            and intercept.dtype.kind in 'fiu' and np.isfinite(intercept).all(),'INVALID_POISSON_COEFFICIENTS')
        targets[name]={'coefficients':coef.copy(),'intercept':float(intercept)};preprocessors.append(prep)
    require(artifact['models'][TARGETS[0]] is not artifact['models'][TARGETS[1]] and preprocessors[0] is not preprocessors[1],'POISSON_PIPELINE_ALIAS')
    return targets


def transform(prep,raw,names):
    require(list(raw.columns)==names and names==list(prep.feature_names_in_),'POISSON_TRANSFORM_COLUMNS')
    raw_values=raw.to_numpy(dtype=float)
    require(not np.isinf(raw_values).any() and all(type(v)not in(bool,np.bool_) for v in raw.to_numpy(dtype=object).ravel()),'INVALID_POISSON_RAW_VALUES')
    z=matrix(prep.transform(raw),'INVALID_POISSON_TRANSFORM')
    require(z.shape==(len(raw),2*len(names)) and np.array_equal(z[:,len(names):],raw.isna().to_numpy(dtype=float)),'POISSON_INDICATOR_MAPPING')
    # Reconcile with the already-fitted medians/scaler; never estimate new ones.
    filled=np.where(np.isnan(raw_values),prep.medians_,raw_values)
    expected=(filled-prep.scaler_.mean_)/prep.scaler_.scale_
    maximum_error(z[:,:len(names)],expected,'POISSON_FITTED_TRANSFORM_MISMATCH')
    return z


def rates(scores):
    a=np.asarray(scores)
    require(a.ndim==1 and a.dtype.kind in 'fiu' and np.isfinite(a).all(),'INVALID_POISSON_LOG_RATE')
    with np.errstate(over='ignore',under='ignore',invalid='ignore'):result=np.exp(a)
    require(np.isfinite(result).all() and (result>0).all(),'INVALID_POISSON_RECONSTRUCTED_RATE')
    return result


def build_explainer(target,reference,names):
    import shap
    require(shap.__version__=='0.48.0','SHAP_VERSION_MISMATCH')
    bg=matrix(reference,'INVALID_POISSON_BACKGROUND')
    require(bg.shape[1]==len(names)==len(target['coefficients']) and len(set(names))==len(names),'POISSON_BACKGROUND_MAPPING')
    masker=shap.maskers.Independent(bg,max_samples=len(bg))
    require(masker.max_samples==len(bg) and masker.data.shape==bg.shape and np.array_equal(masker.data,bg),'POISSON_BACKGROUND_SUBSAMPLED')
    explainer=shap.LinearExplainer((target['coefficients'],target['intercept']),masker,link=shap.links.identity,feature_names=names)
    require(explainer.feature_perturbation=='interventional' and explainer.link is shap.links.identity
        and np.array_equal(explainer.coef,target['coefficients']) and explainer.intercept==target['intercept']
        and np.array_equal(explainer.mean,bg.mean(axis=0)),'POISSON_EXPLAINER_BINDING')
    return explainer


def grouped(phi):
    a=matrix(phi,'INVALID_POISSON_CHANNELS');require(a.shape[1]%2==0,'POISSON_GROUPING_DIMENSION')
    n=a.shape[1]//2;return a[:,:n]+a[:,n:]


def explain(target,explainer,reference,values):
    z=matrix(values,'INVALID_POISSON_INPUT');bg=matrix(reference,'INVALID_POISSON_BACKGROUND')
    require(z.shape[1]==bg.shape[1]==len(target['coefficients']),'POISSON_EXPLANATION_DIMENSION')
    result=explainer(z);phi=np.asarray(result.values);baseline=np.asarray(result.base_values)
    require(phi.shape==z.shape and phi.dtype.kind in 'fiu' and np.isfinite(phi).all()
        and baseline.shape==(len(z),) and baseline.dtype.kind in 'fiu' and np.isfinite(baseline).all()
        and np.array_equal(result.data,z),'POISSON_SHAP_AXES_OR_VALUES')
    formula=(z-bg.mean(axis=0))*target['coefficients'];expected_base=target['intercept']+target['coefficients']@bg.mean(axis=0)
    score=z@target['coefficients']+target['intercept'];reconstructed=baseline+phi.sum(axis=1);groups=grouped(phi)
    checked={'formula_max_abs_error':maximum_error(phi,formula,'POISSON_SHAP_FORMULA'),
        'baseline_max_abs_error':maximum_error(baseline,np.full(len(z),expected_base),'POISSON_SHAP_BASELINE'),
        'max_abs_grouping_residual':maximum_error(groups.sum(axis=1),phi.sum(axis=1),'POISSON_SHAP_GROUPING'),
        'max_abs_additivity_residual':maximum_error(reconstructed,score,'POISSON_SHAP_ADDITIVITY'),
        'rate_reconstruction_max_abs_error':maximum_error(rates(reconstructed),rates(score),'POISSON_EXPONENTIAL_RECONSTRUCTION'),
        'absolute_tolerance':ATOL,'relative_tolerance':RTOL,'boundary_rule':'maximum absolute residual <= 1e-10; no repairs',
        'shap_axes':'sample, transformed_feature; one independent log-rate target','passed':True}
    return {'channels':phi,'grouped':groups,'baselines':baseline,'scores':score,'reconstructed_scores':reconstructed,
        'rates':rates(reconstructed),'residuals':reconstructed-score,'verification':checked}


def verify_selected(pipeline,raw,z,target,result):
    # Full fitted pipeline prediction, including its own transform and LogLink.
    prediction=np.asarray(pipeline.predict(raw))
    require(prediction.shape==(len(z),) and prediction.dtype.kind in 'fiu' and np.isfinite(prediction).all() and (prediction>0).all(),'POISSON_SELECTED_RATE_INVALID')
    affine=rates(z@target['coefficients']+target['intercept'])
    return prediction,{'pipeline_predict_max_abs_error':maximum_error(prediction,affine,'POISSON_PIPELINE_RATE_MISMATCH'),
        'reconstructed_pipeline_max_abs_error':maximum_error(result['rates'],prediction,'POISSON_RECONSTRUCTED_PIPELINE_RATE_MISMATCH')}
