"""Bounded archive acquisition/copy: only immutable verified member buffers."""
from dataclasses import replace
from datetime import datetime,timezone
from pathlib import Path
import os
from . import saved_catalog_contracts as c
from . import saved_catalog_export as p3
from .saved_archive_contracts import (ALL_MEMBERS, CapturedSavedArchive, SavedArchiveError,
    validate_binding, validate_operation_authorization, require, path, REVIEWED_P3,
    validate_promotion_receipt, PROMOTION_DIGEST_BASIS)

def _observed_capture(filename,length,digest,ceiling):
    raw,observation=p3._capture(filename,length,digest,ceiling=ceiling)
    return raw,{'name':filename.name,**observation,'ancestors':[list(row) for row in p3._ancestors(filename)],
                'observed_at_utc':datetime.now(timezone.utc).isoformat()}

def _receipt(captured,destination,created,staging_path,staging_observations,destination_observations):
    value={'schema_version':'saved-promotion-receipt-v1','operation_id':captured.binding.p4_operation_id,
           'original_export_root':captured.binding.original_export_root,'actual_read_root':captured.binding.actual_archive_root,
           'destination':str(destination),'staging_path':str(staging_path) if staging_path is not None else None,
           'manifest_sha256':captured.manifest_sha256,'created':created,
           'files':{name:{'length':len(raw),'sha256':c.sha256(raw)} for name,raw in captured.buffers.items()},
           'observations':{'captured':list(captured.observations),'staging':staging_observations,'destination':destination_observations,
                           'identity_claim':'within_each_capture_and_named_checkpoints_only'},
           'digest_basis':PROMOTION_DIGEST_BASIS,'final_test_authorized':False}
    value['receipt_sha256']=c.sha256(c.canonical_bytes(value)+b'\n')
    return validate_promotion_receipt(value)

def validate_captured_archive(archive, *, authorization=None, human_operations=()):
    require(p3._current_exporter_bindings()==REVIEWED_P3,'REVIEWED_P3_CODE_MISMATCH')
    p3._candidate_limits(archive.manifest_bytes,dict(archive.members))
    validate_binding(archive.binding, authorization=authorization, human_operations=human_operations)
    require(archive.manifest_sha256==archive.binding.expected_manifest_sha256,'SOURCE_HASH_MISMATCH')
    manifest=archive.manifest
    require(c.canonical_bytes(manifest)+b'\n'==archive.manifest_bytes,'INVALID_CANDIDATE_MANIFEST')
    validate_binding(archive.binding,manifest=manifest,authorization=authorization,human_operations=human_operations)
    p3._validate_manifest_bindings(manifest,Path(archive.binding.original_export_root),None,None)
    for name,raw in archive.members:
        pin=manifest['members'][name]
        require(len(raw)==pin['length'],'SOURCE_SIZE_MISMATCH')
        require(c.sha256(raw)==pin['sha256'],'SOURCE_HASH_MISMATCH')
    p3._verify_structure(manifest,dict(archive.members))
    return archive

def capture_saved_archive(binding, *, authorization=None, human_operations=()):
    """Denial and all bounds precede reading; hashes precede parsing."""
    validate_binding(binding,authorization=authorization,human_operations=human_operations)
    root=Path(binding.actual_archive_root)
    p3._ancestors(root,file=False)
    require(set(os.listdir(root))==set(ALL_MEMBERS),'ARCHIVE_MEMBER_SET_MISMATCH')
    manifest_path=root/'manifest.json'
    length=os.lstat(manifest_path).st_size
    if authorization is not None:
        require(length==authorization.member_pins['manifest.json']['length'],'SOURCE_SIZE_MISMATCH')
    raw,observed=_observed_capture(manifest_path,length,binding.expected_manifest_sha256,c.MAX_MANIFEST_BYTES)
    manifest=c.strict_json(raw)
    require(c.canonical_bytes(manifest)+b'\n'==raw,'INVALID_CANDIDATE_MANIFEST')
    validate_binding(binding,manifest=manifest,authorization=authorization,human_operations=human_operations)
    p3._validate_manifest_bindings(manifest,Path(binding.original_export_root),None,None)
    require(len(raw)+sum(pin['length'] for pin in manifest['members'].values())<=c.MAX_CANDIDATE_BYTES,'CANDIDATE_SIZE_LIMIT')
    members=[]; observations=[observed]
    for name in ALL_MEMBERS[1:]:
        pin=manifest['members'][name]
        if authorization is not None: require(pin==authorization.member_pins[name],'AUTHORIZATION_MEMBER_MISMATCH')
        body,observation=_observed_capture(root/name,pin['length'],pin['sha256'],13079670 if name=='source-records.jsonl' else c.MAX_GENERATED_MEMBER_BYTES)
        members.append((name,body)); observations.append(observation)
    archive=CapturedSavedArchive(binding,raw,tuple(members),tuple(observations))
    validate_captured_archive(archive,authorization=authorization,human_operations=human_operations)
    require(set(os.listdir(root))==set(ALL_MEMBERS),'ARCHIVE_MEMBER_SET_MISMATCH')
    return archive

