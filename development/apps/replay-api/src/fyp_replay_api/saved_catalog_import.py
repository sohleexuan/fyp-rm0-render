"""Strict single-operation saved archive CLI; documents never grant authority."""
from __future__ import annotations
import argparse
from dataclasses import replace
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from uuid import UUID

from .saved_archive_contracts import (SavedArchiveBinding, SavedArchiveError,
    SavedOperationAuthorization, validate_operation_authorization)
from .saved_catalog_contracts import canonical_bytes, sha256, strict_json


def _uuid(value):
    try:
        if str(UUID(value))==value:
            return value
    except (ValueError,TypeError):
        pass
    raise argparse.ArgumentTypeError("CANONICAL_UUID_REQUIRED")


def _digest(value):
    if re.fullmatch("[0-9a-f]{64}",value):
        return value
    raise argparse.ArgumentTypeError("SHA256_REQUIRED")


def parser():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="operation",required=True)
    for operation in ("inspect","promote","import-inactive","inspect-import","status","activate","withdraw"):
        command=sub.add_parser(operation)
        command.add_argument("--authorization",required=True)
        command.add_argument("--authorization-sha256",type=_digest,required=True)
        command.add_argument("--operation-id",type=_uuid,required=True)
        command.add_argument("--report",required=True)
        command.add_argument("--operator-recorded-consent",choices=(operation,))
        command.add_argument("--operator-instruction-sha256",type=_digest)
        if operation in ("inspect","promote","import-inactive"):
            command.add_argument("--candidate-root" if operation in ("inspect","promote") else "--archive-root",required=True)
            command.add_argument("--expected-catalog-id",type=_uuid,required=True)
            command.add_argument("--expected-manifest-sha256",type=_digest,required=True)
        if operation=="promote":
            command.add_argument("--destination",required=True)
        if operation=="import-inactive":
            command.add_argument("--promotion-receipt-sha256",type=_digest)
        if operation in ("import-inactive","inspect-import","status","activate","withdraw"):
            command.add_argument("--database-url",required=True)
        if operation in ("activate","inspect-import"):
            command.add_argument("--catalog-id",type=_uuid,required=True)
        if operation=='inspect-import':
            command.add_argument('--import-operation-id',type=_uuid,required=True)
            command.add_argument('--expected-manifest-sha256',type=_digest,required=True)
        if operation in ("activate","withdraw"):
            command.add_argument("--expected-previous",required=True)
            command.add_argument("--expected-manifest-sha256",type=_digest,required=True)
    return p


def _authorization(args,human_operations):
    # The trusted invoking host supplies human_operations; there is no CLI flag
    # or document field that can manufacture direct human permission.
    if args.operation not in human_operations:
        raise SavedArchiveError("HUMAN_OPERATION_AUTHORITY_REQUIRED")
    from .saved_catalog_export import _ancestors, _capture
    from .saved_catalog_contracts import validate_path_spelling
    source=validate_path_spelling(args.authorization)
    _ancestors(source,file=True)
    size=source.stat().st_size
    raw,_=_capture(source,size,args.authorization_sha256,ceiling=65536)
    auth=SavedOperationAuthorization.from_dict(strict_json(raw))
    if canonical_bytes(auth.as_dict())+b"\n"!=raw:
        raise SavedArchiveError("AUTHORIZATION_ENCODING_MISMATCH")
    validate_operation_authorization(auth,args.operation,human_operations=human_operations)
    if auth.operation_id!=args.operation_id or sha256(raw)!=auth.sha256:
        raise SavedArchiveError("AUTHORIZATION_BINDING_MISMATCH")
    if args.operator_recorded_consent is not None and args.operator_instruction_sha256!=auth.instruction_sha256:
        raise SavedArchiveError("OPERATOR_INSTRUCTION_BINDING_MISMATCH")
    report=validate_path_spelling(args.report)
    root=validate_path_spelling(auth.report_root)
    if report.parent!=root or not report.is_absolute() or report.exists():
        raise SavedArchiveError("FRESH_OPERATION_REPORT_REQUIRED")
    _ancestors(root,file=False)
    if hasattr(args,"database_url") and args.database_url!=auth.database_url:
        raise SavedArchiveError("AUTHORIZATION_DATABASE_MISMATCH")
    if args.operation in ("activate","withdraw"):
        previous=None if args.expected_previous=="none" else _uuid(args.expected_previous)
        if previous!=auth.expected_previous or args.expected_manifest_sha256!=auth.expected_manifest_sha256:
            raise SavedArchiveError("AUTHORIZATION_PUBLICATION_MISMATCH")
        if args.operation=="activate" and args.catalog_id!=auth.target_catalog_id:
            raise SavedArchiveError("AUTHORIZATION_PUBLICATION_MISMATCH")
    if args.operation=='inspect-import' and (args.catalog_id!=auth.target_catalog_id
            or args.expected_manifest_sha256!=auth.expected_manifest_sha256 or args.import_operation_id!=auth.import_operation_id):
        raise SavedArchiveError('AUTHORIZATION_IMPORT_INSPECTION_MISMATCH')
    return auth,report


