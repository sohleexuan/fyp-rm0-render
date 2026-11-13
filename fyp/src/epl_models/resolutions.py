"""Append-only resolution of the frozen candidate roster from reviewed evidence."""

from collections import Counter
import hashlib
import json

from .features import ROOT

COMMIT='f69a3f2cf4f6569765507dfba7ff9c2955443f49'
PUB='reports/increment2-v1/published/'
ROSTER='config/experiments/final_test_roster-v1.json'
SHORTLIST=PUB+'experimental_validation_shortlist-v1.json'
METRICS=PUB+'validation_metrics-v1.json'
MANIFEST=PUB+'selection_manifest-v1.json'
SUPPORT=PUB+'validation_feature_support-v1.json'
CORE=PUB+'core_hyperparameters-v1.json'
from .frozen_evidence import candidate_bytes, path_for
from .frozen_evidence import CandidateEvidenceId, repo_path, validate_relative
CANDIDATE_EVIDENCE=frozenset(m.value for m in CandidateEvidenceId)


def digest(raw):return hashlib.sha256(raw).hexdigest()


def read_evidence(identifier):return json.loads(candidate_bytes(identifier))


def evidence_hash(identifier):
    if type(identifier) is not CandidateEvidenceId:raise ValueError('Expected CandidateEvidenceId')
    path=path_for(identifier)
    raw=repo_path(path,CANDIDATE_EVIDENCE).read_bytes()
    pinned=candidate_bytes(identifier)
    if raw.replace(b'\r\n',b'\n')!=pinned.replace(b'\r\n',b'\n'):
        raise ValueError('Referenced evidence differs from reviewed commit')
    return digest(pinned)


def pointer(document,location):
    value=document
    for key in location.removeprefix('/').split('/'):
        value=value[int(key)] if isinstance(value,list) else value[key.replace('~1','/').replace('~0','~')]
    return value


