"""WDL-only training plans and subset contracts. Metadata/stdlib only.
No dataset discovery, feature creation, model loading, training or Gate startup.
"""
from copy import deepcopy
from dataclasses import dataclass,field
from datetime import date,timedelta
import hashlib
import json
import math
from pathlib import Path
from .controlled_models import canonical,digest,sha
from .training_source_binding import install_development_binding,binding_reasons,verify_sources,SourceBindingError

TRAIN_SEASONS=[f'{y}/{str(y+1)[-2:]}' for y in range(2015,2023)]
COUNTS={'train':3040,'validation_selection':184}
PARAMETERS=dict(C=.01,class_weight=None,max_iter=2000,penalty='l2',random_state=42,solver='lbfgs',tol=1e-8)
SOURCES=('src/epl_models/candidates.py','src/epl_models/preprocessing.py','src/epl_models/features.py',
    'src/epl_models/metrics.py','src/epl_models/splits.py','src/epl_models/validation_data.py','requirements.lock')
FILES={'train':'train.json','validation_selection':'validation-selection.json','lineage':'lineage.json'}
LIMIT_SECONDS=120
WRAPPERS=('wdl_training_contract.py','wdl_training_adapter.py','wdl_training_process.py','wdl_training_worker.py','wdl_training.py','admin_main.py','training_source_binding.py')
WRAPPERS+=('wdl_history.py','wdl_pilot_policy.py','wdl_pilot_inputs.py','wdl_pilot.py','preview_process.py','controlled_models.py')


def require_wdl_spec(spec):
    try:
        if (spec['task']!='wdl' or spec['processing']!='raw' or spec['selected_model_id']!='lr_wdl_C_raw'
            or spec['candidate']!=dict(id='lr_wdl_C',task='wdl',family='lr',feature_set='C',feature_count=21,parameters=PARAMETERS)
            or spec['counts']!=COUNTS or spec['train_seasons']!=TRAIN_SEASONS or spec['evaluation_min_date']!='2024-01-01'
            or spec['evaluation_season']!='2023/24' or spec['configuration_sha256']!=digest(spec['candidate'])
            or set(spec['runtime_versions'])!={'python','numpy','pandas','scipy','scikit-learn','joblib','threadpoolctl','xgboost'}
            or any(not isinstance(v,str) or not v for v in spec['runtime_versions'].values())):raise ValueError()
    except (KeyError,TypeError,ValueError):raise TrainingError('TRAINING_CONFIGURATION_UNSUPPORTED') from None


class TrainingError(ValueError):
    def __init__(self,code,status=409):self.code,self.status=code,status;super().__init__(code)


def read_pinned(path,expected,limit=16_000_000):
    try:
        p=Path(path)
        if not sha(expected):raise ValueError()
        for current in (p,*p.parents):
            if current.is_symlink() or current.exists() and getattr(current.lstat(),'st_file_attributes',0)&0x400:raise ValueError()
        with p.open('rb') as f:raw=f.read(limit+1)
        if len(raw)>limit or hashlib.sha256(raw).hexdigest()!=expected:raise ValueError()
        return raw
    except (ValueError,OSError):raise TrainingError('TRAINING_INPUT_OR_SOURCE_CHANGED') from None


