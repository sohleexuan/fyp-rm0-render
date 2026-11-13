"""Server-owned selected Poisson CS plan; metadata only, no mixed-data loader."""
from copy import deepcopy
from dataclasses import dataclass
from datetime import date
import hashlib
import json
import math
from pathlib import Path
from .controlled_models import digest,sha
from .schemas import CORE_FEATURES,SHOT_FEATURES
from .wdl_training_contract import (TrainingPlan,TrainingError,read_pinned,verify_execution_sources,
    selected_plan as wdl_plan,TRAIN_SEASONS,COUNTS,FILES,SOURCES as WDL_SOURCES,WRAPPERS as WDL_WRAPPERS)
from .training_source_binding import install_development_binding,binding_reasons

FEATURES=list(CORE_FEATURES+SHOT_FEATURES)
TARGETS=['home_goals','away_goals']
PARAMETERS=dict(alpha=1,fit_intercept=True,max_iter=2000,solver='lbfgs',tol=1e-8)
CANDIDATE=dict(id='poisson_goals_CS',task='goals',family='poisson',feature_set='CS',feature_count=25,parameters=PARAMETERS)
STAGES=['fit_home_away_train','assess_raw_goals_selection']
SOURCES=(*WDL_SOURCES,'src/epl_models/poisson.py')
WRAPPERS=(*WDL_WRAPPERS,'schemas.py','poisson_training_contract.py','poisson_training_adapter.py',
    'poisson_training.py','poisson_training_process.py','poisson_training_worker.py','task_training_policy.py')


def require_poisson_spec(s):
    try:
        if (s['task']!='goals' or s['processing']!='raw' or s['selected_model_id']!='poisson_goals_CS_raw'
            or digest(s['candidate'])!=digest(CANDIDATE) or s['configuration_sha256']!=digest(CANDIDATE)
            or s['counts']!=COUNTS or s['train_seasons']!=TRAIN_SEASONS or s['evaluation_season']!='2023/24'
            or s['evaluation_min_date']!='2024-01-01' or s['feature_names']!=FEATURES or s['target_columns']!=TARGETS
            or s['planned_stages']!=STAGES or s['limit_seconds']!=120
            or set(s['runtime_versions'])!={'python','numpy','pandas','scipy','scikit-learn','joblib','threadpoolctl','xgboost'}
            or any(not isinstance(v,str) or not v for v in s['runtime_versions'].values())):raise ValueError()
    except (KeyError,TypeError,ValueError):raise TrainingError('TRAINING_CONFIGURATION_UNSUPPORTED') from None


@dataclass
class PoissonTrainingPlan(TrainingPlan):
    def blockers(self):
        s=self.spec;reasons=[]
        try:require_poisson_spec(s)
        except TrainingError:reasons.append('TRAINING_CONFIGURATION_UNSUPPORTED')
        if not all(sha(s.get(k)) for k in ('selection_sha256','selected_artifact_sha256','configuration_sha256','feature_configuration_sha256','split_source_sha256')):reasons.append('TRAINING_PLAN_UNVERIFIED')
        if (set(s.get('source_hashes',{}))!=set(SOURCES) or set(self.source_files)!=set(SOURCES)
            or any(not sha(h) for h in s.get('source_hashes',{}).values())
            or set(s.get('adapter_source_hashes',{}))!=set(WRAPPERS) or set(self.wrapper_files)!=set(WRAPPERS)):reasons.append('TRAINING_SOURCE_PINS_MISSING')
        if not self.inputs_authorized:reasons.append('TRAINING_INPUT_AUTHORIZATION_MISSING')
        if (set(s.get('input_hashes',{}))!=set(FILES) or set(self.input_files)!=set(FILES)
            or any(not sha(h) for h in s.get('input_hashes',{}).values())
            or any(Path(p).name!=FILES[k] for k,p in self.input_files.items() if k in FILES)
            or len({Path(p).parent for p in self.input_files.values()})!=1):reasons.append('TRAIN_VALIDATION_SUBSETS_MISSING')
        reasons.extend(binding_reasons(s))
        if self.execution_root is None:reasons.append('TRAINING_EXECUTION_SOURCE_ROOT_MISSING')
        return sorted(set(reasons))