def build_ledger():
    roster=read_evidence(CandidateEvidenceId.ROSTER)['entries'];short=read_evidence(CandidateEvidenceId.SHORTLIST)
    metrics=read_evidence(CandidateEvidenceId.METRICS);manifest=read_evidence(CandidateEvidenceId.MANIFEST);support=read_evidence(CandidateEvidenceId.SUPPORT)
    core=read_evidence(CandidateEvidenceId.CORE)
    if len(roster)!=55 or len({r['id'] for r in roster})!=55:raise ValueError('Expected 55 unique candidate IDs')
    selected={r['id'] for r in manifest['selected_components'].values()};entries=[]
    for c in roster:
        identity=c['id'];task=c['task'];family=c['family'];fs=c['feature_set']
        r=dict(candidate_id=identity,task=task,model_family=family,feature_set_id=fs,
               variant_or_calibration=c['variant'],resolution_status='unresolved',resolution_stage='evidence',
               reason_code='insufficient_committed_evidence',reason='No matching committed decision',
               eligible_for_validation=False,eligible_for_final_selection=False,
               evidence_file=ROSTER,evidence_record_or_pointer=f'/entries/{roster.index(c)}',
               resolved_rule='Insufficient evidence blocks readiness')
        value=next((x for x in metrics['candidates'] if x['id']==identity),None)
        excluded=next((x for x in short['comparisons'] if (x['family'],x['task'],x['feature_set'])==(family,task,fs)
                       and not x['eligible_for_validation']),None)
        if excluded is not None:
            r.update(resolution_status='resolved_not_selected',resolution_stage='development',
                     reason_code='development_feature_set_not_admitted',reason=excluded['rejection_reason'],
                     evidence_file=SHORTLIST,evidence_record_or_pointer=f"/comparisons/{short['comparisons'].index(excluded)}",
                     resolved_rule='At least 3 of 4 improving development folds and mean improvement >=0.005',
                     compared_metric=excluded['primary_metric'],metric_delta=excluded['mean_delta'],
                     parameters=excluded['parameters'])
        elif value is not None:
            r.update(resolution_status='resolved_not_selected',resolution_stage='validation',eligible_for_validation=True,
                     eligible_for_final_selection=value['eligible'] and value['status']=='ok',
                     evidence_file=METRICS,evidence_record_or_pointer=f"/candidates/{metrics['candidates'].index(value)}",
                     parameters=value['parameters'])
            metric='mean_poisson_deviance' if task=='goals' else 'log_loss'
            failed_support=next((x for x in support['comparisons'] if x['experimental_id']==identity.removesuffix('_sigmoid')+'_raw'
                                 and not x['supported']),None)
            # Raw IDs already end in _raw; both variants bind to the same raw comparison.
            if c['variant']=='raw':failed_support=next((x for x in support['comparisons'] if x['experimental_id']==identity and not x['supported']),None)
            if failed_support is not None:
                r.update(reason_code='validation_feature_support_failed',reason=failed_support['reason'],
                         resolved_rule='Raw core loss minus experimental loss must be strictly positive; both variants rejected otherwise',
                         evidence_file=SUPPORT,evidence_record_or_pointer=f"/comparisons/{support['comparisons'].index(failed_support)}",
                         compared_metric=metric,metric_delta=failed_support['improvement'],eligible_for_final_selection=False)
            elif identity in selected:
                r.update(resolution_status='selected',reason_code='selected_final_component',reason='Reviewed final component',
                         resolved_rule='Eligible minimum loss +0.005 pool then frozen simplicity tuple')
            elif family=='frequency':
                r.update(reason_code='reference_only_not_selectable',reason='Historical classification reference only',
                         resolved_rule='User-approved validation selection excludes historical frequency references')
            elif value['status']!='ok':
                r.update(resolution_status='failed',reason_code='execution_failed',reason=value['reason'],
                         resolved_rule='Recorded execution or convergence failure makes candidate unavailable')
            elif identity in metrics['selection'][task]['tolerance_pool']:
                r.update(reason_code='validation_simplicity_tiebreak_not_selected',reason='Lost the frozen simplicity ordering inside the tolerance pool',
                         resolved_rule='Fewer features; goals mean reference first, classifiers raw first then LR/derived/RF/XGB; candidate ID')
            else:
                r.update(reason_code='validation_primary_metric_not_selected',reason='Outside the eligible minimum +0.005 pool',
                         resolved_rule='Primary loss must be within 0.005 of the eligible minimum')
            if value['metrics'] is not None:
                r.update(compared_metric=metric,primary_metric_value=value['metrics'][metric])
                if failed_support is None:r['metric_delta']=value['metrics'][metric]-metrics['selection'][task]['minimum_metric']
        else:
            frozen=next((x for x in core['selected'] if (x['family'],x['task'])==(family,task)),None)
            if frozen:r['parameters']=frozen['parameters']
        r['evidence_file_sha256']=evidence_hash(CandidateEvidenceId(r['evidence_file']))
        entries.append(r)
    return dict(schema_version='candidate-resolutions-v1',selection_commit=COMMIT,candidate_roster_sha256=evidence_hash(CandidateEvidenceId.ROSTER),
                evidence_hash_scope='sha256_exact_pinned_git_blob_bytes',
                entries=entries,counts={key:dict(sorted(Counter(r[key] for r in entries).items())) for key in
                                       ('resolution_status','resolution_stage','reason_code')})


def validate_ledger(ledger):
    if not isinstance(ledger,dict) or not isinstance(ledger.get('entries'),list):raise ValueError('Malformed resolution ledger')
    if any(r.get('resolution_status')=='unresolved' for r in ledger['entries']):raise ValueError('unresolved candidate blocks readiness')
    expected=build_ledger()
    if ledger!=expected:raise ValueError('Candidate coverage, status, reason or evidence differs from committed decisions')
    for r in ledger['entries']:
        raw=candidate_bytes(CandidateEvidenceId(r['evidence_file']))
        if evidence_hash(CandidateEvidenceId(r['evidence_file']))!=r['evidence_file_sha256']:raise ValueError('Evidence hash mismatch')
        try:pointer(json.loads(raw),r['evidence_record_or_pointer'])
        except (KeyError,ValueError,IndexError,TypeError):raise ValueError('Evidence pointer does not resolve') from None
    if any(r['resolution_status']=='unresolved' for r in expected['entries']):raise ValueError('unresolved candidate blocks readiness')
    return True
