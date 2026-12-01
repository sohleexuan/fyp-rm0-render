"""Explicit, isolated PostgreSQL storage for immutable development previews."""
from dataclasses import dataclass,field
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
from uuid import UUID

from .provider_input import digest

ROOT=Path(__file__).resolve().parents[4]
DATABASE='fyp_fr3_preview_dev'
APP_ROLE='fyp_fr3_preview_app'
OWNER_ROLE='fyp_fr3_preview_owner'


class HistoryError(Exception):
    def __init__(self,code,status=503):self.code,self.status=code,status;super().__init__(code)


def protect(raw,*,decrypt=False):
    """Windows user DPAPI; only encrypted credential bytes persist locally."""
    if os.name!='nt':raise ValueError('WINDOWS_DPAPI_REQUIRED')
    class Blob(ctypes.Structure):_fields_=[('size',wintypes.DWORD),('data',ctypes.POINTER(ctypes.c_byte))]
    buffer=ctypes.create_string_buffer(raw);source=Blob(len(raw),ctypes.cast(buffer,ctypes.POINTER(ctypes.c_byte)));target=Blob()
    fn=ctypes.windll.crypt32.CryptUnprotectData if decrypt else ctypes.windll.crypt32.CryptProtectData
    if not fn(ctypes.byref(source),None,None,None,None,1,ctypes.byref(target)):raise OSError('CREDENTIAL_PROTECTION_FAILED')
    try:return ctypes.string_at(target.data,target.size)
    finally:ctypes.windll.kernel32.LocalFree(target.data)


@dataclass(frozen=True)
class HistoryDatabase:
    port:int
    cluster_name:str
    data_directory:Path
    secret_file:Path
    password:str=field(repr=False,default='')
    allow_external_runtime:bool=False

    @classmethod
    def load(cls,path,*,allow_external_runtime=False):
        configuration=Path(path).resolve()
        raw=json.loads(configuration.read_text(encoding='utf-8'))
        if set(raw)!={'host','port','database','user','cluster_name','data_directory','secret_file','bin_directory'}:raise ValueError('INVALID_HISTORY_CONFIGURATION')
        if (raw['host'],raw['database'],raw['user'])!=('127.0.0.1',DATABASE,APP_ROLE):raise ValueError('ISOLATED_HISTORY_DATABASE_REQUIRED')
        directory=(configuration.parent/Path(raw['data_directory'])).resolve()
        secret=(configuration.parent/Path(raw['secret_file'])).resolve()
        value=cls(raw['port'],raw['cluster_name'],directory,secret,allow_external_runtime=allow_external_runtime)
        value.validate()
        secrets=json.loads(protect(value.secret_file.read_bytes(),decrypt=True))
        return cls(value.port,value.cluster_name,value.data_directory,value.secret_file,secrets['app'],allow_external_runtime)

    def validate(self):
        if type(self.port)is not int or not 1024<=self.port<=65535 or self.port==5440:raise ValueError('ISOLATED_HISTORY_PORT_REQUIRED')
        if not self.cluster_name.startswith('fyp-fr3-preview-'):raise ValueError('ISOLATED_HISTORY_CLUSTER_REQUIRED')
        runtime=(ROOT/'.runtime').resolve()
        directory=self.data_directory.resolve()
        if ((not self.allow_external_runtime and runtime not in directory.parents) or
                self.secret_file.resolve().parent!=directory.parent/'private'):
            raise ValueError('ISOLATED_HISTORY_DIRECTORY_REQUIRED')

    def connect(self):
        self.validate()
        if not self.password:raise HistoryError('HISTORY_NOT_CONFIGURED')
        import psycopg
        connection=psycopg.connect(host='127.0.0.1',port=self.port,dbname=DATABASE,user=APP_ROLE,password=self.password,
            connect_timeout=3,application_name='fyp_fr3_preview_storage',sslmode='disable',autocommit=True,
            options='-c search_path=fr3_preview,pg_catalog -c timezone=UTC -c statement_timeout=5000 -c lock_timeout=5000')
        try:
            actual=connection.execute("SELECT current_database(),current_user,host(inet_server_addr()),inet_server_port(),current_setting('cluster_name')").fetchone()
            if actual!=(DATABASE,APP_ROLE,'127.0.0.1',self.port,self.cluster_name):raise HistoryError('HISTORY_DATABASE_IDENTITY_MISMATCH')
            connection.autocommit=False
            return connection
        except Exception:
            connection.close();raise


def configured_store():
    path=os.environ.get('FYP_DEVELOPMENT_HISTORY_CONFIG')
    return PreviewStore(HistoryDatabase.load(path)) if path else None


