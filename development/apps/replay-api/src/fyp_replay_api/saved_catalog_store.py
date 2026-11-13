"""Exact immutable archive mapping and one inactive READ COMMITTED import."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from hashlib import sha256
from pathlib import Path
import subprocess
from uuid import UUID

from sqlalchemy import select, text

from . import saved_catalog_models as models
from .saved_catalog_contracts import canonical_bytes, strict_json


@dataclass(frozen=True)
class SavedImportReceipt:
    catalog_id: str
    manifest_sha256: str
    created: bool
    seal: dict
    administration: dict
    inactive: bool = True
    final_test_authorized: bool = False

    def as_dict(self):
        return dict(self.__dict__)


def _payload(record, raw):
    projection = record["projection"]
    projected = canonical_bytes(projection)
    return {"record": record, "record_bytes": raw, "record_sha256": sha256(raw).hexdigest(),
        "projection": projection, "projection_bytes": projected, "projection_sha256": sha256(projected).hexdigest()}


def prepare_rows(archive, authorization):
    """Map only verified captured buffers; never reopen an archive/source/model."""
    manifest, members = archive.manifest, dict(archive.members)
    from .saved_catalog_contracts import validate_catalog_manifest
    from .saved_catalog_export import _verify_structure
    validate_catalog_manifest(manifest)
    _verify_structure(manifest,members)
    catalog_id = UUID(manifest["catalog_id"])
    if manifest["counts"] != {"fixtures":184,"input_snapshots":184,"predictions":184,"actual_results":184,"model_versions":1}:
        raise ValueError("SAVED_184_SELECTION_REQUIRED")
    if set(members) != set(models.MEMBERS) or sha256(archive.manifest_bytes).hexdigest() != archive.manifest_sha256:
        raise ValueError("SAVED_CAPTURE_BINDING_INVALID")
    for name, raw in members.items():
        if manifest["members"][name] != {"length":len(raw),"sha256":sha256(raw).hexdigest()}:
            raise ValueError("SAVED_CAPTURE_BINDING_INVALID")
    rows = {name: [] for name in models.CONTENT_TABLES}
    invocation = authorization.as_dict() if hasattr(authorization, "as_dict") else dict(authorization)
    rows["saved_catalog"] = [{"catalog_id":catalog_id,"catalog_revision":UUID(manifest["catalog_revision"]),
        "manifest":manifest,"manifest_bytes":archive.manifest_bytes,"manifest_sha256":archive.manifest_sha256,
        "evidence_mode":manifest["evidence_mode"],"comparison":manifest["comparison"],"final_test_authorized":False,
        "fixture_count":184,"operation_id":UUID(invocation["operation_id"]),"invocation":invocation}]
    rows["saved_member"] = [{"catalog_id":catalog_id,"name":name,"content":raw,"content_length":len(raw),"content_sha256":sha256(raw).hexdigest()} for name,raw in archive.members]
    parsed = {}
    for name in models.MEMBERS[:4]:
        lines = members[name].splitlines(keepends=True)
        if len(lines)!=184 or any(not line.endswith(b"\n") or line.endswith(b"\r\n") for line in lines):
            raise ValueError("SAVED_RECORD_FRAMING_INVALID")
        parsed[name] = [(strict_json(line),line) for line in lines]
    sources = members["source-records.jsonl"].splitlines(keepends=True)
    if len(sources)!=184:
        raise ValueError("SAVED_SOURCE_FRAMING_INVALID")
    model_object = strict_json(members["model-versions.json"])
    for model in model_object["model_versions"]:
        identity_bytes=canonical_bytes(model["identity"])
        rows["saved_model_version"].append({"catalog_id":catalog_id,"model_version_id":UUID(model["model_version_id"]),"identity_bytes":identity_bytes,"identity_sha256":sha256(identity_bytes).hexdigest(),**_payload(model,canonical_bytes(model))})
    definitions = strict_json(members["feature-definitions.json"])
    rows["saved_feature_definitions"] = [{"catalog_id":catalog_id,"record":definitions,"record_bytes":members["feature-definitions.json"],"record_sha256":sha256(members["feature-definitions.json"]).hexdigest()}]
    member_offset=0
    for ordinal, group in enumerate(zip(*(parsed[name] for name in models.MEMBERS[:4]),sources,strict=True),1):
        (fixture,f_raw),(snapshot,i_raw),(prediction,p_raw),(outcome,o_raw),source_raw=group
        fixture_key=UUID(fixture["fixture_key"])
        match_date=date.fromisoformat(fixture["source_date"])
        identity=fixture["identity"]
        input_id=UUID(snapshot["input_snapshot_id"])
        replay_id=UUID(prediction["replay_record_id"])
        model_id=UUID(prediction["model_version_id"])
        outcome_id=UUID(outcome["result_revision_id"])
        result=outcome["projection"]["result"]
        if any(type(result[key]) is not int for key in ("home_goals","away_goals")) or type(result["over_2_5"]) is not bool:
            raise ValueError("SAVED_INVALID_SCALAR")
        common={"catalog_id":catalog_id,"fixture_key":fixture_key,"match_date":match_date}
        rows["saved_fixture"].append({**common,"ordinal":ordinal,**identity,**_payload(fixture,f_raw)})
        rows["saved_input_snapshot"].append({**common,"input_snapshot_id":input_id,**_payload(snapshot,i_raw)})
        rows["saved_prediction_record"].append({**common,"input_snapshot_id":input_id,"replay_record_id":replay_id,"model_version_id":model_id,**_payload(prediction,p_raw)})
        rows["saved_actual_result"].append({**common,"result_revision_id":outcome_id,**{key:result[key] for key in ("home_goals","away_goals","result","over_2_5")},**_payload(outcome,o_raw)})
        source_record=strict_json(source_raw); content_bytes=canonical_bytes(source_record); case_bytes=canonical_bytes(source_record["historical_case"])
        rows["saved_source_record"].append({"catalog_id":catalog_id,"fixture_key":fixture_key,"ordinal":ordinal,"source":source_record,"source_bytes":source_raw,"source_sha256":sha256(source_raw).hexdigest(),
            "content_bytes":content_bytes,"content_sha256":sha256(content_bytes).hexdigest(),"case_bytes":case_bytes,"case_sha256":sha256(case_bytes).hexdigest(),
            "member_byte_offset":member_offset,"member_byte_length":len(source_raw),"original_source_byte_offset":prediction["source_binding"]["byte_offset"],"original_source_row":prediction["source_binding"]["row_number"]})
        member_offset+=len(source_raw)
        rows["saved_catalog_entry"].append({**common,"ordinal":ordinal,"input_snapshot_id":input_id,"replay_record_id":replay_id,"model_version_id":model_id,"result_revision_id":outcome_id})
    return rows


def _equal_existing(connection, rows):
    catalog_id = rows["saved_catalog"][0]["catalog_id"]
    for name, expected in rows.items():
        table = models.metadata.tables["replay."+name]
        columns = [key for key in expected[0] if not (name=="saved_catalog" and key in {"invocation","operation_id"})]
        actual = list(connection.execute(select(*(table.c[key] for key in columns)).where(table.c.catalog_id==catalog_id)).mappings())
        primary = [column.name for column in table.primary_key]
        def index(records):
            return {tuple(row[key] for key in primary): {key:bytes(row[key]) if isinstance(row[key],memoryview) else row[key] for key in columns} for row in records}
        if index(actual) != index(expected):
            raise ValueError("SAVED_EXISTING_CONTENT_CONFLICT")
    seal = connection.execute(select(models.saved_catalog_seal.c.catalog_id,models.saved_catalog_seal.c.manifest_sha256).where(models.saved_catalog_seal.c.catalog_id==catalog_id)).mappings().one_or_none()
    if seal is None or seal["manifest_sha256"]!=rows["saved_catalog"][0]["manifest_sha256"]:
        raise ValueError("SAVED_EXISTING_UNSEALED_CONFLICT")


def _insert_children(connection, rows):
    for table in models.metadata.sorted_tables:
        if table.name in rows and table.name != "saved_catalog":
            connection.execute(table.insert(),rows[table.name])


def import_inactive(archive, authorization, connection, *, human_operations=(), before_seal=None):
    """No transaction may already exist; failure rolls back every newly inserted row."""
    from .saved_archive_contracts import validate_operation_authorization
    validate_operation_authorization(authorization,"import-inactive",human_operations=human_operations)
    if connection.in_transaction():
        raise ValueError("SAVED_FRESH_TRANSACTION_REQUIRED")
    document = authorization.as_dict()
    if before_seal is not None and not (document["synthetic_authored"] is True and document["database_url"]=="postgresql+psycopg://fyp_catalog_importer@127.0.0.1:5440/fyp_replay_test"):
        raise ValueError("SAVED_FICTIONAL_TEST_HOOK_REQUIRED")
    if document["archive_binding"] is None or document["database_url"] is None:
        raise ValueError("SAVED_OPERATION_BINDING_REQUIRED")
    binding=archive.binding.as_dict()
    binding.pop("p4_authorization_sha256")
    if document["archive_binding"]!=binding or archive.binding.p4_authorization_sha256!=authorization.sha256:
        raise ValueError("SAVED_OPERATION_BINDING_MISMATCH")
    if document["member_pins"]!={name:{"length":len(raw),"sha256":sha256(raw).hexdigest()} for name,raw in archive.buffers.items()}:
        raise ValueError("SAVED_OPERATION_BINDING_MISMATCH")
    verify_source_bindings(authorization)
    from .saved_catalog_archive import validate_captured_archive
    validate_captured_archive(archive,authorization=authorization,human_operations=(*human_operations,"capture"))
    from .db import guard_operator_url
    guard_operator_url(document["database_url"],"fyp_catalog_importer")
    if document["synthetic_authored"] is not (archive.manifest["evidence_mode"]=="synthetic_validation"):
        raise ValueError("SAVED_FICTIONAL_BINDING_MISMATCH")
    rows=prepare_rows(archive,authorization)
    catalog_id=rows["saved_catalog"][0]["catalog_id"]
    with connection.execution_options(isolation_level="READ COMMITTED").begin():
        identity=connection.execute(text("SELECT current_database(),session_user,current_setting('fyp_replay.cluster_id',true),host(inet_server_addr()),inet_server_port()" )).one()
        expected_db=document["database_url"].rsplit('/',1)[1]
        if identity!=(expected_db,"fyp_catalog_importer","fyp-replay-p2-local-20260930-7836150f","127.0.0.1",5440):
            raise ValueError("SAVED_DATABASE_IDENTITY_MISMATCH")
        if archive.manifest["evidence_mode"]=="synthetic_validation" and identity[0]!="fyp_replay_test":
            raise ValueError("SAVED_FICTIONAL_TEST_DATABASE_REQUIRED")
        from sqlalchemy.dialects.postgresql import insert
        inserted=connection.execute(insert(models.saved_catalog).values(**rows["saved_catalog"][0]).on_conflict_do_nothing(index_elements=["catalog_id"]).returning(models.saved_catalog.c.catalog_id)).scalar_one_or_none()
        created=inserted is not None
        if created:
            _insert_children(connection,rows)
            if before_seal is not None:
                before_seal(connection,rows)
        else:
            _equal_existing(connection,rows)
        seal=connection.scalar(text("SELECT replay.seal_saved_catalog(:id,:digest)"),{"id":catalog_id,"digest":archive.manifest_sha256})
        if created and (type(seal) is not dict or seal.get("migration_head") != models.HEAD):
            raise ValueError("SAVED_NEW_SEAL_REVISION_MISMATCH")
        parent=connection.execute(select(models.saved_catalog.c.imported_at,models.saved_catalog.c.imported_by,models.saved_catalog.c.operation_id).where(models.saved_catalog.c.catalog_id==catalog_id)).one()
        receipt=SavedImportReceipt(str(catalog_id),archive.manifest_sha256,created,seal,
            {"imported_at_utc":parent[0].isoformat(),"imported_by":parent[1],"import_operation_id":str(parent[2])})
    return receipt


def verify_source_bindings(authorization):
    """Read only the fixed app/migration code ledger and current Git identity."""
    document=authorization.as_dict()
    from .saved_archive_contracts import SOURCE_BINDING_NAMES
    required=set(SOURCE_BINDING_NAMES)
    source_root=Path(__file__).parent
    observed_head=subprocess.run(["git","rev-parse","HEAD"],cwd=source_root.parents[3],check=True,capture_output=True,text=True,timeout=3).stdout.strip()
    if set(document["source_bindings"])!=required or document["implementation_commit"]!=observed_head:
        raise ValueError("SAVED_REVIEWED_SOURCE_BINDINGS_REQUIRED")
    migration_root=source_root.parents[1]/"migrations"/"versions"
    allowed={name:(migration_root if name.startswith("000") else source_root)/name for name in SOURCE_BINDING_NAMES}
    for name,digest in document["source_bindings"].items():
        if name not in allowed or sha256(allowed[name].read_bytes()).hexdigest()!=digest:
            raise ValueError("SAVED_REVIEWED_SOURCE_BINDING_MISMATCH")


def publication_status(connection):
    return dict(connection.execute(text("SELECT * FROM replay.saved_publication_status")).mappings().one())


def inspect_import(connection, authorization, *, human_operations=()):
    """Inspect one immutable import identity; acquire no archive and change no rows."""
    from .saved_archive_contracts import validate_operation_authorization
    from .db import guard_operator_url
    validate_operation_authorization(authorization,'inspect-import',human_operations=human_operations)
    verify_source_bindings(authorization)
    guard_operator_url(authorization.database_url,'fyp_catalog_importer',test_only=authorization.synthetic_authored)
    if connection.in_transaction():
        raise ValueError('SAVED_FRESH_TRANSACTION_REQUIRED')
    with connection.execution_options(isolation_level='REPEATABLE READ').begin():
        connection.execute(text('SET TRANSACTION READ ONLY'))
        identity=connection.execute(text("SELECT current_database(),session_user,current_setting('fyp_replay.cluster_id',true),host(inet_server_addr()),inet_server_port()")).one()
        expected=(authorization.database_url.rsplit('/',1)[1],'fyp_catalog_importer','fyp-replay-p2-local-20260930-7836150f','127.0.0.1',5440)
        if identity!=expected:
            raise ValueError('SAVED_DATABASE_IDENTITY_MISMATCH')
        result=connection.scalar(text('SELECT replay.inspect_saved_import(:catalog,:digest,:operation)'),
            {'catalog':authorization.target_catalog_id,'digest':authorization.expected_manifest_sha256,'operation':authorization.import_operation_id})
        if result['administration'] is not None:
            # Preserve the original Python import receipt's timestamp spelling.
            admin=result['administration']
            admin['imported_at_utc']=datetime.fromisoformat(admin['imported_at_utc']).isoformat()
        return result


def activate_saved_catalog(connection, catalog_id, expected_previous, manifest_sha256, operation_id):
    return connection.scalar(text("SELECT replay.activate_saved_catalog(:target,:previous,:digest,:operation)"),
        {"target":catalog_id,"previous":expected_previous,"digest":manifest_sha256,"operation":operation_id})


def withdraw_saved_catalog(connection, expected_previous, manifest_sha256, operation_id):
    return connection.scalar(text("SELECT replay.withdraw_saved_catalog(:previous,:digest,:operation)"),
        {"previous":expected_previous,"digest":manifest_sha256,"operation":operation_id})
