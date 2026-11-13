"""Offline P4 location and invocation contracts; documents grant no authority."""
from __future__ import annotations
from dataclasses import dataclass, fields, asdict
from pathlib import Path
import re
from uuid import UUID
from .saved_catalog_contracts import canonical_bytes, strict_json, sha256, validate_path_spelling

ALL_MEMBERS = ('manifest.json','fixtures.jsonl','input-snapshots.jsonl','predictions.jsonl','actual-results.jsonl','model-versions.json','feature-definitions.json','source-records.jsonl')
ACCEPTED_CATALOG_ID = 'cca1f8a9-9e27-4c7d-8d68-a312a79662c7'
ACCEPTED_MANIFEST_SHA256 = '64b309f1bff95257f0781395afe9f663fcdfa35a96c0e46c8fe4c786857da537'
ACCEPTED_EXPORT_ROOT = Path('C:/Users/Admin/Documents/ChatGPT/fyp-replay-local/catalogs.staging/p3-20261001-954ab4a4-candidate-01')
REPOSITORY_ROOT = Path('C:/Users/Admin/Documents/ChatGPT/fyp')
REVIEWED_P3 = {'saved_catalog_contracts.py':'7229847a5baf18a4026421017d6a1d1b9277d3a85f86104211ca4fce1099da9c','saved_catalog_export.py':'14b0596425da0dbb40d658f4d96230419ef6d77b481301d3174bdfad7d60933d'}
SOURCE_BINDING_NAMES = ('saved_archive_contracts.py','saved_catalog_archive.py','saved_catalog_store.py','saved_catalog_import.py',
    'saved_catalog_models.py','0003_saved_evidence_catalog.py','0004_saved_read_views_and_activation.py','0005_saved_synthetic_approval_contract.py',*REVIEWED_P3)

class SavedArchiveError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)

def require(value, code):
    if value is not True: raise SavedArchiveError(code)

def digest(value):
    return type(value) is str and re.fullmatch('[0-9a-f]{64}',value) is not None

def uuid(value):
    try: return type(value) is str and str(UUID(value)) == value
    except (ValueError,TypeError,AttributeError): return False

def exact_keys(value, expected):
    require(type(value) is dict and set(value) == set(expected),'AUTHORIZATION_SCHEMA_MISMATCH')

def path(value):
    require(type(value) is str and bool(value),'INVALID_ARCHIVE_PATH')
    try:
        result = validate_path_spelling(value)
    except ValueError:
        raise SavedArchiveError('AMBIGUOUS_ARCHIVE_PATH') from None
    require(result.is_absolute() and str(result) == value,'INVALID_ARCHIVE_PATH')
    return result

def protected(value):
    value = Path(value)
    # Reject known real source/model roots without touching them.
    return (value == ACCEPTED_EXPORT_ROOT or ACCEPTED_EXPORT_ROOT in value.parents
            or value == REPOSITORY_ROOT or REPOSITORY_ROOT in value.parents
            or any(part.casefold() in ('temp','models','artifacts','catalogs') for part in value.parts))

@dataclass(frozen=True)
class SavedArchiveBinding:
    original_export_root: str
    actual_archive_root: str
    expected_manifest_sha256: str
    expected_catalog_id: str
    p4_operation_id: str
    p4_authorization_sha256: str
    promotion_receipt_sha256: str | None = None
    allow_synthetic_test: bool = False

    @classmethod
    def from_dict(cls,value):
        exact_keys(value,[f.name for f in fields(cls)])
        result=cls(**value); _binding_fields(result); return result

    def as_dict(self): return asdict(self)

@dataclass(frozen=True)
class CapturedSavedArchive:
    binding: SavedArchiveBinding
    manifest_bytes: bytes
    members: tuple[tuple[str,bytes],...]
    observations: tuple = ()

    def __post_init__(self):
        require(type(self.manifest_bytes) is bytes and type(self.members) is tuple,'IMMUTABLE_ARCHIVE_REQUIRED')
        require(all(type(item) is tuple and len(item)==2 and type(item[0]) is str and type(item[1]) is bytes for item in self.members),'IMMUTABLE_ARCHIVE_REQUIRED')
        require(len(self.members)==7 and set(name for name,_ in self.members)==set(ALL_MEMBERS[1:]),'ARCHIVE_MEMBER_SET_MISMATCH')

    @property
    def manifest(self): return strict_json(self.manifest_bytes)

    @property
    def buffers(self): return {'manifest.json':self.manifest_bytes,**dict(self.members)}

    @property
    def manifest_sha256(self): return sha256(self.manifest_bytes)