def promote_archive(captured,destination,operation_authorization,*,human_operations=(),failure_receipt=None):
    """Exact byte copy into a fresh sibling, close/reopen, no-replace rename."""
    try:
        if operation_authorization is None:
            require(captured.binding.allow_synthetic_test and 'synthetic-promote' in human_operations,'HUMAN_OPERATION_AUTHORITY_REQUIRED')
            destination=path(str(destination)); stage=destination.parent/('.p4-promote-'+captured.binding.p4_operation_id)
            validate_captured_archive(captured)
        else:
            auth=validate_operation_authorization(operation_authorization,'promote',human_operations=human_operations)
            declared=captured.binding.as_dict(); declared.pop('p4_authorization_sha256')
            require(str(destination)==auth.destination and auth.archive_binding==declared,'AUTHORIZATION_BINDING_MISMATCH')
            destination=path(auth.destination); stage=path(auth.staging)
            validate_captured_archive(captured,authorization=auth,human_operations=(*human_operations,'capture'))
        require(stage.parent==destination.parent and stage!=destination,'PROMOTION_VOLUME_MISMATCH')
        p3._ancestors(destination.parent,file=False)
        if os.path.lexists(destination):
            require(operation_authorization is not None,'OUTPUT_EXISTS')
            old=capture_saved_archive(replace(captured.binding,actual_archive_root=str(destination)),authorization=operation_authorization,human_operations=(*human_operations,'capture'))
            require(old.buffers==captured.buffers,'ARCHIVE_CONFLICT')
            return _receipt(captured,destination,False,None,[],list(old.observations))
        p3._fresh(stage); stage.mkdir()
        for name in ALL_MEMBERS: p3._exclusive(stage/name,captured.buffers[name])
        require(set(os.listdir(stage))==set(ALL_MEMBERS),'ARCHIVE_MEMBER_SET_MISMATCH')
        reopened_binding=replace(captured.binding,actual_archive_root=str(stage))
        # Binding physical-root authority is checked above; immutable original-root stays unchanged.
        reopened={}; staging_observations=[]
        for name,raw in captured.buffers.items():
            body,observation=_observed_capture(stage/name,len(raw),c.sha256(raw),len(raw))
            reopened[name]=body; staging_observations.append(observation)
        staged=CapturedSavedArchive(reopened_binding,reopened['manifest.json'],tuple((name,reopened[name]) for name in ALL_MEMBERS[1:]))
        require(staged.buffers==captured.buffers,'ARCHIVE_COPY_MISMATCH')
        validate_captured_archive(staged,authorization=operation_authorization,human_operations=(*human_operations,'capture'))
        p3._ancestors(stage,file=False)
        require(set(os.listdir(stage))==set(ALL_MEMBERS),'ARCHIVE_MEMBER_SET_MISMATCH')
        require(os.stat(stage).st_dev==os.stat(destination.parent).st_dev,'PROMOTION_VOLUME_MISMATCH')
        require(not os.path.lexists(destination),'OUTPUT_EXISTS')
        # Windows same-volume directory rename fails if any target exists. Never replace.
        require(os.name=='nt','WINDOWS_NO_REPLACE_REQUIRED')
        os.rename(stage,destination)
        p3._ancestors(destination,file=False)
        require(set(os.listdir(destination))==set(ALL_MEMBERS),'ARCHIVE_MEMBER_SET_MISMATCH')
        destination_observations=[]
        for name,raw in captured.buffers.items():
            body,observation=_observed_capture(destination/name,len(raw),c.sha256(raw),len(raw))
            destination_observations.append(observation)
            require(body==raw,'ARCHIVE_COPY_MISMATCH')
        require(set(os.listdir(destination))==set(ALL_MEMBERS),'ARCHIVE_MEMBER_SET_MISMATCH')
        return _receipt(captured,destination,True,stage,staging_observations,destination_observations)
    except (ValueError,OSError) as error:
        if failure_receipt is not None:
            p3._exclusive(Path(failure_receipt),c.canonical_bytes({'schema_version':'saved-promotion-failure-v1','operation_id':captured.binding.p4_operation_id,
                'status':'failed','code':error.code if hasattr(error,'code') else 'ARCHIVE_OPERATION_FAILED','final_test_authorized':False})+b'\n')
        raise
