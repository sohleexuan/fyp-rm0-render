"""Synthetic in-memory inference contracts. No artifact acquisition or authentication."""
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, version
import platform
import re

import numpy as np
from sklearn.calibration import CalibratedClassifierCV
from sklearn.frozen import FrozenEstimator
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.utils.validation import check_is_fitted

from epl_models.features import feature_columns
from epl_models.metrics import ORDERS
from epl_models.preprocessing import ModelPreprocessor

from .errors import PredictionError, require


BUNDLE_SCHEMA = 'inference-bundle-v1'
COMPONENT_SCHEMA = 'inference-component-v1'


@dataclass(frozen=True)
class Dependency:
    name: str
    version: str


@dataclass(frozen=True)
class Provenance:
    source_id: str
    description: str
    declared_artifact_sha256: str | None = None


@dataclass(frozen=True)
class ComponentMetadata:
    component_id: str
    role: str
    feature_set: str
    raw_features: tuple[str, ...]
    transformed_features: tuple[str, ...]
    preprocessing_id: str
    scale: bool
    class_mapping: tuple[tuple[int, str | int], ...]
    estimator_type: str
    configuration_sha256: str
    code_sha256: str
    provenance: Provenance
    base_component_id: str | None = None
    calibration: str = 'none'
    schema_version: str = COMPONENT_SCHEMA


@dataclass(frozen=True)
class BundleMetadata:
    bundle_id: str
    configuration_sha256: str
    code_sha256: str
    dependencies: tuple[Dependency, ...]
    provenance: Provenance
    schema_version: str = BUNDLE_SCHEMA
    feature_schema_version: str = 'prospective-feature-snapshot-v1'
    feature_policy_version: str = 'prior-date-receipt-cutoff-v1'
    evidence_mode: str = 'synthetic'
    final_test_authorized: bool = False


@dataclass(frozen=True)
class Component:
    metadata: ComponentMetadata
    model: object


@dataclass(frozen=True)
class InferenceBundle:
    metadata: BundleMetadata
    components: tuple[Component, ...]

    def __post_init__(self):
        validate_bundle(self)


def validate_bundle(bundle):
    """Startup validation, including installed dependency versions.

    Digests are declarations only. Neither this check nor prediction authenticates
    artifact bytes, approves a release, or makes untrusted Python safe to execute.
    """
    _validate_bundle(bundle, dependencies=True)


def _text(value):
    return type(value) is str and bool(value.strip()) and not any(ord(c) < 32 for c in value)


def _digest(value):
    return type(value) is str and re.fullmatch('[0-9a-f]{64}', value) is not None


def _synthetic_id(value):
    return _text(value) and value.startswith('synthetic-') and len(value) > 10


def _provenance(value):
    return (type(value) is Provenance and _synthetic_id(value.source_id) and _text(value.description)
            and (value.declared_artifact_sha256 is None or _digest(value.declared_artifact_sha256)))


def component_classes(model, task, component_id):
    try:
        classes = np.asarray(model.classes_)
        valid = (classes.ndim == 1 and np.issubdtype(classes.dtype, np.integer)
                 and len(classes) == len(ORDERS[task])
                 and set(classes.tolist()) == set(range(len(ORDERS[task]))))
    except Exception:
        valid = False
    require(valid, 'INVALID_CLASSES', component_id=component_id)
    return classes.tolist()


