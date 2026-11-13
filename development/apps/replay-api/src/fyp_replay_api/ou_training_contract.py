"""Server-owned O/U raw-base + frozen sigmoid plan; metadata/stdlib only."""
from copy import deepcopy
from dataclasses import dataclass
from datetime import date
import hashlib
import json
import math
from pathlib import Path
from .controlled_models import digest,sha
from .schemas import CORE_FEATURES
from .wdl_training_contract import (TrainingPlan,TrainingError,read_pinned,selected_plan as wdl_plan,
    TRAIN_SEASONS,PARAMETERS,SOURCES as WDL_SOURCES,WRAPPERS as WDL_WRAPPERS)
from .wdl_training_contract import verify_execution_sources
from .training_source_binding import install_development_binding,binding_reasons

COUNTS={'train':3040,'validation_calibration':196,'validation_selection':184}
FILES={'train':'train.json','validation_calibration':'calibration.json','validation_selection':'validation-selection.json','lineage':'lineage.json'}
SOURCES=(*WDL_SOURCES,'src/epl_models/validation.py','config/experiments/validation_selection-v1.json')
WRAPPERS=(*WDL_WRAPPERS,'schemas.py','ou_training_contract.py','ou_training_adapter.py','ou_training.py','ou_training_process.py','ou_training_worker.py','task_training_policy.py')
CANDIDATE=dict(id='lr_ou_C',task='ou',family='lr',feature_set='C',feature_count=21,parameters=PARAMETERS)
CALIBRATION=dict(method='sigmoid',base_component_id='lr_ou_C_raw',component_id='lr_ou_C_sigmoid',
    frozen_base=True,ensemble=False,n_jobs=1,minimum_class_count=30,fit_partition='validation_calibration')
CLASS_MAPPING=[dict(encoded=0,label='Under',meaning='0–2 total goals'),dict(encoded=1,label='Over',meaning='3 or more total goals')]
STAGES=['fit_base_train','fit_sigmoid_calibration','assess_raw_selection','assess_sigmoid_selection']


def require_ou_spec(s):
    try:
        if (s['task']!='ou' or s['processing']!='sigmoid' or s['selected_model_id']!='lr_ou_C_sigmoid'
            or s['base_model_id']!='lr_ou_C_raw' or s['candidate']!=CANDIDATE or s['counts']!=COUNTS
            or s['train_seasons']!=TRAIN_SEASONS or s['evaluation_season']!='2023/24'
            or s['evaluation_min_date']!='2024-01-01' or s['calibration_max_date_exclusive']!='2024-01-01'
            or s['calibration']!=CALIBRATION or s['calibration_sha256']!=digest(CALIBRATION)
            or s['class_mapping']!=CLASS_MAPPING or s['target_column']!='over_2_5' or s['planned_stages']!=STAGES
            or s['feature_names']!=list(CORE_FEATURES)
            or s['configuration_sha256']!=digest(dict(candidate=CANDIDATE,calibration=CALIBRATION,class_mapping=CLASS_MAPPING))
            or set(s['runtime_versions'])!={'python','numpy','pandas','scipy','scikit-learn','joblib','threadpoolctl','xgboost'}
            or any(not isinstance(v,str) or not v for v in s['runtime_versions'].values())):raise ValueError()
    except (KeyError,TypeError,ValueError):raise TrainingError('TRAINING_CONFIGURATION_UNSUPPORTED') from None


@dataclass
class OuTrainingPlan(TrainingPlan):
    def blockers(self):
        s=self.spec;reasons=[]
        try:require_ou_spec(s)
        except TrainingError:reasons.append('TRAINING_CONFIGURATION_UNSUPPORTED')
        if (not isinstance(s.get('feature_names'),list) or len(s['feature_names'])!=21 or len(set(s['feature_names']))!=21
            or not all(sha(s.get(k)) for k in ('selection_sha256','selected_artifact_sha256','configuration_sha256','feature_configuration_sha256','split_source_sha256','calibration_source_sha256','calibration_sha256'))):reasons.append('TRAINING_PLAN_UNVERIFIED')
        if set(s.get('source_hashes',{}))!=set(SOURCES) or set(self.source_files)!=set(SOURCES) or any(not sha(h) for h in s.get('source_hashes',{}).values()):reasons.append('TRAINING_SOURCE_PINS_MISSING')
        if s.get('calibration_source_sha256')!=s.get('source_hashes',{}).get('src/epl_models/validation.py'):reasons.append('OU_CALIBRATION_EVIDENCE_MISSING')
        if not self.inputs_authorized:reasons.append('TRAINING_INPUT_AUTHORIZATION_MISSING')
        if (set(s.get('input_hashes',{}))!=set(FILES) or set(self.input_files)!=set(FILES)
            or any(not sha(h) for h in s.get('input_hashes',{}).values())
            or any(Path(p).name!=FILES[k] for k,p in self.input_files.items() if k in FILES)
            or len({Path(p).parent for p in self.input_files.values()})!=1):reasons.append('OU_TRAIN_CALIBRATION_SELECTION_MISSING')
        if set(s.get('adapter_source_hashes',{}))!=set(WRAPPERS) or set(self.wrapper_files)!=set(WRAPPERS):reasons.append('TRAINING_SOURCE_PINS_MISSING')
        reasons.extend(binding_reasons(s))
        if self.execution_root is None:reasons.append('TRAINING_EXECUTION_SOURCE_ROOT_MISSING')
        return sorted(set(reasons))


