"""Genuine WDL linear interventional SHAP. Imported by diagnostics only."""
import numpy as np

ATOL=1e-10
RTOL=0.0
CLASS_ORDER=('H','D','A')
CLASS_CODES=(0,1,2)
OUTPUT_SCALE='dimensionless_multinomial_class_score'


def require(value,reason):
    if not value:raise ValueError(reason)


def matrix(value,name):
    a=np.asarray(value)
    require(a.ndim==2 and a.dtype.kind in 'fiu' and a.shape[0]>0 and np.isfinite(a).all(),name)
    return a.astype(np.float64,copy=False)


def class_positions(classes):
    values=list(classes)
    require(len(values)==3 and all(isinstance(v,(int,np.integer)) and not isinstance(v,(bool,np.bool_)) for v in values)
        and set(values)==set(CLASS_CODES),'INVALID_WDL_CLASSES')
    return [values.index(code) for code in CLASS_CODES]


def channels(explanation,n,features,positions):
    """SHAP 0.48 ndarray axes are sample, feature, output; reject other layouts."""
    values=np.asarray(explanation.values);base=np.asarray(explanation.base_values)
    require(values.shape==(n,features,3) and values.dtype.kind in 'fiu' and np.isfinite(values).all(),'SHAP_AXES_OR_VALUES')
    require(base.shape==(n,3) and base.dtype.kind in 'fiu' and np.isfinite(base).all(),'SHAP_BASE_AXES')
    return values[:,:,positions],base[:,positions]


def grouped(values):
    a=np.asarray(values)
    require(a.ndim==3 and a.shape[1]%2==0 and a.shape[2]==3 and np.isfinite(a).all(),'INVALID_GROUPING')
    n=a.shape[1]//2
    return a[:,:n,:]+a[:,n:,:]


def global_mean_absolute(values):
    # Signed grouping precedes absolute value and averaging.
    return np.mean(np.abs(grouped(values)),axis=0)


def maximum_error(actual,expected,reason):
    require(actual.shape==expected.shape and np.isfinite(actual).all() and np.isfinite(expected).all(),reason)
    error=float(np.max(np.abs(actual-expected)))
    require(error<=ATOL,reason)
    return error


def build_explainer(estimator,reference,names,*,max_samples):
    import shap
    require(shap.__version__=='0.48.0','SHAP_VERSION_MISMATCH')
    background=matrix(reference,'INVALID_BACKGROUND')
    require(background.shape[1]==len(names) and len(set(names))==len(names)
        and type(max_samples)is int and max_samples==len(background),'BACKGROUND_DECLARATION_MISMATCH')
    positions=class_positions(estimator.classes_)
    coef=matrix(estimator.coef_,'INVALID_COEFFICIENTS')
    intercept=np.asarray(estimator.intercept_)
    require(coef.shape==(3,len(names)) and intercept.shape==(3,) and intercept.dtype.kind in 'fiu'
        and np.isfinite(intercept).all(),'INVALID_LINEAR_WDL_MODEL')
    masker=shap.maskers.Independent(background,max_samples=max_samples)
    require(masker.max_samples==max_samples and np.array_equal(masker.data,background)
        and masker.data.shape==background.shape,'BACKGROUND_SUBSAMPLED_OR_CHANGED')
    explainer=shap.LinearExplainer(estimator,masker,link=shap.links.identity,feature_names=list(names))
    require(explainer.feature_perturbation=='interventional' and explainer.link is shap.links.identity
        and np.array_equal(explainer.coef,coef) and np.array_equal(explainer.intercept,intercept),'EXPLAINER_MODEL_BINDING')
    expected_mean=np.mean(background,axis=0)
    require(np.array_equal(explainer.mean,expected_mean),'EXPLAINER_REFERENCE_MEAN')
    return explainer,positions


def explain(estimator,explainer,positions,reference,values):
    x=matrix(values,'INVALID_EXPLANATION_INPUT');background=matrix(reference,'INVALID_BACKGROUND')
    require(x.shape[1]==background.shape[1],'EXPLANATION_DIMENSION')
    result=explainer(x)
    require(np.array_equal(result.data,x),'SHAP_INPUT_CHANGED')
    phi,base=channels(result,len(x),x.shape[1],positions)
    coef=np.asarray(estimator.coef_)[positions];intercept=np.asarray(estimator.intercept_)[positions]
    mean=np.mean(background,axis=0)
    formula=(x-mean)[:,:,None]*coef.T[None,:,:]
    formula_base=intercept+coef@mean
    formula_error=maximum_error(phi,formula,'SHAP_FORMULA_MISMATCH')
    baseline_error=maximum_error(base,np.broadcast_to(formula_base,base.shape),'SHAP_BASELINE_MISMATCH')
    native_scores=np.asarray(estimator.decision_function(x))
    require(native_scores.shape==(len(x),3) and np.isfinite(native_scores).all(),'INVALID_CLASS_SCORES')
    scores=native_scores[:,positions]
    reconstructed=base+np.sum(phi,axis=1)
    residual=reconstructed-scores
    additivity_error=maximum_error(reconstructed,scores,'SHAP_ADDITIVITY_FAILURE')
    groups=grouped(phi)
    grouping_error=maximum_error(groups.sum(axis=1),phi.sum(axis=1),'GROUPING_TOTAL_MISMATCH')
    return {'values':phi,'base_values':base,'scores':scores,'reconstructed_scores':reconstructed,
        'grouped_values':groups,'residuals':residual,'verification':{'absolute_tolerance':ATOL,'relative_tolerance':RTOL,
            'boundary_rule':'maximum absolute residual <= 1e-10; no correction of contributions',
            'formula_max_abs_error':formula_error,'baseline_max_abs_error':baseline_error,
            'max_abs_additivity_residual':additivity_error,'max_abs_grouping_residual':grouping_error,
            'class_positions_in_estimator':positions,'shap_axes':'sample, transformed_feature, estimator_class',
            'canonical_axes':'sample, transformed_feature, H/D/A','passed':True}}