def _validate_bundle(bundle, *, dependencies):
    require(type(bundle) is InferenceBundle and type(bundle.metadata) is BundleMetadata,
            'INVALID_BUNDLE_METADATA')
    m = bundle.metadata
    require(m.schema_version == BUNDLE_SCHEMA
            and m.feature_schema_version == 'prospective-feature-snapshot-v1'
            and m.feature_policy_version == 'prior-date-receipt-cutoff-v1', 'UNSUPPORTED_SCHEMA')
    require(_synthetic_id(m.bundle_id) and _digest(m.configuration_sha256) and _digest(m.code_sha256)
            and _provenance(m.provenance) and m.evidence_mode == 'synthetic'
            and m.final_test_authorized is False, 'INVALID_BUNDLE_METADATA')
    require(type(m.dependencies) is tuple and all(type(d) is Dependency for d in m.dependencies),
            'INVALID_BUNDLE_METADATA')
    names = [d.name for d in m.dependencies]
    allowed = {'python', 'numpy', 'scipy', 'pandas', 'scikit-learn', 'joblib', 'threadpoolctl'}
    require(all(type(n) is str for n in names) and len(set(names)) == len(names)
            and {'python', 'numpy', 'scipy', 'pandas', 'scikit-learn'} <= set(names) <= allowed
            and all(_text(d.version) for d in m.dependencies), 'INVALID_BUNDLE_METADATA')
    if dependencies:
        try:
            matches = all(d.version == (platform.python_version() if d.name == 'python' else version(d.name))
                          for d in m.dependencies)
        except PackageNotFoundError:
            matches = False
        require(matches, 'DEPENDENCY_MISMATCH')
    require(type(bundle.components) is tuple and all(type(c) is Component
            and type(c.metadata) is ComponentMetadata for c in bundle.components), 'INVALID_COMPONENT')
    roles = ('wdl_classifier', 'ou_base', 'ou_calibrated', 'home_goals', 'away_goals')
    require(len(bundle.components) == len(roles)
            and sorted(c.metadata.role for c in bundle.components if type(c.metadata.role) is str) == sorted(roles),
            'INVALID_COMPONENT')
    ids = [c.metadata.component_id for c in bundle.components]
    require(all(_synthetic_id(i) for i in ids) and len(set(ids)) == len(ids), 'INVALID_COMPONENT')
    by_role = {c.metadata.role: c for c in bundle.components}
    preprocessor_bindings = {}
    for component in bundle.components:
        cm = component.metadata
        cid = cm.component_id
        require(cm.schema_version == COMPONENT_SCHEMA, 'UNSUPPORTED_SCHEMA', component_id=cid)
        is_goal = cm.role in ('home_goals', 'away_goals')
        expected_set = 'CS' if is_goal else 'C'
        try:
            raw = tuple(feature_columns(expected_set))
        except Exception:
            raise PredictionError('INVALID_PREPROCESSOR', component_id=cid) from None
        transformed = raw + tuple(c + '__missing' for c in raw)
        task = 'wdl' if cm.role == 'wdl_classifier' else 'ou'
        mapping = () if is_goal else tuple(enumerate(ORDERS[task]))
        require(cm.feature_set == expected_set and type(cm.raw_features) is tuple and cm.raw_features == raw
                and type(cm.transformed_features) is tuple and cm.transformed_features == transformed
                and cm.scale is True and _synthetic_id(cm.preprocessing_id)
                and type(cm.class_mapping) is tuple and cm.class_mapping == mapping
                and all(type(pair) is tuple and len(pair) == 2 and type(pair[0]) is int
                        and type(pair[1]) is type(mapping[i][1]) for i, pair in enumerate(cm.class_mapping))
                and cm.configuration_sha256 == m.configuration_sha256 and cm.code_sha256 == m.code_sha256
                and _provenance(cm.provenance), 'INVALID_COMPONENT', component_id=cid)
        pipeline = _validate_fitted_binding(component, by_role.get('ou_base'), raw, transformed)
        prep = pipeline.named_steps['preprocess']
        existing = preprocessor_bindings.setdefault(cm.preprocessing_id, prep)
        require(existing is prep, 'INVALID_PREPROCESSOR', component_id=cid)
        if not is_goal:
            component_classes(component.model, task, cid)


