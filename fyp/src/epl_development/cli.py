"""Explicit offline orchestration; preparation cannot provision trusted authority."""
import argparse
import csv
from dataclasses import asdict
import hashlib
import io
import json
from pathlib import Path
import sys

from . import inputs
from .equivalence import compare_inference, compare_reconstruction
from .ou_diagnostics import calibration_trace, diagnose, evidence_note, render_markdown
from .ou_diagnostics import reconcile_published
from .reference import (case_manifest, clean_capture, inference_reference, reconstruct,
                        selection_partition, verify_reference)


def _external_root(value):
    root=Path(value).absolute()
    if '..' in root.parts or root.resolve().is_relative_to(inputs.ROOT.resolve()) or root.exists():
        raise ValueError('FRESH_EXTERNAL_OUTPUT_REQUIRED')
    for parent in root.parents:
        if parent.exists() and (parent.is_symlink() or parent.is_junction()):
            raise ValueError('REDIRECTED_OUTPUT_ROOT')
    root.mkdir(parents=True)
    return root


def _write(root,name,record):
    path=root/name
    if not path.absolute().is_relative_to(root) or path.exists() or '..' in Path(name).parts:
        raise ValueError('INVALID_OUTPUT_PATH')
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(record,sort_keys=True,indent=2,allow_nan=False)+'\n',encoding='utf-8')


def _jsonl(root,name,records):
    path=root/name
    if path.exists():
        raise ValueError('OUTPUT_EXISTS')
    path.write_text(''.join(json.dumps(row,sort_keys=True,allow_nan=False)+'\n' for row in records),encoding='utf-8')