@dataclass
class TrainingPlan:
    spec:dict
    input_files:dict=field(default_factory=dict,repr=False)
    source_files:dict=field(default_factory=dict,repr=False)
    inputs_authorized:bool=False
    wrapper_files:dict=field(default_factory=dict,repr=False)
    execution_root:Path|None=field(default=None,repr=False)

    @property
    def fingerprint(self):return digest(self.spec)
    def blockers(self):
        s=self.spec;reasons=[]
        if (s.get('task')!='wdl' or s.get('processing')!='raw' or s.get('selected_model_id')!='lr_wdl_C_raw'
            or s.get('candidate')!=dict(id='lr_wdl_C',task='wdl',family='lr',feature_set='C',feature_count=21,parameters=PARAMETERS)):
            reasons.append('TRAINING_CONFIGURATION_UNSUPPORTED')
        if (not isinstance(s.get('feature_names'),list) or len(s['feature_names'])!=21 or len(set(s['feature_names']))!=21
            or not all(sha(s.get(k)) for k in ('selection_sha256','configuration_sha256','feature_configuration_sha256','split_source_sha256'))
            or s.get('configuration_sha256')!=digest(s.get('candidate'))):reasons.append('TRAINING_PLAN_UNVERIFIED')
        if s.get('counts')!=COUNTS or s.get('train_seasons')!=TRAIN_SEASONS or s.get('evaluation_season')!='2023/24' or s.get('evaluation_min_date')!='2024-01-01':reasons.append('CHRONOLOGICAL_POLICY_MISMATCH')
        if set(s.get('source_hashes',{}))!=set(SOURCES) or any(not sha(h) for h in s.get('source_hashes',{}).values()):reasons.append('TRAINING_SOURCE_PINS_MISSING')
        if not self.inputs_authorized:reasons.append('TRAINING_INPUT_AUTHORIZATION_MISSING')
        if (set(s.get('input_hashes',{}))!=set(FILES) or any(not sha(h) for h in s.get('input_hashes',{}).values())
            or set(self.input_files)!=set(FILES) or any(Path(p).name!=FILES[k] for k,p in self.input_files.items() if k in FILES)
            or len({Path(p).parent for p in self.input_files.values()})!=1):reasons.append('TRAIN_VALIDATION_SUBSETS_MISSING')
        if set(self.source_files)!=set(SOURCES):reasons.append('TRAINING_SOURCE_PINS_MISSING')
        if set(s.get('adapter_source_hashes',{}))!=set(WRAPPERS) or set(self.wrapper_files)!=set(WRAPPERS):reasons.append('TRAINING_SOURCE_PINS_MISSING')
        reasons.extend(binding_reasons(s))
        if self.execution_root is None:reasons.append('TRAINING_EXECUTION_SOURCE_ROOT_MISSING')
        return sorted(set(reasons))


def selected_plan(reader):
    from .admin_model_versions import SELECTION,FEATURES
    m,state,selection_sha=reader._metadata(SELECTION);features,fs,feature_sha=reader._metadata(FEATURES)
    m=m if isinstance(m,dict) else {};selected=m.get('selected_components',{}).get('wdl',{})
    cols=(features or {}).get('feature_sets',{}).get('C',[])
    candidate={k:selected.get(k) for k in ('task','family','feature_set','feature_count','parameters')};candidate['id']='lr_wdl_C'
    provenance=m.get('provenance',{});hashes=provenance.get('source_and_config_hashes',{})
    spec=dict(plan_id='wdl-raw-train-selection-v1',dataset_snapshot_id=provenance.get('dataset_version','unknown'),
        configuration_id='lr-wdl-C-raw-retrain-v1',task='wdl',processing='raw',selected_model_id=selected.get('id'),
        candidate=candidate,configuration_sha256=digest(candidate),feature_names=cols,
        selection_sha256=selection_sha if state=='valid' else None,feature_configuration_sha256=feature_sha if fs=='valid' else None,
        split_source_sha256=hashes.get('src/epl_models/splits.py'),source_hashes={name:hashes.get(name) for name in SOURCES},
        parent_dataset_hashes=provenance.get('dataset_artifact_hashes',{}),selected_artifact_sha256=m.get('artifact_hashes',{}).get('wdl'),
        train_seasons=TRAIN_SEASONS,counts=COUNTS,evaluation_season='2023/24',evaluation_min_date='2024-01-01',
        input_hashes={},evidence_kind='retained_plan_unqualified',limit_seconds=LIMIT_SECONDS,
        runtime_versions={**{n:provenance.get('versions',{}).get(n) for n in ('numpy','pandas','scipy','scikit-learn','joblib','threadpoolctl','xgboost')},'python':provenance.get('python')},
        adapter_source_hashes={name:hashlib.sha256((Path(__file__).parent/name).read_bytes()).hexdigest() for name in WRAPPERS})
    install_development_binding(spec)
    return TrainingPlan(spec,source_files={name:reader.root/name for name in SOURCES},wrapper_files={name:Path(__file__).parent/name for name in WRAPPERS},execution_root=reader.root)