@dataclass(frozen=True)
class SavedOperationAuthorization:
    schema_version: str
    operation: str
    operation_id: str
    instruction_sha256: str
    implementation_commit: str
    source_bindings: dict
    archive_binding: dict | None
    member_pins: dict | None
    database_url: str | None
    expected_previous: str | None
    destination: str | None
    staging: str | None
    report_root: str
    final_test_authorized: bool
    synthetic_authored: bool
    target_catalog_id: str | None
    expected_manifest_sha256: str | None
    import_operation_id: str | None = None

    @classmethod
    def from_dict(cls,value):
        require(type(value) is dict,'AUTHORIZATION_SCHEMA_MISMATCH')
        exact_keys(value,_authorization_keys(value.get('operation')))
        result=cls(**value); validate_operation_authorization(result); return result

    def as_dict(self):
        value=asdict(self)
        if self.operation!='inspect-import': value.pop('import_operation_id')
        return value

    @property
    def sha256(self): return sha256(canonical_bytes(self.as_dict())+b'\n')


def _authorization_keys(operation):
    # Existing v1 operation documents keep their exact bytes/digest basis.
    return [f.name for f in fields(SavedOperationAuthorization) if f.name!='import_operation_id' or operation=='inspect-import']

def _binding_fields(binding):
    require(type(binding) is SavedArchiveBinding,'INVALID_ARCHIVE_BINDING')
    original=path(binding.original_export_root); actual=path(binding.actual_archive_root)
    require(digest(binding.expected_manifest_sha256) and uuid(binding.expected_catalog_id)
            and uuid(binding.p4_operation_id) and digest(binding.p4_authorization_sha256),'INVALID_ARCHIVE_BINDING')
    require(type(binding.allow_synthetic_test) is bool,'INVALID_ARCHIVE_BINDING')
    require(binding.promotion_receipt_sha256 is None or digest(binding.promotion_receipt_sha256),'INVALID_ARCHIVE_BINDING')
    return original,actual

def validate_binding(binding, *, manifest=None, retained_binding=None, authorization=None, human_operations=()):
    original,actual=_binding_fields(binding)
    real=(binding.expected_manifest_sha256 == ACCEPTED_MANIFEST_SHA256 or binding.expected_catalog_id==ACCEPTED_CATALOG_ID
          or protected(original) or protected(actual) or binding.allow_synthetic_test is False)
    if real:
        require(authorization is not None and 'capture' in human_operations,'REAL_ARCHIVE_AUTHORITY_REQUIRED')
    if authorization is not None:
        validate_operation_authorization(authorization)
        require(type(authorization.archive_binding) is dict,'AUTHORIZATION_BINDING_MISMATCH')
        declared=dict(authorization.archive_binding)
        expected=binding.as_dict(); expected.pop('p4_authorization_sha256')
        permitted_locations={declared['actual_archive_root']}
        if authorization.operation=='promote': permitted_locations.update((authorization.staging,authorization.destination))
        require(actual in {Path(p) for p in permitted_locations} and authorization.operation_id==binding.p4_operation_id,'AUTHORIZATION_BINDING_MISMATCH')
        declared['actual_archive_root']=binding.actual_archive_root
        require(declared==expected,'AUTHORIZATION_BINDING_MISMATCH')
        require(authorization.sha256==binding.p4_authorization_sha256,'AUTHORIZATION_BINDING_MISMATCH')
    if real:
        require(original==ACCEPTED_EXPORT_ROOT and binding.expected_manifest_sha256==ACCEPTED_MANIFEST_SHA256
                and binding.expected_catalog_id==ACCEPTED_CATALOG_ID and not binding.allow_synthetic_test,'UNAPPROVED_REAL_ARCHIVE')
    if retained_binding is not None:
        require(binding.original_export_root == retained_binding.original_export_root
                and binding.expected_catalog_id == retained_binding.expected_catalog_id
                and binding.expected_manifest_sha256 == retained_binding.expected_manifest_sha256,'ARCHIVE_LOCATION_BINDING_MISMATCH')
    if manifest is not None:
        require(manifest['catalog_id']==binding.expected_catalog_id,'ARCHIVE_CATALOG_BINDING_MISMATCH')
        if manifest['evidence_mode']=='development_validation':
            require(str(original)==manifest['approved_output_root'] and real,'ARCHIVE_LOCATION_BINDING_MISMATCH')
        else:
            require(binding.allow_synthetic_test and manifest['synthetic_authored'] is True,'FICTIONAL_ARCHIVE_SCOPE_REQUIRED')
    return binding