def envelope(row):
    return {'record_id':str(row[0]),'execution_id':str(row[1]),'provider_match_id':row[2],
        'saved_at_utc':row[3].isoformat(),'content_sha256':row[4],'document':row[5],
        'result_status':result_status()}


def result_status():
    return {'state':'awaiting_verified_result','label':'Awaiting verified result','result':None,'conflict':None,
        'eligible_for_completed_evaluation':False}


def validate_record_archive(document, database):
    from .execution_processing import validate_local_strict_record
    try:
        validate_local_strict_record(document)
    except (ValueError, TypeError, KeyError):
        raise HistoryError('HISTORY_STRICT_RECORD_INVALID') from None
    binding = document.get('source_archive')
    if binding is None:
        return  # Older immutable records retain their original contents.
    from .source_archive import PostgresSourceArchive, validate_binding
    from .upcoming import timestamp
    try:
        validate_binding(binding, fixture=document['fixture'],
            snapshot_sha=document['input']['feature_snapshot_sha256'],
            cutoff=timestamp(document['preview']['input_cutoff_utc']),
            archive=PostgresSourceArchive(database))
    except (ValueError, KeyError, TypeError):
        raise HistoryError('HISTORY_SOURCE_ARCHIVE_INVALID') from None


class PreviewStore:
    def __init__(self,database):self.database=database

    def save(self,document,before_commit):
        """ON CONFLICT waits for the other transaction; receipt follows commit."""
        fingerprint=digest(document)
        try:
            validate_record_archive(document, self.database)
            with self.database.connect() as connection:
                row=connection.execute('''INSERT INTO fr3_preview.records(execution_id,provider_match_id,kickoff_at,content_sha256,document)
                    VALUES(%s,%s,%s,%s,%s) ON CONFLICT(execution_id) DO NOTHING
                    RETURNING record_id,execution_id,provider_match_id,saved_at,content_sha256,document''',
                    (document['execution_id'],document['fixture']['provider_match_id'],document['fixture']['kickoff_at_utc'],fingerprint,
                     __import__('psycopg.types.json',fromlist=['Jsonb']).Jsonb(document))).fetchone()
                duplicate=row is None
                if duplicate:
                    row=connection.execute('SELECT record_id,execution_id,provider_match_id,saved_at,content_sha256,document FROM fr3_preview.records WHERE execution_id=%s',
                        (document['execution_id'],)).fetchone()
                    if row is None or row[4]!=fingerprint:raise HistoryError('EXECUTION_CONTENT_CONFLICT',409)
                else:before_commit()
                result=envelope(row)
            return receipt(result,duplicate)
        except HistoryError:raise
        except Exception:raise HistoryError('HISTORY_WRITE_FAILED') from None

    def execution(self,execution_id):
        return self._one('execution_id',execution_id,missing_ok=True)

    def detail(self,record_id):return self._one('record_id',record_id)

    def fixture_pinned_ids(self, match_id, kickoff, record_ids):
        with self.database.connect() as con:
            rows = con.execute("""SELECT record_id FROM fr3_preview.records
                WHERE provider_match_id=%s AND kickoff_at=%s AND record_id=ANY(%s::uuid[])""",
                (match_id, kickoff, list(record_ids)))
            return [str(row[0]) for row in rows]

    def general_view_admissions(self, record_id=None, *, match_id=None):
        """Read explicit display decisions without enumerating prediction history."""
        with self.database.connect() as connection:
            connection.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            # Older installations still serve their packaged display list before migration.
            if connection.execute("SELECT to_regclass('fr3_preview.general_view_admissions')").fetchone()[0] is None:
                return {}
            query = 'SELECT record_id,content_sha256 FROM fr3_preview.general_view_admissions'
            if record_id is not None:
                rows = connection.execute(query + ' WHERE record_id=%s', (record_id,))
            elif match_id is not None:
                rows = connection.execute("""SELECT a.record_id,a.content_sha256 FROM fr3_preview.general_view_admissions a
                    JOIN fr3_preview.records r ON r.record_id=a.record_id WHERE r.provider_match_id=%s""", (match_id,))
            else:
                rows = connection.execute(query + ' ORDER BY admitted_at DESC,record_id DESC LIMIT 100')
            return {str(rid): fingerprint for rid, fingerprint in rows}

    def allow_general_view(self, record_id, fingerprint):
        with self.database.connect() as connection:
            connection.execute('''INSERT INTO fr3_preview.general_view_admissions(record_id,content_sha256)
                SELECT record_id,content_sha256 FROM fr3_preview.records
                WHERE record_id=%s AND content_sha256=%s AND document->>'evidence_kind'='local_strict_prediction'
                ON CONFLICT (record_id) DO NOTHING''', (record_id, fingerprint))
            row = connection.execute('SELECT content_sha256 FROM fr3_preview.general_view_admissions WHERE record_id=%s',
                                     (record_id,)).fetchone()
            if not row or row[0] != fingerprint:
                raise HistoryError('GENERAL_VIEW_ADMISSION_CONFLICT', 409)

    def _one(self,column,identifier,missing_ok=False):
        try:
            UUID(identifier)
            with self.database.connect() as connection:
                connection.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
                row=connection.execute(f'SELECT record_id,execution_id,provider_match_id,saved_at,content_sha256,document FROM fr3_preview.records WHERE {column}=%s',(identifier,)).fetchone()
                if row is None:
                    if missing_ok:return None
                    raise HistoryError('HISTORY_RECORD_NOT_FOUND',404)
                value=envelope(row)
                if digest(value['document'])!=value['content_sha256']:raise HistoryError('HISTORY_CONTENT_INVALID')
                validate_record_archive(value['document'], self.database)
                from .result_linking_db import statuses
                value['result_status']=statuses(connection,[value['record_id']])[value['record_id']]
            return value
        except HistoryError:raise
        except Exception:raise HistoryError('HISTORY_READ_FAILED') from None

    def listing(self,page,page_size,match_id=None,team_id=None):
        conditions=[];parameters=[]
        if match_id is not None:
            conditions.append('provider_match_id=%s');parameters.append(match_id)
        if team_id is not None:
            conditions.append("(document->'fixture'->'home_team'->>'provider_id'=%s OR document->'fixture'->'away_team'->>'provider_id'=%s)")
            parameters.extend((str(team_id),str(team_id)))
        where=' WHERE '+' AND '.join(conditions) if conditions else ''
        try:
            with self.database.connect() as connection:
                # Options, count and rows share one DB snapshot; no fixture cache.
                connection.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
                total=connection.execute('SELECT count(*) FROM fr3_preview.records'+where,parameters).fetchone()[0]
                rows=connection.execute('''SELECT record_id,execution_id,provider_match_id,saved_at,content_sha256,
                    document->'fixture',document->>'evidence_kind',document->'preview'->>'state',
                    document->'preview'->>'completed_at_utc'
                    FROM fr3_preview.records'''+where+' ORDER BY saved_at DESC,record_id DESC LIMIT %s OFFSET %s',
                    (*parameters,page_size,(page-1)*page_size)).fetchall()
                items=[{'record_id':str(r[0]),'execution_id':str(r[1]),'provider_match_id':r[2],'saved_at_utc':r[3].isoformat(),
                    'content_sha256':r[4],'fixture':r[5],'evidence_kind':r[6],'state':r[7],
                    'generated_at_utc':r[8],'result_status':result_status(),
                    'mode':'development_preview','publishable':False} for r in rows]
                from .result_linking_db import statuses
                linked=statuses(connection,[item['record_id'] for item in items])
                for item in items:item['result_status']=linked[item['record_id']]
                matches=connection.execute('''SELECT DISTINCT ON (provider_match_id) provider_match_id,document->'fixture'
                    FROM fr3_preview.records ORDER BY provider_match_id,saved_at DESC,record_id DESC''').fetchall()
                teams=connection.execute('''SELECT DISTINCT ON (team->>'provider_id') team
                    FROM fr3_preview.records CROSS JOIN LATERAL
                    (VALUES (document->'fixture'->'home_team'),(document->'fixture'->'away_team')) AS sides(team)
                    ORDER BY team->>'provider_id',saved_at DESC,record_id DESC''').fetchall()
                options={'matches':[{'provider_match_id':mid,'label':f"{f['home_team']['name']} v {f['away_team']['name']} · {f['season_label']} · Match {mid}"} for mid,f in matches],
                    'teams':sorted([{'provider_id':t[0]['provider_id'],'name':t[0]['name']} for t in teams],key=lambda t:(t['name'].casefold(),t['provider_id']))}
            return {'schema_version':'development-preview-history-v1','page':page,'page_size':page_size,'total':total,
                'sort':'saved_at_desc_record_id_desc','items':items,'has_more':page*page_size<total,
                'filters':{'match_id':match_id,'team_id':team_id},'filter_options':options}
        except Exception:raise HistoryError('HISTORY_READ_FAILED') from None


def receipt(record,duplicate):
    return {'schema_version':'development-preview-save-v1','committed':True,'state':'already_saved' if duplicate else 'saved',
        'record_id':record['record_id'],'execution_id':record['execution_id'],'provider_match_id':record['provider_match_id'],
        'saved_at_utc':record['saved_at_utc'],'content_sha256':record['content_sha256'],'mode':'development_preview','publishable':False}
