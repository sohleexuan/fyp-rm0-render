"""Bounded review-reference structure, not a decision authority or model loader.

Only the authenticated task resolver builds production snapshots. Store/pin shape
checks authenticate no approval by themselves; current eligibility is rechecked
against server-pinned evidence by ControlledModelService.
"""
from copy import deepcopy
from .controlled_models import canonical,identifier,sha,VersionError

SCHEMA='wdl-activation-review-snapshot-v1'
FIELDS={'schema_version','task','candidate_id','content_sha256','review_proof_sha256','qualification','activation_approval'}
MAX_BYTES=4096


def needs_review(version):
    return isinstance(version,dict) and version.get('task') in ('wdl','ou','goals') and isinstance(version.get('content'),dict) and 'training' in version['content']


def valid_snapshot(snapshot,version):
    try:
        if (not needs_review(version) or type(snapshot) is not dict or set(snapshot)!=FIELDS
            or len(canonical(snapshot))>MAX_BYTES or snapshot['schema_version']!=(SCHEMA if version['task']=='wdl' else 'task-activation-review-snapshot-v1') or snapshot['task']!=version['task']
            or snapshot['candidate_id']!=version['version_id'] or snapshot['content_sha256']!=version['content_sha256']
            or not identifier(snapshot['candidate_id']) or not sha(snapshot['content_sha256']) or not sha(snapshot['review_proof_sha256'])):return False
        q=snapshot['qualification'];a=snapshot['activation_approval']
        return (type(q) is dict and set(q)=={'id','sha256'} and identifier(q['id']) and sha(q['sha256'])
            and type(a) is dict and set(a)=={'id','sha256','qualification_sha256'} and identifier(a['id']) and sha(a['sha256'])
            and a['qualification_sha256']==q['sha256'] and a['id']!=q['id'] and a['sha256']!=q['sha256'])
    except (KeyError,TypeError,ValueError,RecursionError):return False


def snapshot_from_authenticated_review(version,review):
    """Private-to-server composition: caller must first authenticate all evidence."""
    if (review['technical_inspection']['state']!='passed' or review['qualification_decision']['state']!='passed'
        or review['activation_approval']['state']!='approved'):return None
    q=deepcopy(review['qualification_decision']['reference']);a=deepcopy(review['activation_approval']['reference'])
    a['qualification_sha256']=q['sha256']
    value=dict(schema_version=SCHEMA if version['task']=='wdl' else 'task-activation-review-snapshot-v1',task=version['task'],candidate_id=version['version_id'],content_sha256=version['content_sha256'],
        review_proof_sha256=review['binding_sha256'],qualification=q,activation_approval=a)
    if not valid_snapshot(value,version):raise VersionError('REVIEW_SNAPSHOT_INVALID')
    return value