def selected_plan(reader):
    from .admin_model_versions import SELECTION,FEATURES as FEATURE_CONFIG
    base=wdl_plan(reader);s=deepcopy(base.spec);m,state,_=reader._metadata(SELECTION);m=m if isinstance(m,dict) else {}
    features,_,_=reader._metadata(FEATURE_CONFIG);component=m.get('selected_components',{}).get('goals',{})
    candidate={k:component.get(k) for k in ('task','family','feature_set','feature_count','parameters')};candidate['id']='poisson_goals_CS'
    hashes=m.get('provenance',{}).get('source_and_config_hashes',{})
    s.update(plan_id='poisson-cs-raw-train-selection-v1',configuration_id='poisson-goals-CS-raw-retrain-v1',
        task='goals',processing='raw',selected_model_id=component.get('id'),candidate=candidate,
        configuration_sha256=digest(candidate),feature_names=(features or {}).get('feature_sets',{}).get('CS',[]),
        target_columns=TARGETS.copy(),planned_stages=STAGES.copy(),source_hashes={n:hashes.get(n) for n in SOURCES},
        selected_artifact_sha256=m.get('artifact_hashes',{}).get('goals'),
        adapter_source_hashes={n:hashlib.sha256((Path(__file__).parent/n).read_bytes()).hexdigest() for n in WRAPPERS})
    install_development_binding(s)
    return PoissonTrainingPlan(s,source_files={n:reader.root/n for n in SOURCES},
        wrapper_files={n:Path(__file__).parent/n for n in WRAPPERS},execution_root=reader.root)


def validate_subsets(spec,buffers,*,export_grant=None):
    try:
        from .wdl_history import POLICY as HISTORY_POLICY,validate_history,history_digest
        require_poisson_spec(spec);lineage=json.loads(buffers['lineage']);parts={};ids=set()
        v2=spec.get('subset_schema_version')=='goals-training-subset-v2'
        if spec.get('subset_schema_version','poisson-training-subset-v1') not in ('poisson-training-subset-v1','goals-training-subset-v2'):raise ValueError()
        if v2 and (spec.get('history_policy')!=HISTORY_POLICY or lineage.get('history_policy')!=HISTORY_POLICY):raise ValueError()
        from .task_training_policy import validate_lineage_authority
        validate_lineage_authority(spec,lineage,export_grant)
        if (lineage['schema_version']!=('goals-subset-lineage-v2' if v2 else 'poisson-subset-lineage-v1') or lineage['dataset_snapshot_id']!=spec['dataset_snapshot_id']
            or lineage['parent_dataset_hashes']!=spec['parent_dataset_hashes'] or set(lineage['partitions'])!=set(COUNTS)
            or lineage['feature_configuration_sha256']!=spec['feature_configuration_sha256']
            or lineage['split_source_sha256']!=spec['split_source_sha256'] or lineage['target_columns']!=TARGETS):raise ValueError()
        for role,count in COUNTS.items():
            p=json.loads(buffers[role]);rows=p['rows'];seasons={};roster=[]
            if (p['schema_version']!=('goals-training-subset-v2' if v2 else 'poisson-training-subset-v1') or p['role']!=role or p['feature_names']!=FEATURES
                or p['target_columns']!=TARGETS or not isinstance(rows,list) or len(rows)!=count):raise ValueError()
            for row in rows:
                mid=row['match_id'];day=date.fromisoformat(row['match_date']);season=row['season'];year=int(season[:4])
                if (not isinstance(mid,str) or not mid.strip() or len(mid)>200 or mid in ids or day.isoformat()!=row['match_date']
                    or not date(year,7,1)<=day<=date(year+1,8,31)
                    or any(type(row[t]) is not int or row[t]<0 for t in TARGETS)
                    or not isinstance(row['values'],list) or len(row['values'])!=25
                    or any(v is not None and (type(v) not in (int,float) or not math.isfinite(v)) for v in row['values'])
                    or not v2 and date.fromisoformat(row['max_history_date'])>=day):raise ValueError()
                if v2:validate_history(row,spec['feature_names'])
                if role=='train' and season not in TRAIN_SEASONS or role!='train' and (season!='2023/24' or day<date(2024,1,1)):raise ValueError()
                ids.add(mid);seasons[season]=seasons.get(season,0)+1;roster.append([mid,season,day.isoformat()])
            if role=='train' and seasons!=dict.fromkeys(TRAIN_SEASONS,380):raise ValueError()
            expected={'sha256':spec['input_hashes'][role],'rows':count,'roster_sha256':digest(roster)}
            if v2:expected['history_sha256']=history_digest(rows)
            if lineage['partitions'][role]!=expected:raise ValueError()
            parts[role]=rows
        if max(r['match_date'] for r in parts['train'])>=min(r['match_date'] for r in parts['validation_selection']):raise ValueError()
        return parts
    except (KeyError,ValueError,TypeError,AttributeError,OverflowError):raise TrainingError('TRAINING_SUBSET_LINEAGE_INVALID') from None


def capture_plan(plan):
    if plan.blockers():raise TrainingError(plan.blockers()[0])
    verify_execution_sources(plan.spec,plan.execution_root)
    for n,h in plan.spec['adapter_source_hashes'].items():read_pinned(plan.wrapper_files[n],h,2_000_000)
    buffers={n:read_pinned(plan.input_files[n],h) for n,h in plan.spec['input_hashes'].items()}
    validate_subsets(plan.spec,buffers);return deepcopy(plan.spec),buffers
