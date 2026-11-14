"""Existing authored qualification helper, without the original test suite imports.

Extracted from test_controlled_models.qualified. This helper reads only the
repository's committed feature-definition metadata; no model or data is loaded.
"""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

from fyp_replay_api.controlled_models import canonical, digest, make_binding


NOW = datetime(2034, 8, 1, 12, tzinfo=timezone.utc)
ROOT = Path(__file__).resolve().parents[1]
FEATURES = json.loads((ROOT / 'fyp/config/experiments/feature_sets-v1.json').read_text(
    encoding='utf-8'))['feature_sets']


def qualified(task='wdl',generation=1):
    col=FEATURES['CS' if task=='goals' else 'C'];binding=make_binding(task,{'id':task,'synthetic_generation':generation},str(generation)*64,'d'*64,col)
    binding['model_version_id']=f'synthetic-{task}-model-v{generation}'
    content=dict(binding=binding,feature_configuration=dict(version='feature-sets-v1',sha256='a'*64,
        input_configuration_version='increment-1-v1',raw_features=col,preprocessing_source_sha256='b'*64,preprocessing_metadata_sha256='c'*64),
        selection_manifest_sha256='d'*64,probability_processing='sigmoid' if task=='ou' else 'raw',
        output_source='poisson_and_poisson_derived' if task=='goals' else 'selected_classifier')
    v=dict(version_id=f'synthetic-qualified-{task}-v{generation}',task=task,content=content,content_sha256=digest(content),
        selection_state='selected_development_candidate',review_state='validated',metadata_verified=True,
        evaluation_reference=dict(id='synthetic-evaluation-v1',sha256='e'*64,stage='validation_selection'),
        evidence_kind='synthetic_test',qualification=None,approval=None)
    docs=[]
    for key,kind in [('qualification','qualification'),('approval','activation_approval')]:
        document=dict(kind=kind,status='approved' if key=='approval' else 'passed',scope='local_development_task_activation_v1',task=task,
            version_content_sha256=v['content_sha256'],configuration_sha256=binding['configuration_sha256'],artifact_sha256=binding['pipelines'][0]['artifact']['sha256'],
            evaluation_sha256=v['evaluation_reference']['sha256'],evaluation_stage='validation_selection',
            recorded_at_utc=NOW.isoformat(),reviewer='Synthetic qualification reviewer')
        if key=='approval':document['qualification_sha256']=v['qualification']['sha256']
        raw=canonical(document);sha=hashlib.sha256(raw).hexdigest();name=f'synthetic-{task}-{generation}-{key}'
        docs.append((name,raw,sha));v[key]=dict(id=name,sha256=sha)
    return v,docs