def selected_plan(reader):
    from .admin_model_versions import SELECTION
    base=wdl_plan(reader);s=deepcopy(base.spec);m,state,_=reader._metadata(SELECTION);m=m if isinstance(m,dict) else {}
    component=m.get('selected_components',{}).get('ou',{});hashes=m.get('provenance',{}).get('source_and_config_hashes',{})
    candidate={k:component.get(k) for k in ('task','family','feature_set','feature_count','parameters')};candidate['id']='lr_ou_C'
    s.update(plan_id='ou-sigmoid-train-calibration-selection-v1',configuration_id='lr-ou-C-sigmoid-retrain-v1',
        task='ou',processing='sigmoid',selected_model_id=component.get('id'),base_model_id='lr_ou_C_raw',candidate=candidate,
        configuration_sha256=digest(dict(candidate=candidate,calibration=CALIBRATION,class_mapping=CLASS_MAPPING)),
        counts=COUNTS,calibration_max_date_exclusive='2024-01-01',calibration=deepcopy(CALIBRATION),calibration_sha256=digest(CALIBRATION),
        class_mapping=deepcopy(CLASS_MAPPING),target_column='over_2_5',planned_stages=STAGES,
        source_hashes={n:hashes.get(n) for n in SOURCES},calibration_source_sha256=hashes.get('src/epl_models/validation.py'),
        selected_artifact_sha256=m.get('artifact_hashes',{}).get('ou'),
        adapter_source_hashes={n:hashlib.sha256((Path(__file__).parent/n).read_bytes()).hexdigest() for n in WRAPPERS})
    install_development_binding(s)
    return OuTrainingPlan(s,source_files={n:reader.root/n for n in SOURCES},wrapper_files={n:Path(__file__).parent/n for n in WRAPPERS},execution_root=reader.root)


def validate_subsets(spec,buffers,*,export_grant=None):
    try:
        from .wdl_history import POLICY as HISTORY_POLICY,validate_history,history_digest
        require_ou_spec(spec);lineage=json.loads(buffers['lineage']);parts={};ids=set()
        v2=spec.get('subset_schema_version')=='ou-training-subset-v2'
        if spec.get('subset_schema_version','ou-training-subset-v1') not in ('ou-training-subset-v1','ou-training-subset-v2'):raise ValueError()
        if v2 and (spec.get('history_policy')!=HISTORY_POLICY or lineage.get('history_policy')!=HISTORY_POLICY):raise ValueError()
        from .task_training_policy import validate_lineage_authority
        validate_lineage_authority(spec,lineage,export_grant)
        if (lineage['schema_version']!=('ou-subset-lineage-v2' if v2 else 'ou-subset-lineage-v1') or lineage['dataset_snapshot_id']!=spec['dataset_snapshot_id']
            or lineage['parent_dataset_hashes']!=spec['parent_dataset_hashes'] or lineage['partitions'].keys()!=COUNTS.keys()
            or lineage['feature_configuration_sha256']!=spec['feature_configuration_sha256']
            or lineage['split_source_sha256']!=spec['split_source_sha256'] or lineage['calibration_sha256']!=spec['calibration_sha256']):raise ValueError()
        for role,n in COUNTS.items():
            p=json.loads(buffers[role]);rows=p['rows'];seasons={};class_counts={0:0,1:0};roster=[]
            if p['schema_version']!=('ou-training-subset-v2' if v2 else 'ou-training-subset-v1') or p['role']!=role or p['feature_names']!=spec['feature_names'] or len(rows)!=n:raise ValueError()
            for row in rows:
                mid=row['match_id'];day=date.fromisoformat(row['match_date']);season=row['season'];year=int(season[:4]);y=row['over_2_5']
                if (not isinstance(mid,str) or not mid.strip() or len(mid)>200 or mid in ids or day.isoformat()!=row['match_date']
                    or not date(year,7,1)<=day<=date(year+1,8,31) or type(y) is not int or y not in (0,1)
                    or len(row['values'])!=21 or any(v is not None and (type(v) not in (int,float) or not math.isfinite(v)) for v in row['values'])
                    or not v2 and date.fromisoformat(row['max_history_date'])>=day):raise ValueError()
                if v2:validate_history(row,spec['feature_names'])
                if role=='train':
                    if season not in TRAIN_SEASONS:raise ValueError()
                elif season!='2023/24' or (day<date(2024,1,1))!=(role=='validation_calibration'):raise ValueError()
                ids.add(mid);class_counts[y]+=1;seasons[season]=seasons.get(season,0)+1;roster.append([mid,season,day.isoformat()])
            if role=='train' and (seasons!=dict.fromkeys(TRAIN_SEASONS,380) or min(class_counts.values())==0):raise ValueError()
            if role=='validation_calibration' and min(class_counts.values())<30:raise ValueError()
            expected={'sha256':spec['input_hashes'][role],'rows':n,'roster_sha256':digest(roster)}
            if v2:expected['history_sha256']=history_digest(rows)
            if lineage['partitions'][role]!=expected:raise ValueError()
            parts[role]=rows
        for a,b in [('train','validation_calibration'),('validation_calibration','validation_selection')]:
            if max(r['match_date'] for r in parts[a])>=min(r['match_date'] for r in parts[b]):raise ValueError()
        return parts
    except (KeyError,ValueError,TypeError,AttributeError,OverflowError):raise TrainingError('TRAINING_SUBSET_LINEAGE_INVALID') from None


def capture_plan(plan):
    if plan.blockers():raise TrainingError(plan.blockers()[0])
    verify_execution_sources(plan.spec,plan.execution_root)
    for n,h in plan.spec['adapter_source_hashes'].items():read_pinned(plan.wrapper_files[n],h,2_000_000)
    buffers={n:read_pinned(plan.input_files[n],h) for n,h in plan.spec['input_hashes'].items()}
    validate_subsets(plan.spec,buffers);return deepcopy(plan.spec),buffers
