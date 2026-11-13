"""Explicit local diagnostics only. Importing this module never loads a model.

The website does not construct this runtime. No training, legacy startup, source
acquisition or persistence is invoked. Types/arithmetic reuse existing helpers.
"""
from dataclasses import asdict
import hashlib
import io
import json
import math
from pathlib import Path
from types import SimpleNamespace


class RuntimeFailure(ValueError):
    pass


def _check(value, code):
    if not value: raise RuntimeFailure(code)


def capture_selected(root, *, tasks=None):
    """Authenticate ALL bounded files before any deserialization is possible."""
    from epl_prediction.prospective_startup import (RETAINED_PINS, SELECTION_SHA256, FREEZE_SHA256,
        _check_manifest, _check_freeze)
    directory = Path(root) / 'reports/increment2-v1/published'
    captured = {}
    for name, expected in (('selection_manifest-v1.json', SELECTION_SHA256), ('selection_review_freeze-v1.json', FREEZE_SHA256)):
        with (directory / name).open('rb') as stream: raw = stream.read(262_145)
        _check(len(raw) <= 262_144 and hashlib.sha256(raw).hexdigest() == expected, 'METADATA_DIGEST_MISMATCH')
        captured[name] = json.loads(raw)
    manifest = captured['selection_manifest-v1.json']
    _check_manifest(manifest, RETAINED_PINS)
    _check_freeze(captured['selection_review_freeze-v1.json'], manifest, SELECTION_SHA256)
    for relative in ('config/experiments/feature_sets-v1.json', 'src/epl_models/features.py', 'src/epl_models/preprocessing.py'):
        raw = (Path(root) / relative).read_bytes()
        _check(hashlib.sha256(raw).hexdigest() == manifest['provenance']['source_and_config_hashes'][relative], 'FEATURE_IMPLEMENTATION_MISMATCH')
    buffers = {}
    for pin in RETAINED_PINS:
        if tasks is not None and pin.task not in tasks:continue
        with (Path(root) / pin.path).open('rb') as stream: raw = stream.read(pin.size + 1)
        _check(len(raw) == pin.size and hashlib.sha256(raw).hexdigest() == pin.sha256, 'ARTIFACT_DIGEST_MISMATCH')
        buffers[pin.task] = raw
    return manifest, buffers


def deserialize_captured(buffers):
    import joblib
    return {task: joblib.load(io.BytesIO(raw)) for task, raw in buffers.items()}


def inspect_graphs(graphs, manifest):
    """Use existing fitted graph checks, plus selected parameter/summary equality."""
    from sklearn.linear_model import LogisticRegression, PoissonRegressor
    from epl_prediction.bundle import _validate_pipeline, _validate_calibration, component_classes
    details = {}
    for task, artifact in graphs.items():
        selected = manifest['selected_components'][task]
        _check(type(artifact) is dict and artifact['candidate']['id'] + '_' + artifact['variant'] == selected['id'], 'COMPONENT_ID_MISMATCH')
        _check(all(artifact['candidate'][k] == selected[k] for k in ('family', 'task', 'feature_set', 'feature_count', 'parameters')),
               'COMPONENT_METADATA_MISMATCH')
        raw = tuple(manifest['feature_columns'][task]); transformed = raw + tuple(c + '__missing' for c in raw)
        _check(artifact['feature_columns'] == list(raw) and artifact['output_order'] == manifest['output_orders'][task]
            and artifact['kind'] == ('goals' if task == 'goals' else 'classifier'), 'ARTIFACT_SCHEMA_MISMATCH')
        pipelines = artifact['models'] if task == 'goals' else {task: artifact['base_pipeline'] if task == 'ou' else artifact['model']}
        expected_names = {'home_goals', 'away_goals'} if task == 'goals' else {task}
        _check(set(pipelines) == expected_names, 'PIPELINE_SET_MISMATCH')
        if task == 'goals':
            _check(pipelines['home_goals'] is not pipelines['away_goals'] and
                pipelines['home_goals'].named_steps['preprocess'] is not pipelines['away_goals'].named_steps['preprocess'], 'PIPELINE_ALIAS_CONFLICT')
        details[task] = []
        for name, pipeline in pipelines.items():
            estimator_type = PoissonRegressor if task == 'goals' else LogisticRegression
            metadata = SimpleNamespace(component_id=selected['id'], feature_set=selected['feature_set'], scale=True,
                role=name if task == 'goals' else 'wdl_classifier' if task == 'wdl' else 'ou_base',
                estimator_type=estimator_type.__module__ + '.' + estimator_type.__qualname__)
            _validate_pipeline(pipeline, metadata, raw, transformed)
            prep, estimator = pipeline.named_steps['preprocess'], pipeline.named_steps['estimator']
            _check(type(estimator) is estimator_type and estimator.n_features_in_ == len(transformed)
                and all(estimator.get_params()[k] == v for k, v in selected['parameters'].items()), 'ESTIMATOR_MISMATCH')
            _check(prep.summary() == manifest['preprocessing_metadata'][task][name], 'FITTED_SUMMARY_MISMATCH')
            if task != 'goals': component_classes(pipeline, task, selected['id'])
            details[task].append({'pipeline': name, 'raw_dimension': len(raw), 'transformed_dimension': len(transformed),
                'fit_rows': prep.fit_rows_, 'summary_matches': True, 'fitted_checks_passed': True})
        if task == 'ou':
            _validate_calibration(artifact['model'], artifact['base_pipeline'], selected['id'])
            component_classes(artifact['model'], 'ou', selected['id'])
    return details


