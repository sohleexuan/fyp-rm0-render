"""Offline single-sigmoid OU log-odds SHAP; no fitting or request integration."""
import numpy as np
from scipy.special import expit,logit
from .wdl_shap_compute import ATOL,RTOL,matrix,maximum_error,require

OUTPUT_SCALE='calibrated_over_versus_under_log_odds'


def classes(value):
    a=np.asarray(value)
    require(a.shape==(2,) and a.dtype.kind in 'iu' and a.tolist()==[0,1],'OU_CLASS_ORIENTATION')


def affine(beta,intercept,a,b):
    coef=np.asarray(beta);offset=np.asarray([intercept,a,b])
    require(coef.ndim==1 and len(coef)>0 and coef.dtype.kind in 'fiu' and np.isfinite(coef).all()
        and offset.dtype.kind in 'fiu' and np.isfinite(offset).all()
        and not any(isinstance(v,(bool,np.bool_)) for v in (intercept,a,b)),'INVALID_CALIBRATED_AFFINE')
    return {'base_coefficients':coef.copy(),'base_intercept':float(intercept),'a':float(a),'b':float(b),
        'coefficients':-float(a)*coef,'intercept':-float(a)*float(intercept)-float(b)}


def inspect_target(artifact):
    from sklearn.calibration import CalibratedClassifierCV,_CalibratedClassifier,_SigmoidCalibration
    from sklearn.frozen import FrozenEstimator
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import Pipeline
    require(type(artifact)is dict and artifact['kind']=='classifier' and artifact['variant']=='sigmoid'
        and artifact['output_order']==[0,1],'UNSUPPORTED_OU_ARTIFACT')
    model,base=artifact['model'],artifact['base_pipeline']
    require(type(model)is CalibratedClassifierCV and model.method=='sigmoid' and model.ensemble is False and model.n_jobs==1
        and type(base)is Pipeline and tuple(base.named_steps)==('preprocess','estimator')
        and type(model.estimator)is FrozenEstimator and model.estimator.estimator is base
        and len(model.calibrated_classifiers_)==1,'UNSUPPORTED_OU_CALIBRATION')
    fitted=model.calibrated_classifiers_[0]
    require(type(fitted)is _CalibratedClassifier and fitted.estimator is model.estimator and fitted.method=='sigmoid'
        and len(fitted.calibrators)==1 and type(fitted.calibrators[0])is _SigmoidCalibration,'UNSUPPORTED_OU_CALIBRATOR')
    estimator=base.named_steps['estimator'];calibrator=fitted.calibrators[0]
    require(type(estimator)is LogisticRegression and estimator.n_features_in_==42,'UNSUPPORTED_OU_BASE')
    for value in (model.classes_,base.classes_,fitted.classes,estimator.classes_):classes(value)
    require(np.asarray(estimator.coef_).shape==(1,42) and np.asarray(estimator.intercept_).shape==(1,), 'OU_COEFFICIENT_DIMENSION')
    return affine(estimator.coef_[0],estimator.intercept_[0],calibrator.a_,calibrator.b_)


def selected_output(artifact,raw,z,target):
    """Observe actual selected predict_proba routing, never substitute the affine."""
    from unittest.mock import patch
    model,base=artifact['model'],artifact['base_pipeline'];calibrator=model.calibrated_classifiers_[0].calibrators[0]
    margin_method=base.decision_function;calibrate_method=calibrator.predict
    margins=[];calibrator_inputs=[]
    # The actual function name also matters to sklearn's response routing.
    def decision_function(X):
        result=margin_method(X);margins.append(np.asarray(result).copy());return result
    def predict(X):
        calibrator_inputs.append(np.asarray(X).copy());return calibrate_method(X)
    def forbidden(*args,**kwargs):raise ValueError('OU_CALIBRATOR_USED_BASE_PROBABILITY')
    with patch.object(base,'decision_function',new=decision_function),patch.object(base,'predict_proba',new=forbidden),patch.object(calibrator,'predict',new=predict):
        probabilities=np.asarray(model.predict_proba(raw))
    require(len(margins)==len(calibrator_inputs)==1 and margins[0].shape==(len(z),)
        and np.array_equal(margins[0],calibrator_inputs[0]),'OU_MARGIN_ROUTING_MISMATCH')
    require(probabilities.shape==(len(z),2) and probabilities.dtype.kind in 'fiu' and np.isfinite(probabilities).all()
        and ((probabilities>0)&(probabilities<1)).all(),'OU_SELECTED_PROBABILITY_INVALID_OR_SATURATED')
    eta=z@target['base_coefficients']+target['base_intercept']
    score=z@target['coefficients']+target['intercept']
    checks={'base_margin_max_abs_error':maximum_error(margins[0],eta,'BASE_MARGIN_AFFINE_MISMATCH'),
        'calibrated_affine_max_abs_error':maximum_error(score,-(target['a']*eta+target['b']),'CALIBRATED_AFFINE_MISMATCH'),
        'inverse_sigmoid_max_abs_error':maximum_error(expit(score),probabilities[:,1],'CALIBRATED_PROBABILITY_MISMATCH'),
        'selected_log_odds_max_abs_error':maximum_error(score,logit(probabilities[:,1]),'SELECTED_LOG_ODDS_MISMATCH'),
        'complement_max_abs_error':maximum_error(1-probabilities[:,1],probabilities[:,0],'OU_COMPLEMENT_MISMATCH')}
    return {'base_margin':margins[0],'scores':score,'probabilities':probabilities,'verification':checks,
        'base_decision_function_calls':1,'calibrator_predict_calls':1,'selected_predict_proba_calls':1,
        'calibrator_input':'base decision_function margin; observed equal, base predict_proba prohibited'}