def main(argv=None, *, human_operations=()):
    args=parser().parse_args(argv)
    engine=None
    auth=report=None
    outcome="not_started"
    if human_operations is None:
        # Standalone CLI is an operator interface. This explicit confirmation
        # records the operator's already obtained instruction; actual human
        # permission is enforced by the invoking host/person outside this file.
        # Callable automation defaults to an empty trusted scope and fails closed.
        human_operations=(args.operation,) if args.operator_recorded_consent==args.operation and args.operator_instruction_sha256 is not None else ()
    def failure(code,transaction_outcome):
        uncertain=transaction_outcome in {'unknown','committed','published'}
        inspection='inspect-import' if args.operation=='import-inactive' else 'inspect' if args.operation=='promote' else 'status'
        diagnostic={"schema_version":"saved-operation-failure-v1","operation":args.operation,
            "operation_id":auth.operation_id if auth is not None else args.operation_id,
            "authorization_sha256":auth.sha256 if auth is not None else args.authorization_sha256,
            "code":code,"transaction_outcome":transaction_outcome,"automatic_retry":False,
            "requires_authorized_status_inspection":uncertain,"required_inspection":inspection if uncertain else None,
            "completed_at_utc":datetime.now(timezone.utc).isoformat(),"final_test_authorized":False}
        if uncertain and args.operation=='import-inactive':
            diagnostic['inspection_binding']={'catalog_id':args.expected_catalog_id,'manifest_sha256':args.expected_manifest_sha256,
                'import_operation_id':diagnostic['operation_id']}
        # Emit first: persistence can fail after exclusive creation or again in
        # the fallback. Never replace or delete an empty/partial primary file.
        raw=canonical_bytes(diagnostic)+b'\n'
        print(raw.decode('utf-8').rstrip('\n'),flush=True)
        if auth is not None and report is not None:
            from .saved_catalog_export import _exclusive
            try:
                destination=report.with_name(report.name+'.failure.json') if report.exists() else report
                _exclusive(destination,raw)
            except Exception:
                # The structured diagnostic remains available to the invoking
                # host even if the exclusive fallback also cannot persist.
                pass
    try:
        auth,report=_authorization(args,human_operations)
        from .saved_catalog_store import verify_source_bindings
        verify_source_bindings(auth)
        result=None
        if args.operation in ("inspect","promote","import-inactive"):
            declared=dict(auth.archive_binding)
            root=args.candidate_root if hasattr(args,"candidate_root") else args.archive_root
            if root!=declared["actual_archive_root"] or args.expected_catalog_id!=declared["expected_catalog_id"] or args.expected_manifest_sha256!=declared["expected_manifest_sha256"]:
                raise SavedArchiveError("AUTHORIZATION_ARCHIVE_MISMATCH")
            binding=SavedArchiveBinding(**declared,p4_authorization_sha256=auth.sha256)
            from .saved_catalog_archive import capture_saved_archive,promote_archive
            archive=capture_saved_archive(binding,authorization=auth,human_operations=(*human_operations,"capture"))
            if args.operation=="inspect":
                result={"catalog_id":archive.manifest["catalog_id"],"manifest_sha256":archive.manifest_sha256,"verified":True,"synthetic_authored":archive.manifest["synthetic_authored"],
                    "member_pins":auth.member_pins,"capture_observations":list(archive.observations),"identity_claim":"within_each_capture_and_named_checkpoints_only"}
                outcome="read_only"
            elif args.operation=="promote":
                if args.destination!=auth.destination:
                    raise SavedArchiveError("AUTHORIZATION_DESTINATION_MISMATCH")
                outcome="unknown"
                result=promote_archive(archive,args.destination,auth,human_operations=human_operations)
                outcome="published"
            else:
                if args.promotion_receipt_sha256!=binding.promotion_receipt_sha256:
                    raise SavedArchiveError("AUTHORIZATION_PROMOTION_MISMATCH")
                from .db import operator_engine
                from .saved_catalog_store import import_inactive
                engine=operator_engine(args.database_url,"fyp_catalog_importer",test_only=auth.synthetic_authored)
                with engine.connect() as connection:
                    outcome="unknown"
                    result=import_inactive(archive,auth,connection,human_operations=human_operations).as_dict()
                    outcome="committed"
                    result['capture_observations']=list(archive.observations)
                    result['member_pins']=auth.member_pins
        elif args.operation=='inspect-import':
            from .db import operator_engine
            from .saved_catalog_store import inspect_import
            engine=operator_engine(args.database_url,'fyp_catalog_importer',test_only=auth.synthetic_authored)
            outcome='read_only'
            with engine.connect() as connection:
                result=inspect_import(connection,auth,human_operations=human_operations)
        else:
            from .db import operator_engine
            from .saved_catalog_store import publication_status,activate_saved_catalog,withdraw_saved_catalog
            engine=operator_engine(args.database_url,"fyp_catalog_activator",test_only=auth.synthetic_authored)
            outcome="unknown" if args.operation!="status" else "read_only"
            with engine.begin() as connection:
                if args.operation=="status":
                    result=publication_status(connection)
                elif args.operation=="activate":
                    result=activate_saved_catalog(connection,auth.target_catalog_id,auth.expected_previous,auth.expected_manifest_sha256,auth.operation_id)
                else:
                    result=withdraw_saved_catalog(connection,auth.expected_previous,auth.expected_manifest_sha256,auth.operation_id)
            if args.operation!="status":
                outcome="committed"
        receipt={"schema_version":"saved-operation-receipt-v1","operation":args.operation,"operation_id":auth.operation_id,
            "authorization_sha256":auth.sha256,"completed_at_utc":datetime.now(timezone.utc).isoformat(),"result":result,"final_test_authorized":False}
        from .saved_catalog_export import _exclusive
        _exclusive(report,(json.dumps(receipt,ensure_ascii=False,sort_keys=True,separators=(",",":"),default=str,allow_nan=False)+"\n").encode("utf-8"))
        print(json.dumps({"operation":args.operation,"operation_id":auth.operation_id,"report":str(report),"final_test_authorized":False},sort_keys=True))
        return 0
    except (ValueError,OSError,SavedArchiveError) as error:
        failure(getattr(error,"code","SAVED_OPERATION_REJECTED"),outcome)
        return 2
    except Exception:
        # Database/driver diagnostics contain neither caller arguments nor
        # credentials; the evidence runner separately retains safe exit state.
        failure("SAVED_DATABASE_OPERATION_FAILED",outcome)
        return 1
    finally:
        if engine is not None:
            engine.dispose()


if __name__=="__main__":
    raise SystemExit(main(human_operations=None))