def _csv(root,name,rows):
    path=root/name
    path.parent.mkdir(parents=True,exist_ok=True)
    if path.exists() or not rows:
        raise ValueError('INVALID_CSV_OUTPUT')
    with path.open('x',encoding='utf-8',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def prepare(output):
    """A proposal record only: no dataset/model acquisition, hashing or deserialization."""
    root=_external_root(output)
    _write(root,'approval.json',inputs.proposal_record())
    _write(root,'input-manifest.json',inputs.input_manifest())
    _write(root,'reference-source.json',verify_reference())
    return root


def execute_real(context, output):
    """Reachable through main only after closed startup authorization/capture."""
    inputs.context_policy(context,mode='development_validation')
    return _execute(context,output)


def execute_synthetic(context, output):
    """Same orchestration with isolated fixture authority and explicit test evidence."""
    inputs.context_policy(context,mode='synthetic_validation')
    return _execute(context,output)


def _execute(context, output):
    policy=inputs.context_policy(context)
    real=policy.evidence_mode=='development_validation'
    root=_external_root(output)
    def stamped(record):
        return dict(record,evidence_mode=policy.evidence_mode,final_test_authorized=False)
    def write(name,record):
        _write(root,name,stamped(record))
    # Input identity has no transient proposal/authorization status.
    _write(root,'input-manifest.json',context['input_manifest'])
    write('approval.json',inputs.authorization_record(context))
    try:
        source=next(r for r in json.loads(context['metadata']['source']) if r['season']=='2023/24')
        rows,cleaning=clean_capture(context['captured']['season_2023_24'],source,
                                   context['metadata']['aliases'],context['routes'])
        cases=case_manifest(rows,frozen=real)
        if cases['ordered_id_sha256']!=dict(policy.roster_hashes):
            raise ValueError('FROZEN_CASE_ROSTER_MISMATCH')
        write('case-manifest.json',cases)  # Before any fitted object is deserialized.
        data=reconstruct(rows,source['sha256'],frozen=real)
        _csv(root,'inputs/validation-2023-24/matches.csv',data.matches)
        _csv(root,'inputs/validation-2023-24/features-reference.csv',data.reference_features)
        _csv(root,'inputs/validation-2023-24/labels.csv',data.labels)
        _csv(root,'inputs/validation-2023-24/partitions.csv',
             [context['routes'][m['match_id']] for m in data.matches])
        write('inputs/validation-2023-24/provenance.json',
               dict(source=source,cleaning=cleaning,reference=verify_reference(),
                    availability_basis='historical_reconstruction_unverified_receipts',final_test_authorized=False))
        feature=compare_reconstruction(data)
        write('feature-equivalence.json',feature)
        if feature['mismatch_count']:
            _jsonl(root,'mismatches.jsonl',[stamped(r) for r in feature['mismatches']])
            raise ValueError('FEATURE_EQUIVALENCE_MISMATCH')
        acquired=inputs.load_models(context)
        result=compare_inference(data,acquired,
            expected_metrics={role:c['metrics'] for role,c in context['manifest']['selected_components'].items()})
        write('inference-equivalence.json',result['identical'])
        write('combined-equivalence.json',result['combined'])
        write('metrics.json',dict(metrics=result['metrics']))
        write('inference-verification.json',{k:result[k] for k in ('state','state_checkpoints','reload')})
        _jsonl(root,'reference-results.jsonl',[stamped(r) for r in result['reference_results']])
        _jsonl(root,'application-results.jsonl',
               [stamped(dict(comparison=kind,**row)) for kind,rows in result['application_results'].items() for row in rows])
        mismatches=result['identical']['mismatches']+result['combined']['mismatches']
        _jsonl(root,'mismatches.jsonl',[stamped(r) for r in mismatches])
        if mismatches:
            raise ValueError('INFERENCE_EQUIVALENCE_MISMATCH')
        partition=selection_partition(data)
        predictions=inference_reference(acquired,partition)
        diagnostics=diagnose(partition.labels.over_2_5,predictions['ou_base'],predictions['ou'],
                             partition.labels[['home_goals','away_goals']],evidence_mode=policy.evidence_mode)
        diagnostics['calibration']=calibration_trace(acquired.reference_artifacts['ou'],partition.features)
        diagnostics['reconciliation']=reconcile_published(diagnostics,json.loads(context['metadata']['validation_metrics']))
        diagnostics['status']='reproduction_matched' if not diagnostics['reconciliation']['mismatch_count'] else 'implementation_mismatch'
        write('ou-diagnostics.json',diagnostics)
        (root/'ou-diagnostics.md').write_text('Evidence: '+policy.evidence_mode+'\n\n'+render_markdown(diagnostics),encoding='utf-8')
        if diagnostics['reconciliation']['mismatch_count']:
            raise ValueError('OU_RECONCILIATION_MISMATCH')
        state=acquired.check()
        # Same scoped source/metadata/payload recheck for real and generated fixtures.
        preserved=inputs.recheck_inputs(context)
        write('preservation.json',dict(state=state,inputs=preserved,
            state_checkpoints=result['state_checkpoints']+[dict(phase='after_diagnostics',evidence=state)],
            reload=result['reload']))
        paths=[str(policy.root/s.path) for s in policy.payloads]
        write('access-audit.json',dict(payload_paths=paths,real_payload_accesses=paths if real else [],
            authorization_scope=policy.scope,final_test_payload_accesses=0,final_test_authorized=False))
        (root/'summary.md').write_text(
            '# Stage 1c '+policy.evidence_mode+' evidence\n\nAll fixed comparisons passed. '
            +evidence_note(policy.evidence_mode)+' '+
            'Historical receipts and source authenticity remain unverified. final_test_authorized=false.\n',
            encoding='utf-8')
        return 0
    except Exception as error:
        write('failure.json',dict(status='failed',error_type=type(error).__name__,
            code=str(error) if type(error) is ValueError else 'EXECUTION_FAILED',
            final_test_authorized=False))
        return 2


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prepare-only',action='store_true')
    parser.add_argument('--approval')
    parser.add_argument('--output')
    args=parser.parse_args(argv)
    try:
        if not args.output:
            raise ValueError('EXPLICIT_OUTPUT_REQUIRED')
        if args.prepare_only:
            if args.approval:
                raise ValueError('PREPARE_CANNOT_AUTHORIZE')
            prepare(args.output)
            return 0
        # Fixed trusted startup anchor, never a caller-supplied expected hash.
        inputs.require_real_anchor()
        if not args.approval:
            raise ValueError('REAL_DEVELOPMENT_NOT_AUTHORIZED')
        context=inputs.acquire_real(Path(args.approval).read_bytes())
        return execute_real(context,args.output)
    except (ValueError,OSError) as error:
        print(str(error),file=sys.stderr)
        return 2


if __name__=='__main__':
    raise SystemExit(main())