def validate_subsets(spec,buffers):
    """Consume ONLY explicitly captured train/validation-only JSON, never mixed CSVs."""
    try:
        from .wdl_history import SUBSET,LINEAGE,POLICY,validate_history,history_digest
        v2=spec.get('subset_schema_version')==SUBSET
        if spec.get('subset_schema_version','wdl-training-subset-v1') not in ('wdl-training-subset-v1',SUBSET):raise ValueError()
        lineage=json.loads(buffers['lineage']);parts={};ids=set()
        if v2 and (spec.get('history_policy')!=POLICY or lineage.get('history_policy')!=POLICY):raise ValueError()
        if v2 and set(lineage['partitions'])!=set(COUNTS):raise ValueError()
        if spec.get('execution_source_binding',{}).get('evidence_kind')=='wdl_pilot':
            grant=spec['pilot_input_authorization']
            if (not v2 or lineage.get('input_authorization_id')!=grant['authorization_id']
                or lineage.get('authorized_identity')!=grant['authorized_identity']
                or lineage.get('source_qualification_sha256')!=grant['source_qualification_sha256']):raise ValueError()
        if (lineage['schema_version']!=(LINEAGE if v2 else 'wdl-subset-lineage-v1') or lineage['dataset_snapshot_id']!=spec['dataset_snapshot_id']
            or lineage['parent_dataset_hashes']!=spec['parent_dataset_hashes']
            or lineage['feature_configuration_sha256']!=spec['feature_configuration_sha256']
            or lineage['split_source_sha256']!=spec['split_source_sha256']):raise ValueError()
        for role in COUNTS:
            p=json.loads(buffers[role]);rows=p['rows']
            if p['schema_version']!=(SUBSET if v2 else 'wdl-training-subset-v1') or p['role']!=role or p['feature_names']!=spec['feature_names'] or len(rows)!=COUNTS[role]:raise ValueError()
            season_counts={};dates=[];roster=[]
            for row in rows:
                mid=row['match_id'];day=date.fromisoformat(row['match_date']);season=row['season'];year=int(season[:4])
                if (not isinstance(mid,str) or not mid or len(mid)>200 or mid in ids or day.isoformat()!=row['match_date']
                    or not date(year,7,1)<=day<=date(year+1,8,31) or row['result'] not in ('H','D','A')
                    or len(row['values'])!=21 or any(v is not None and (type(v) not in (int,float) or not math.isfinite(v)) for v in row['values'])
                    or not v2 and date.fromisoformat(row['max_history_date'])>=day):raise ValueError()
                if v2:validate_history(row,spec['feature_names'])
                if role=='train' and season not in TRAIN_SEASONS or role!='train' and (season!='2023/24' or day<date(2024,1,1)):raise ValueError()
                ids.add(mid);dates.append(day);roster.append([mid,season,day.isoformat()]);season_counts[season]=season_counts.get(season,0)+1
            if role=='train' and season_counts!=dict.fromkeys(TRAIN_SEASONS,380):raise ValueError()
            if role=='train' and set(row['result'] for row in rows)!=set(('H','D','A')):raise ValueError()
            association=lineage['partitions'][role]
            expected={'sha256':spec['input_hashes'][role],'rows':len(rows),'roster_sha256':digest(roster)}
            if v2:expected['history_sha256']=history_digest(rows)
            if association!=expected:raise ValueError()
            parts[role]=rows
        if max(r['match_date'] for r in parts['train'])>=min(r['match_date'] for r in parts['validation_selection']):raise ValueError()
        return parts
    except (KeyError,ValueError,TypeError,AttributeError,OverflowError):raise TrainingError('TRAINING_SUBSET_LINEAGE_INVALID') from None


def capture_plan(plan):
    if plan.blockers():raise TrainingError(plan.blockers()[0])
    verify_execution_sources(plan.spec,plan.execution_root)
    verify_pilot_inputs(plan.spec)
    for name,h in plan.spec['adapter_source_hashes'].items():read_pinned(plan.wrapper_files[name],h,2_000_000)
    buffers={name:read_pinned(plan.input_files[name],h) for name,h in plan.spec['input_hashes'].items()}
    validate_subsets(plan.spec,buffers)
    return deepcopy(plan.spec),buffers


def verify_execution_sources(spec,root):
    try:verify_sources(spec,root,read_pinned)
    except SourceBindingError as error:raise TrainingError(error.code) from None


def verify_pilot_inputs(spec):
    if spec.get('execution_source_binding',{}).get('evidence_kind')=='wdl_pilot':
        from .wdl_pilot_policy import verify_input_authorization
        try:verify_input_authorization(spec)
        except ValueError as error:raise TrainingError(str(error)) from None