def validate_operation_authorization(value, operation=None, *, human_operations=None):
    if type(value) is dict:
        exact_keys(value,_authorization_keys(value.get('operation')))
        value=SavedOperationAuthorization(**value)
    require(type(value) is SavedOperationAuthorization,'AUTHORIZATION_SCHEMA_MISMATCH')
    require(value.schema_version=='saved-operation-authorization-v1' and type(value.operation) is str
            and value.operation in ('inspect','promote','import-inactive','inspect-import','status','activate','withdraw'),'UNSUPPORTED_OPERATION')
    require(uuid(value.operation_id) and digest(value.instruction_sha256)
            and type(value.implementation_commit) is str and re.fullmatch('[0-9a-f]{40}',value.implementation_commit) is not None,'INVALID_OPERATION_BINDING')
    require(value.final_test_authorized is False and type(value.synthetic_authored) is bool,'FINAL_TEST_AUTHORITY_FORBIDDEN')
    require(type(value.source_bindings) is dict and set(value.source_bindings)==set(SOURCE_BINDING_NAMES)
            and all(digest(v) for v in value.source_bindings.values()),'INVALID_SOURCE_BINDINGS')
    require(all(value.source_bindings[name]==expected for name,expected in REVIEWED_P3.items()),'REVIEWED_P3_CODE_MISMATCH')
    path(value.report_root)
    require(value.expected_previous is None or uuid(value.expected_previous),'INVALID_PREVIOUS_PUBLICATION')
    require(value.target_catalog_id is None or uuid(value.target_catalog_id),'INVALID_TARGET_PUBLICATION')
    require(value.expected_manifest_sha256 is None or digest(value.expected_manifest_sha256),'INVALID_TARGET_MANIFEST')
    if value.operation=='inspect-import':
        require(value.target_catalog_id is not None and value.expected_manifest_sha256 is not None and uuid(value.import_operation_id),'IMPORT_INSPECTION_BINDING_REQUIRED')
    elif value.operation=='activate':
        require(value.target_catalog_id is not None and value.expected_manifest_sha256 is not None,'TARGET_PUBLICATION_REQUIRED')
    elif value.operation=='withdraw':
        require(value.target_catalog_id is None and value.expected_previous is not None and value.expected_manifest_sha256 is not None,'WITHDRAWAL_PUBLICATION_REQUIRED')
    else:
        require(value.target_catalog_id is None and value.expected_manifest_sha256 is None,'UNEXPECTED_TARGET_PUBLICATION')
    if value.operation!='inspect-import':
        require(value.import_operation_id is None,'UNEXPECTED_IMPORT_OPERATION')
    if value.operation not in ('activate','withdraw'):
        require(value.expected_previous is None,'UNEXPECTED_PREVIOUS_PUBLICATION')
    for item in (value.destination,value.staging):
        if item is not None: path(item)
    require(value.database_url is None or (type(value.database_url) is str and re.fullmatch(r'postgresql\+psycopg://fyp_(catalog_importer|catalog_activator|api_reader)@127\.0\.0\.1:5440/fyp_replay_(test|dev)',value.database_url) is not None),'UNAPPROVED_DATABASE')
    if value.synthetic_authored and value.database_url is not None:
        require(value.database_url.endswith('/fyp_replay_test'),'FICTIONAL_DATABASE_REQUIRED')
    if value.operation in ('inspect','promote','import-inactive'):
        require(type(value.archive_binding) is dict and type(value.member_pins) is dict,'ARCHIVE_AUTHORIZATION_REQUIRED')
        exact_keys(value.archive_binding,[f.name for f in fields(SavedArchiveBinding) if f.name!='p4_authorization_sha256'])
        # Avoid circular authorization-digest validation here; acquisition validates the full tie.
        b=SavedArchiveBinding(**value.archive_binding,p4_authorization_sha256='0'*64)
        _binding_fields(b)
        require(digest(b.expected_manifest_sha256) and uuid(b.expected_catalog_id) and b.p4_operation_id==value.operation_id
                and type(b.allow_synthetic_test) is bool and b.allow_synthetic_test==value.synthetic_authored,'AUTHORIZATION_BINDING_MISMATCH')
        exact_keys(value.member_pins,ALL_MEMBERS)
        for name,pin in value.member_pins.items():
            exact_keys(pin,('length','sha256'))
            cap=2*1024*1024 if name=='manifest.json' else 13079670 if name=='source-records.jsonl' else 4*1024*1024
            require(type(pin['length']) is int and 0 < pin['length'] <= cap and digest(pin['sha256']),'INVALID_MEMBER_PIN')
        require(sum(p['length'] for p in value.member_pins.values())<=32*1024*1024,'ARCHIVE_SIZE_LIMIT')
        require(value.member_pins['manifest.json']['sha256']==b.expected_manifest_sha256,'AUTHORIZATION_BINDING_MISMATCH')
    else:
        require(value.archive_binding is None and value.member_pins is None,'UNEXPECTED_ARCHIVE_AUTHORIZATION')
    if value.operation=='promote': require(value.destination is not None and value.staging is not None,'PROMOTION_PATHS_REQUIRED')
    else: require(value.destination is None and value.staging is None,'UNEXPECTED_PROMOTION_PATHS')
    if value.operation in ('import-inactive','inspect-import','status','activate','withdraw'): require(value.database_url is not None,'DATABASE_AUTHORIZATION_REQUIRED')
    else: require(value.database_url is None,'UNEXPECTED_DATABASE_AUTHORIZATION')
    if value.database_url is not None:
        role='fyp_catalog_importer' if value.operation in ('import-inactive','inspect-import') else 'fyp_catalog_activator'
        require(value.database_url.startswith('postgresql+psycopg://'+role+'@'),'OPERATION_ROLE_MISMATCH')
    if value.archive_binding is not None and value.synthetic_authored is False:
        b=value.archive_binding
        durable=ACCEPTED_EXPORT_ROOT.parent.parent/'catalogs'/ACCEPTED_MANIFEST_SHA256
        require(path(b['original_export_root'])==ACCEPTED_EXPORT_ROOT and b['expected_catalog_id']==ACCEPTED_CATALOG_ID
                and b['expected_manifest_sha256']==ACCEPTED_MANIFEST_SHA256,'UNAPPROVED_REAL_ARCHIVE')
        if value.operation in ('inspect','promote'):
            require(path(b['actual_archive_root'])==ACCEPTED_EXPORT_ROOT,'UNAPPROVED_REAL_ARCHIVE')
        if value.operation=='promote':
            require(path(value.destination)==durable and path(value.staging)==durable.parent/('.p4-promote-'+value.operation_id),'UNAPPROVED_PROMOTION_PATHS')
        if value.operation=='import-inactive':
            require(path(b['actual_archive_root'])==durable and digest(b['promotion_receipt_sha256']),'PROMOTED_ARCHIVE_BINDING_REQUIRED')
    if operation is not None: require(value.operation==operation,'OPERATION_AUTHORIZATION_MISMATCH')
    if human_operations is not None: require(value.operation in human_operations,'HUMAN_OPERATION_AUTHORITY_REQUIRED')
    return value