def load_diagnostic_runtime(root, *, version_pin=None, candidate_policy=None):
    """Explicit guarded worker/diagnostic boundary; never application startup."""
    if version_pin is not None:
        from .controlled_models import verify_pin
        verify_pin(version_pin)
        if any('training' in v['content'] for v in version_pin['tasks'].values()):
            from .candidate_runtime_policy import configured_policy,WdlRuntimePolicy
            policy=candidate_policy or configured_policy()
            _check(type(policy) is WdlRuntimePolicy,'TRAINING_CANDIDATE_EXECUTION_NOT_QUALIFIED')
            return _load_wdl_candidate(root,version_pin,policy)
    import importlib.metadata
    import platform
    from epl_prediction.prospective_startup import VERSIONS, _contained_bindings, RETAINED_PINS, SELECTION_SHA256
    measured = tuple((name, platform.python_version() if name == 'python' else importlib.metadata.version(name)) for name, _ in VERSIONS)
    _check(measured == VERSIONS, 'DEPENDENCY_MISMATCH')
    manifest, buffers = capture_selected(root)
    bindings = _contained_bindings(manifest, RETAINED_PINS, SELECTION_SHA256, synthetic=False)
    if version_pin is not None:
        from .controlled_models import check_runtime_bindings
        check_runtime_bindings(version_pin, bindings)
    graphs = deserialize_captured(buffers)
    inspected = inspect_graphs(graphs, manifest)
    return DiagnosticRuntime(graphs, bindings), {'versions': dict(measured), 'artifacts':
        {task: {'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest(), 'loaded': True} for task, raw in buffers.items()},
        'pipelines': inspected, 'ou_base_link_verified': True, 'ordinary_dispatch_enabled': False}


def _load_wdl_candidate(root,pin,policy):
    from .controlled_models import check_runtime_bindings,digest
    _check(Path(root).absolute()==Path(policy.roots.original).absolute(),'WDL_RUNTIME_NAMESPACE_MISMATCH')
    content,buffers,raw=policy.startup(pin)
    if content.get('schema_version')=='task-runtime-set-v1':
        from .candidate_runtime_policy import runtime_association
        return _load_task_candidate_capture(root,pin['tasks'],policy,content,buffers,raw,
            check_bindings=lambda bindings:check_runtime_bindings(pin,bindings),association=runtime_association(pin))
    return _load_wdl_candidate_capture(root,pin['tasks']['wdl'],policy,content,buffers,raw,
        check_bindings=lambda bindings:check_runtime_bindings(pin,bindings),
        association=dict(binding_sha256=digest(pin['runtime_binding']),policy_reference=pin['runtime_binding']['policy_reference'],
            policy_content_sha256=pin['runtime_binding']['policy_content_sha256'],state_verified=True))


def load_candidate_verification(root,versions,*,candidate_policy=None,enabled=False,authorized=False):
    """Default-off offline entry sharing the actual complete three-task loader.

    A trusted one-shot tool supplies an authenticated policy and exact versions.
    No activation store, event, execution pin, selected-WDL fallback or website
    composition is created. Existing production admission is unchanged.
    """
    from .candidate_runtime_policy import WdlRuntimePolicy
    from .controlled_models import binding_reasons,binding_document,canonical,digest
    from copy import deepcopy
    _check(enabled is True and authorized is True,'WDL_VERIFICATION_DISABLED')
    _check(type(candidate_policy) is WdlRuntimePolicy,'TRAINING_CANDIDATE_EXECUTION_NOT_QUALIFIED')
    _check(type(versions) is dict and set(versions)=={'wdl','ou','goals'} and all(
        type(v) is dict and v.get('task')==task and not binding_reasons(v) for task,v in versions.items()),
        'WDL_VERIFICATION_TASK_BINDINGS_INVALID')
    versions=deepcopy(versions)
    policy=candidate_policy
    _check(Path(root).absolute()==Path(policy.roots.original).absolute(),'WDL_RUNTIME_NAMESPACE_MISMATCH')
    content=policy.versions_metadata(versions)
    buffers=policy.capture_sources(content)
    if content.get('schema_version')=='task-runtime-set-v1':
        captured={t:policy.candidate_artifact(versions[t]) for t in content['tasks']}
        expected={t:v['content']['binding'] for t,v in versions.items()}
        def check(bindings):
            _check(canonical({b.task:binding_document(b) for b in bindings})==canonical(expected),'PINNED_RUNTIME_BINDING_MISMATCH')
        runtime,loading=_load_task_candidate_capture(root,versions,policy,content,buffers,{t:b for t,(b,_) in captured.items()},
            check_bindings=check,association=dict(versions_sha256=digest(versions),state_verified=True,offline_verification=True))
        runtime._offline_verification=True;loading['offline_verification']=True
        return runtime,loading
    raw,file_id=policy.candidate_artifact(versions['wdl'])
    expected={t:v['content']['binding'] for t,v in versions.items()}
    def check(bindings):
        _check(canonical({b.task:binding_document(b) for b in bindings})==canonical(expected),'PINNED_RUNTIME_BINDING_MISMATCH')
    runtime,loading=_load_wdl_candidate_capture(root,versions['wdl'],policy,content,buffers,raw,check_bindings=check,
        association=dict(policy_reference=policy.reference,policy_content_sha256=digest(content),
            versions_sha256=digest(versions),artifact_identity=file_id,state_verified=True))
    runtime._offline_verification=True
    loading['offline_verification']=True
    return runtime,loading


def _load_wdl_candidate_capture(root,version,policy,content,buffers,raw,*,check_bindings,association):
    """One shared deserialization/inspection path; authentication precedes entry."""
    from .candidate_runtime_sources import captured_sources
    from .candidate_runtime_graph import inspect_candidate,task_binding
    _check(Path(root).absolute()==Path(policy.roots.original).absolute(),'WDL_RUNTIME_NAMESPACE_MISMATCH')
    with captured_sources(content,buffers,policy.roots) as guard_report:
        from epl_prediction.prospective_startup import _contained_bindings,RETAINED_PINS,SELECTION_SHA256,VERSIONS
        # startup()/the offline entry already checked the actual interpreter and
        # complete inventory against this authority using the fixed runtime site.
        # Reuse that checked inventory; a second global sys.path lookup would
        # introduce unrelated archive queries after qualification.
        r=content['runtime']
        measured=tuple((n,r['python_version'] if n=='python' else r['inventory'].get(n)) for n,_ in VERSIONS)
        _check(measured==VERSIONS,'DEPENDENCY_MISMATCH')
        manifest,selected=capture_selected(root,tasks={'ou','goals'})
        bindings=(task_binding(version['content']['binding']),)+_contained_bindings(manifest,
            tuple(p for p in RETAINED_PINS if p.task!='wdl'),SELECTION_SHA256,synthetic=False)
        check_bindings(bindings)
        graphs=deserialize_captured({'wdl':raw,**selected})
        detail,api=inspect_candidate(graphs['wdl'],version,content)
        inspected=inspect_graphs({t:g for t,g in graphs.items() if t!='wdl'},manifest)
        inspected['wdl']=[detail]
        runtime=DiagnosticRuntime(graphs,bindings)
        runtime._candidate_capture=(content,buffers,policy.roots,api)
        runtime._candidate_guard_report=guard_report
        loading={'versions':dict(measured),'artifacts':{t:{'bytes':len(b),'sha256':hashlib.sha256(b).hexdigest(),'loaded':True} for t,b in {'wdl':raw,**selected}.items()},
            'pipelines':inspected,'ou_base_link_verified':True,'ordinary_dispatch_enabled':False,
            'candidate_runtime':association}
        return runtime,loading


def _load_task_candidate_capture(root,versions,policy,content,buffers,raws,*,check_bindings,association,inspection_state_capture=None):
    """Shared guarded core for any complete retained/job-owned task combination."""
    from .candidate_runtime_sources import captured_sources
    from .candidate_runtime_graph import inspect_candidate,inspect_task_candidate,task_binding
    _check(Path(root).absolute()==Path(policy.roots.original).absolute(),'WDL_RUNTIME_NAMESPACE_MISMATCH')
    tasks=set(content['tasks']);_check(set(versions)=={'wdl','ou','goals'} and set(raws)==tasks,'WDL_RUNTIME_TASK_UNSUPPORTED')
    if inspection_state_capture is not None:
        # Trusted offline-tool seam only. Business entry points never supply it.
        # An observed witness is not a qualification, approval or activation pin.
        _check(content.get('schema_version')=='task-inspection-capture-v1' and tasks=={'ou','goals'}
            and all(set(c)=={'state_protocol'} and c['state_protocol']=='task-fitted-primitive-v1' for c in content['tasks'].values())
            and 'training' not in versions['wdl']['content'] and association.get('verification_only') is True
            and association.get('business_runtime_qualification','missing') is None and association.get('activation','missing') is None,
            'TASK_INSPECTION_SCOPE_INVALID')
    with captured_sources(content,buffers,policy.roots) as guard_report:
        from epl_prediction.prospective_startup import _contained_bindings,RETAINED_PINS,SELECTION_SHA256,VERSIONS
        r=content['runtime'];measured=tuple((n,r['python_version'] if n=='python' else r['inventory'].get(n)) for n,_ in VERSIONS)
        _check(measured==VERSIONS,'DEPENDENCY_MISMATCH')
        manifest,selected=capture_selected(root,tasks=set(versions)-tasks)
        retained={b.task:b for b in _contained_bindings(manifest,tuple(p for p in RETAINED_PINS if p.task not in tasks),SELECTION_SHA256,synthetic=False)}
        bindings=tuple(task_binding(versions[t]['content']['binding']) if t in tasks else retained[t] for t in ('wdl','ou','goals'))
        check_bindings(bindings)  # BEFORE deserialization; no task fallback.
        captured={**selected,**raws};graphs=deserialize_captured(captured)
        if inspection_state_capture is not None:
            from copy import deepcopy
            from .controlled_models import sha
            states=inspection_state_capture(graphs,versions)
            _check(type(states) is dict and set(states)==tasks and all(sha(h) for h in states.values()),'TASK_INSPECTION_STATE_INVALID')
            content=deepcopy(content)
            for task,h in states.items():content['tasks'][task]['fitted_state_sha256']=h
        inspected=inspect_graphs({t:g for t,g in graphs.items() if t not in tasks},manifest);apis={}
        for task in sorted(tasks):
            checker=inspect_candidate if task=='wdl' else inspect_task_candidate
            detail,apis[task]=checker(graphs[task],versions[task],content['tasks'][task])
            inspected[task]=[detail] if task=='wdl' else detail
        runtime=DiagnosticRuntime(graphs,bindings)
        runtime._candidate_task_capture=(content,buffers,policy.roots,apis)
        runtime._candidate_guard_report=guard_report
        if inspection_state_capture is not None:runtime._inspection_only=True
        return runtime,dict(versions=dict(measured),artifacts={t:dict(bytes=len(b),sha256=hashlib.sha256(b).hexdigest(),loaded=True) for t,b in captured.items()},
            pipelines=inspected,ou_base_link_verified=True,ordinary_dispatch_enabled=False,candidate_runtime=association)


def resolve_training_artifact(service,version_id):
    """Resolve the existing three job-owned formats to authenticated captured bytes.

    No deserializer, model import or execution is reachable here. The fixed layout
    documents the graph to inspect in a separately qualified future load.
    """
    from .candidate_handoff import artifact_layout
    version,raw,evaluation=service.capture_candidate(version_id)
    layout=artifact_layout(version['task'])
    _check(version['content']['artifact_resolution']==layout,'ARTIFACT_SCHEMA_MISMATCH')
    return dict(version=version,layout=layout,artifact_bytes=raw,evaluation_bytes=evaluation,
        fitted_graph_inspected=False,execution_eligible=False)


def task_frame(task_input, match_id):
    import pandas as pd
    task_input.__post_init__()
    return pd.DataFrame([task_input.raw_values], columns=list(task_input.raw_features), dtype=float,
                        index=pd.Index([match_id], name='match_id'))


def predict_fitted_ou(artifact, frame, component_id):
    """Read the one authenticated binary sigmoid graph without LabelEncoder.fit.

    This is the selected ensemble=False, one-calibrator case only. The ordinary
    sklearn predictor fits a temporary label encoder; operation guards must keep
    refusing that call, so do not invoke it or create a fitting exception.
    """
    import numpy as np
    from sklearn.calibration import CalibratedClassifierCV, _CalibratedClassifier, _SigmoidCalibration
    from sklearn.frozen import FrozenEstimator
    from epl_prediction.bundle import component_classes
    model, base = artifact['model'], artifact['base_pipeline']
    _check(type(model) is CalibratedClassifierCV and model.method == 'sigmoid'
        and model.ensemble is False and model.n_jobs == 1
        and type(model.estimator) is FrozenEstimator and model.estimator.estimator is base
        and len(model.calibrated_classifiers_) == 1, 'INVALID_CALIBRATION')
    fitted = model.calibrated_classifiers_[0]
    _check(type(fitted) is _CalibratedClassifier and fitted.estimator is model.estimator
        and fitted.method == 'sigmoid' and len(fitted.calibrators) == 1
        and type(fitted.calibrators[0]) is _SigmoidCalibration
        and tuple(component_classes(model, 'ou', component_id)) == (0, 1)
        and tuple(component_classes(fitted.estimator, 'ou', component_id)) == (0, 1)
        and tuple(fitted.classes) == (0, 1), 'INVALID_CALIBRATION')
    # For this binary graph sklearn selects the frozen LR decision function,
    # puts the sole sigmoid output in column 1, then makes column 0 explicit.
    scores = np.asarray(fitted.estimator.decision_function(frame))
    _check(scores.shape == (len(frame),) and scores.dtype.kind in 'fiu', 'INVALID_PROBABILITIES')
    # Match CalibratedClassifierCV's float64 accumulator before complementing.
    positive = np.asarray(fitted.calibrators[0].predict(scores), dtype=float)
    _check(positive.shape == scores.shape and positive.dtype.kind in 'fiu'
        and np.isfinite(positive).all() and all(0 <= float(v) <= 1 for v in positive), 'INVALID_PROBABILITIES')
    return np.column_stack((1 - positive, positive))


def predict_task(artifact, task_input, match_id):
    import numpy as np
    from epl_prediction.bundle import component_classes
    from epl_prediction.prospective_contracts import ClassifierValues, PoissonValues, Scoreline
    frame = task_frame(task_input, match_id)
    task = task_input.binding.task
    pipelines = artifact['models'] if task == 'goals' else {task: artifact['base_pipeline'] if task == 'ou' else artifact['model']}
    transforms = []
    for name, pipeline in pipelines.items():
        output = pipeline.named_steps['preprocess'].transform(frame)
        _check(output.shape == (1, 2 * len(frame.columns)) and np.isfinite(output).all(), 'INVALID_TRANSFORM')
        transforms.append({'pipeline': name, 'shape': list(output.shape), 'finite': True,
            'missing_indicator_values': output[0, len(frame.columns):].tolist(),
            'raw_columns': list(frame.columns)})
    if task == 'goals':
        from epl_prediction.prediction import _poisson_output
        rates = [np.asarray(artifact['models'][key].predict(frame)) for key in ('home_goals', 'away_goals')]
        _check(all(a.shape == (1,) and a.dtype.kind in 'fiu' and np.isfinite(a).all() and a[0] > 0 for a in rates), 'INVALID_RATES')
        original = _poisson_output(float(rates[0][0]), float(rates[1][0]), task_input.top_scorelines, None)
        result = PoissonValues(original.expected_home_goals, original.expected_away_goals, original.K, original.tail_mass,
            original.raw_matrix, original.matrix, original.home_goal_distribution, original.away_goal_distribution,
            original.wdl.probabilities, original.ou.probabilities,
            tuple(Scoreline(s.home_goals, s.away_goals, s.probability) for s in original.top_scorelines))
    else:
        classes = component_classes(artifact['model'], task, task_input.binding.configuration_id)
        array = np.asarray(predict_fitted_ou(artifact, frame, task_input.binding.configuration_id)
            if task == 'ou' else artifact['model'].predict_proba(frame))
        _check(array.shape == (1, len(classes)) and array.dtype.kind in 'fiu', 'INVALID_PROBABILITIES')
        result = ClassifierValues(tuple(classes), tuple(float(v) for v in array[0]), 'raw' if task == 'wdl' else 'fitted_sigmoid')
    return result, transforms


def validate_output(binding, output):
    from epl_prediction.prospective_adapter import _classifier
    from epl_prediction.prospective_contracts import validate_poisson
    if binding.task == 'goals':
        validate_poisson(output)
        return {**asdict(output), 'origin': 'selected_poisson_role', 'calibration': 'none',
            'derived_wdl_origin': 'poisson_derived', 'derived_ou_origin': 'poisson_derived'}
    return asdict(_classifier(output, binding))


class DiagnosticRuntime:
    def __init__(self, graphs, bindings):
        self.graphs, self.bindings = graphs, bindings

    def run(self, snapshot, *, clock, predictor=predict_task):
        _check(not getattr(self,'_inspection_only',False),'TASK_INSPECTION_NOT_BUSINESS_RUNTIME')
        if hasattr(self,'_candidate_task_capture'):
            from .candidate_runtime_sources import captured_sources
            from .candidate_runtime_graph import state_digest,task_state_digest
            content,buffers,roots,apis=self._candidate_task_capture
            def check_states():
                for task,c in content['tasks'].items():
                    observed=state_digest(self.graphs[task]['model'],apis[task]) if task=='wdl' else task_state_digest(self.graphs[task],apis[task])
                    _check(observed==c['fitted_state_sha256'],'WDL_RUNTIME_FITTED_STATE_MISMATCH')
            with captured_sources(content,buffers,roots):
                check_states();result=self._run(snapshot,clock=clock,predictor=predictor);check_states();return result
        if hasattr(self,'_candidate_capture'):
            from .candidate_runtime_sources import captured_sources
            from .candidate_runtime_graph import state_digest
            content,buffers,roots,api=self._candidate_capture
            with captured_sources(content,buffers,roots):
                _check(state_digest(self.graphs['wdl']['model'],api)==content['fitted_state_sha256'],'WDL_RUNTIME_FITTED_STATE_MISMATCH')
                result=self._run(snapshot,clock=clock,predictor=predictor)
                _check(state_digest(self.graphs['wdl']['model'],api)==content['fitted_state_sha256'],'WDL_RUNTIME_FITTED_STATE_MISMATCH')
                return result
        return self._run(snapshot,clock=clock,predictor=predictor)

    def _run(self, snapshot, *, clock, predictor):
        from epl_prediction.prospective_contracts import TaskInput
        from epl_prediction.serialization import content_sha256
        _check(snapshot.information_cutoff_utc <= clock() < snapshot.fixture.kickoff_at_utc, 'INVALID_DIAGNOSTIC_TIME')
        fingerprint = content_sha256(snapshot)
        results = {}
        for binding in self.bindings:
            task = binding.task
            item = dict(status='unavailable', model_id=binding.configuration_id,
                processing='sigmoid' if task == 'ou' else 'raw', output=None, reason=None)
            try:
                columns = binding.pipelines[0].raw_features
                task_input = TaskInput(binding, fingerprint, columns, tuple(snapshot.feature_map[c] for c in columns),
                                      top_scorelines=5 if task == 'goals' else None)
                output, transforms = predictor(self.graphs[task], task_input, snapshot.fixture_id)
                checked = validate_output(binding, output)
                _check(task != 'goals' or len(output.top_scorelines) == 5, 'INVALID_SCORELINE_COUNT')
                _check(content_sha256(snapshot) == fingerprint, 'INPUT_MUTATION')
                item.update(status='computed', output=checked, transforms=transforms)
            except Exception:
                item.update(reason='TASK_EXECUTION_OR_OUTPUT_INVALID', output=None)
            results[task] = item
        completion = clock()
        _check(snapshot.information_cutoff_utc <= completion < snapshot.fixture.kickoff_at_utc, 'COMPLETION_NOT_BEFORE_KICKOFF')
        return {'evidence_mode': 'local_development_diagnostic', 'predictions_available': False,
            'publishable': False, 'completed_at_utc': completion.isoformat(), 'tasks': results}