def build_explainer(target,reference,names):
    import shap
    require(shap.__version__=='0.48.0','SHAP_VERSION_MISMATCH')
    bg=matrix(reference,'INVALID_OU_REFERENCE')
    require(bg.shape[1]==len(names)==len(target['coefficients']) and len(set(names))==len(names),'OU_REFERENCE_DIMENSION')
    masker=shap.maskers.Independent(bg,max_samples=len(bg))
    require(masker.max_samples==len(bg) and masker.data.shape==bg.shape and np.array_equal(masker.data,bg),'OU_REFERENCE_CHANGED_OR_SUBSAMPLED')
    explainer=shap.LinearExplainer((target['coefficients'],target['intercept']),masker,link=shap.links.identity,feature_names=list(names))
    require(explainer.feature_perturbation=='interventional' and explainer.link is shap.links.identity
        and np.array_equal(explainer.coef,target['coefficients']) and explainer.intercept==target['intercept']
        and np.array_equal(explainer.mean,np.mean(bg,axis=0)),'OU_EXPLAINER_BINDING')
    return explainer


def grouped(phi):
    require(phi.ndim==2 and phi.shape[1]%2==0 and phi.dtype.kind in 'fiu' and np.isfinite(phi).all(),'OU_GROUPING_DIMENSION')
    n=phi.shape[1]//2;return phi[:,:n]+phi[:,n:]


def explain(target,explainer,reference,values):
    z=matrix(values,'INVALID_OU_EXPLANATION_INPUT');bg=matrix(reference,'INVALID_OU_REFERENCE')
    result=explainer(z);phi=np.asarray(result.values);baseline=np.asarray(result.base_values)
    require(phi.shape==z.shape and phi.dtype.kind in 'fiu' and np.isfinite(phi).all()
        and baseline.shape==(len(z),) and baseline.dtype.kind in 'fiu' and np.isfinite(baseline).all()
        and np.array_equal(result.data,z),'OU_SHAP_AXES_OR_VALUES')
    formula=(z-bg.mean(axis=0))*target['coefficients']
    base=target['intercept']+target['coefficients']@bg.mean(axis=0)
    score=z@target['coefficients']+target['intercept'];reconstructed=baseline+phi.sum(axis=1);groups=grouped(phi)
    checks={'formula_max_abs_error':maximum_error(phi,formula,'OU_SHAP_FORMULA_MISMATCH'),
        'baseline_max_abs_error':maximum_error(baseline,np.full(len(z),base),'OU_SHAP_BASELINE_MISMATCH'),
        'max_abs_additivity_residual':maximum_error(reconstructed,score,'OU_SHAP_ADDITIVITY_FAILURE'),
        'max_abs_grouping_residual':maximum_error(groups.sum(axis=1),phi.sum(axis=1),'OU_GROUPING_FAILURE'),
        'absolute_tolerance':ATOL,'relative_tolerance':RTOL,'boundary_rule':'maximum absolute residual <= 1e-10; no corrections',
        'shap_axes':'sample, transformed_feature; one calibrated Over log-odds output','passed':True}
    # Under is the exact negation of the complete explanation, not another SHAP call.
    pair=lambda a:np.stack([-a,a],axis=-1)
    return {'channels':pair(phi),'grouped':pair(groups),'baselines':pair(baseline),'scores':pair(score),
        'reconstructed_scores':pair(reconstructed),'residuals':pair(reconstructed-score),'verification':checks}