PROMOTION_DIGEST_BASIS='canonical_utf8_json_without_receipt_sha256_plus_lf'
PROMOTION_RECEIPT_KEYS=('schema_version','operation_id','original_export_root','actual_read_root','destination','staging_path','manifest_sha256','created','files','observations','digest_basis','receipt_sha256','final_test_authorized')


def validate_promotion_receipt(value):
    """Structural/digest validity; neither this object nor its hash grants permission."""
    exact_keys(value,PROMOTION_RECEIPT_KEYS)
    require(value['schema_version']=='saved-promotion-receipt-v1' and uuid(value['operation_id'])
            and digest(value['manifest_sha256']) and type(value['created']) is bool
            and value['digest_basis']==PROMOTION_DIGEST_BASIS and value['final_test_authorized'] is False,'INVALID_PROMOTION_RECEIPT')
    path(value['original_export_root']); path(value['destination']); path(value['actual_read_root'])
    require(value['staging_path'] is None and value['created'] is False or type(value['staging_path']) is str and value['created'] is True,'INVALID_PROMOTION_RECEIPT')
    if value['staging_path'] is not None: path(value['staging_path'])
    exact_keys(value['files'],ALL_MEMBERS)
    total=0
    for name,pin in value['files'].items():
        exact_keys(pin,('length','sha256'))
        cap=2*1024*1024 if name=='manifest.json' else 13079670 if name=='source-records.jsonl' else 4*1024*1024
        require(type(pin['length']) is int and 0 < pin['length'] <= cap and digest(pin['sha256']),'INVALID_PROMOTION_RECEIPT')
        total+=pin['length']
    require(total<=32*1024*1024 and value['files']['manifest.json']['sha256']==value['manifest_sha256'],'INVALID_PROMOTION_RECEIPT')
    observations=value['observations']
    exact_keys(observations,('captured','staging','destination','identity_claim'))
    require(observations['identity_claim']=='within_each_capture_and_named_checkpoints_only','INVALID_PROMOTION_RECEIPT')
    keys=('name','path','length','sha256','device','file_id','mtime_ns','lstat_ctime_ns','fstat_ctime_ns','within_capture_stable','ancestors','observed_at_utc')
    for stage in ('captured','staging','destination'):
        group=observations[stage]
        require(type(group) is list and (len(group)==8 or len(group)==0 and (stage=='captured' or stage=='staging' and value['created'] is False)),'INVALID_PROMOTION_RECEIPT')
        if group: require(tuple(item.get('name') for item in group)==ALL_MEMBERS,'INVALID_PROMOTION_RECEIPT')
        for item in group:
            exact_keys(item,keys)
            require(item['within_capture_stable'] is True and type(item['length']) is int and item['length']==value['files'][item['name']]['length']
                    and item['sha256']==value['files'][item['name']]['sha256'],'INVALID_PROMOTION_RECEIPT')
            observed_path=path(item['path'])
            base=value['actual_read_root'] if stage=='captured' else value['staging_path'] if stage=='staging' else value['destination']
            require(base is not None and observed_path==path(base)/item['name'],'INVALID_PROMOTION_RECEIPT')
            require(all(type(item[key]) is int and item[key]>=0 for key in ('device','file_id','mtime_ns','lstat_ctime_ns','fstat_ctime_ns')),'INVALID_PROMOTION_RECEIPT')
            require(type(item['observed_at_utc']) is str and item['observed_at_utc'].endswith('+00:00'),'INVALID_PROMOTION_RECEIPT')
            from datetime import datetime,timezone
            try: stamp=datetime.fromisoformat(item['observed_at_utc'])
            except ValueError: raise SavedArchiveError('INVALID_PROMOTION_RECEIPT')
            require(stamp.utcoffset()==timezone.utc.utcoffset(stamp),'INVALID_PROMOTION_RECEIPT')
            require(type(item['ancestors']) is list and len(item['ancestors'])>0,'INVALID_PROMOTION_RECEIPT')
            for ancestor in item['ancestors']:
                require(type(ancestor) is list and len(ancestor)==5 and all(type(x) is int and x>=0 for x in ancestor[1:]),'INVALID_PROMOTION_RECEIPT')
                path(ancestor[0])
    basis={key:val for key,val in value.items() if key!='receipt_sha256'}
    require(digest(value['receipt_sha256']) and value['receipt_sha256']==sha256(canonical_bytes(basis)+b'\n'),'PROMOTION_RECEIPT_HASH_MISMATCH')
    return value