def _validate_fitted_binding(component, base, raw, transformed):
    """Structural checks shared only after each wrapper validates its evidence."""
    cm = component.metadata
    cid = cm.component_id
    if cm.role == 'ou_calibrated':
        require(base is not None and cm.base_component_id == base.metadata.component_id
                and cm.calibration == 'sigmoid'
                and cm.preprocessing_id == base.metadata.preprocessing_id,
                'INVALID_CALIBRATION', component_id=cid)
        _validate_calibration(component.model, base.model, cid)
        pipeline = base.model
    else:
        require(cm.base_component_id is None and cm.calibration == 'none',
                'INVALID_COMPONENT', component_id=cid)
        pipeline = component.model
    _validate_pipeline(pipeline, cm, raw, transformed)
    return pipeline


def _validate_pipeline(pipeline, metadata, raw, transformed):
    cid = metadata.component_id
    try:
        require(type(pipeline) is Pipeline and tuple(name for name, _ in pipeline.steps)
                == ('preprocess', 'estimator') and pipeline.memory is None,
                'INVALID_COMPONENT', component_id=cid)
        prep = pipeline.named_steps['preprocess']
        estimator = pipeline.named_steps['estimator']
        require(type(prep) is ModelPreprocessor and prep.feature_set == metadata.feature_set
                and prep.scale is metadata.scale, 'INVALID_PREPROCESSOR', component_id=cid)
        check_is_fitted(prep, ('medians_', 'scaler_', 'feature_names_in_', 'fit_rows_', 'fallback_columns_'))
        require(tuple(prep.feature_names_in_) == raw and prep.n_features_in_ == len(raw)
                and tuple(prep.get_feature_names_out()) == transformed
                and np.asarray(prep.medians_).shape == (len(raw),) and np.isfinite(prep.medians_).all()
                and type(prep.fit_rows_) is int and prep.fit_rows_ > 0
                and len(set(prep.fallback_columns_)) == len(prep.fallback_columns_)
                and set(prep.fallback_columns_) <= set(raw), 'INVALID_PREPROCESSOR', component_id=cid)
        scaler = prep.scaler_
        require(type(scaler) is StandardScaler and scaler.n_features_in_ == len(raw)
                and scaler.with_mean is True and scaler.with_std is True
                and np.asarray(scaler.mean_).shape == np.asarray(scaler.scale_).shape == (len(raw),)
                and np.isfinite(scaler.mean_).all() and np.isfinite(scaler.scale_).all()
                and (scaler.scale_ > 0).all(), 'INVALID_PREPROCESSOR', component_id=cid)
    except PredictionError:
        raise
    except Exception:
        raise PredictionError('INVALID_PREPROCESSOR', component_id=cid) from None
    try:
        check_is_fitted(estimator)
        require(metadata.estimator_type == type(estimator).__module__ + '.' + type(estimator).__qualname__,
                'INVALID_COMPONENT', component_id=cid)
        method = 'predict' if metadata.role in ('home_goals', 'away_goals') else 'predict_proba'
        require(callable(getattr(estimator, method, None)), 'INVALID_COMPONENT', component_id=cid)
        if hasattr(estimator, 'n_features_in_'):
            require(estimator.n_features_in_ == len(transformed), 'INVALID_COMPONENT', component_id=cid)
    except PredictionError:
        raise
    except Exception:
        raise PredictionError('INVALID_COMPONENT', component_id=cid) from None


def _validate_calibration(model, base, cid):
    try:
        require(type(model) is CalibratedClassifierCV and model.method == 'sigmoid'
                and model.ensemble is False and model.n_jobs == 1
                and type(model.estimator) is FrozenEstimator and model.estimator.estimator is base
                and len(model.calibrated_classifiers_) == 1, 'INVALID_CALIBRATION', component_id=cid)
        fitted = model.calibrated_classifiers_[0]
        require(fitted.estimator is model.estimator and fitted.method == 'sigmoid'
                and np.array_equal(fitted.classes, model.classes_) and len(fitted.calibrators) == 1
                and np.isfinite([fitted.calibrators[0].a_, fitted.calibrators[0].b_]).all(),
                'INVALID_CALIBRATION', component_id=cid)
        component_classes(base, 'ou', cid)
    except PredictionError:
        raise
    except Exception:
        raise PredictionError('INVALID_CALIBRATION', component_id=cid) from None
