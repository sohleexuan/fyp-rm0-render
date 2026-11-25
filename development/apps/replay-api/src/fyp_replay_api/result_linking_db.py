"""Append-only result facts, associations and conflicts; DB-only read metadata."""
from .development_history_db import HistoryError
from .execution_processing import LOCAL_STRICT_RECORD, validate_local_strict_record
from .provider_input import digest
from .upcoming import timestamp


EVALUATION_POLICY='prediction-before-source-kickoff-v1'
KICKOFF_BASIS='provider_utcDate_in_retained_snapshot'
REAL_RESULT_DOMAIN='selected_model_execution'


def result_evidence_kind(kind):
    # Both real execution types use the same final score and conflict history.
    return REAL_RESULT_DOMAIN if kind==LOCAL_STRICT_RECORD else kind


def verified_execution(prediction):
    kind=prediction.get('evidence_kind')
    if kind not in (REAL_RESULT_DOMAIN,LOCAL_STRICT_RECORD):return False
    try:validate_local_strict_record(prediction)
    except (AttributeError,KeyError,TypeError,ValueError):return False
    return True


def pre_match_timing(cutoff,generated,saved,source):
    """Compare each prediction with the adopted result source, never its old fixture."""
    def instant(value):
        try:return timestamp(value)
        except (ValueError,TypeError,OverflowError):return None
    times=[instant(value) for value in (cutoff,generated,saved)]
    kickoff=instant(source.get('kickoff_at_utc')) if source.get('kickoff_time_basis')==KICKOFF_BASIS else None
    reasons=[]
    if any(value is None for value in times):reasons.append('PREDICTION_TIME_UNKNOWN')
    if kickoff is None:reasons.append('SOURCE_KICKOFF_UNKNOWN')
    c,g,s=times
    if c is not None and g is not None and c>g:reasons.append('INPUT_CUTOFF_AFTER_GENERATION')
    if g is not None and s is not None and g>s:reasons.append('GENERATION_AFTER_SAVE')
    if s is not None and kickoff is not None and s>=kickoff:reasons.append('SAVE_NOT_BEFORE_SOURCE_KICKOFF')
    failed=any(code in reasons for code in ['INPUT_CUTOFF_AFTER_GENERATION','GENERATION_AFTER_SAVE','SAVE_NOT_BEFORE_SOURCE_KICKOFF'])
    return {'timing_state':'failed' if failed else 'unknown' if reasons else 'passed','reason_codes':reasons,
        **dict(zip(['input_cutoff_at_utc','generated_at_utc','saved_at_utc','source_kickoff_at_utc'],
            [value.isoformat() if value else None for value in [*times,kickoff]],strict=True))}


def evaluation_status(prediction,saved,result,state):
    preview=prediction.get('preview',{})
    timing=pre_match_timing(preview.get('input_cutoff_utc'),preview.get('completed_at_utc'),saved,
        result.get('source',{}) if result else {})
    reasons=[]
    if state!='verified_result_linked':reasons.append('RESULT_CONFLICT' if state=='result_conflict' else 'VERIFIED_RESULT_REQUIRED')
    if not verified_execution(prediction):reasons.append('REAL_EXECUTION_REQUIRED')
    ineligible=bool(reasons) or timing['timing_state']=='failed'
    return {'policy_version':EVALUATION_POLICY,'state':'ineligible' if ineligible else 'unknown' if timing['timing_state']=='unknown' else 'eligible',
        **timing,'reason_codes':reasons+timing['reason_codes']}


def statuses(connection,record_ids):
    if not record_ids:return {}
    rows=connection.execute('''SELECT p.record_id,l.linked_at,r.result_id,r.document,r.recorded_at,
        c.conflict_id,c.reason_code,c.detected_at,p.document,p.saved_at
        FROM fr3_preview.records p
        LEFT JOIN fr3_preview.result_links l ON l.record_id=p.record_id
        LEFT JOIN fr3_preview.final_results r ON r.result_id=l.result_id
        LEFT JOIN LATERAL (SELECT conflict_id,reason_code,detected_at FROM fr3_preview.result_conflicts
            WHERE evidence_kind=CASE p.document->>'evidence_kind' WHEN 'local_strict_prediction'
                THEN 'selected_model_execution' ELSE p.document->>'evidence_kind' END
                AND provider_match_id=p.provider_match_id
            ORDER BY detected_at DESC,conflict_id DESC LIMIT 1) c ON true
        WHERE p.record_id=ANY(%s::uuid[])''',(record_ids,)).fetchall()
    output={}
    for record_id,linked,result_id,document,recorded,conflict_id,reason,detected,prediction,saved in rows:
        result={**document,'result_id':str(result_id),'recorded_at_utc':recorded.isoformat(),'linked_at_utc':linked.isoformat()} if result_id else None
        state='result_conflict' if conflict_id else 'verified_result_linked' if result_id else 'awaiting_verified_result'
        evaluation=evaluation_status(prediction,saved.isoformat(),result,state)
        output[str(record_id)]={'state':state,'label':{'result_conflict':'Result conflict — review required',
            'verified_result_linked':'Verified result linked','awaiting_verified_result':'Awaiting verified result'}[state],
            'result':result,'conflict':{'conflict_id':str(conflict_id),'reason_code':reason,'detected_at_utc':detected.isoformat()} if conflict_id else None,
            'evaluation_eligibility':evaluation,'eligible_for_completed_evaluation':evaluation['state']=='eligible'}
    return output


class ResultStore:
    def __init__(self,database):self.database=database

    def _conflict(self,connection,saved,candidate,reason,existing=None):
        from psycopg.types.json import Jsonb
        row=connection.execute('''INSERT INTO fr3_preview.result_conflicts
            (record_id,evidence_kind,provider_match_id,existing_result_id,reason_code,candidate_sha256,candidate)
            VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(record_id,reason_code,candidate_sha256) DO NOTHING
            RETURNING conflict_id''',(saved['record_id'],result_evidence_kind(saved['document']['evidence_kind']),saved['provider_match_id'],existing,
                reason,digest(candidate),Jsonb(candidate))).fetchone()
        if row is None:
            row=connection.execute('''SELECT conflict_id FROM fr3_preview.result_conflicts
                WHERE record_id=%s AND reason_code=%s AND candidate_sha256=%s''',(saved['record_id'],reason,digest(candidate))).fetchone()
        return row[0]

    def _receipt(self,connection,saved,state,conflict_id=None):
        status=statuses(connection,[saved['record_id']])[saved['record_id']]
        if status['state']=='result_conflict':state='conflict'
        return {'schema_version':'development-result-link-v1','committed':True,'state':state,
            'record_id':saved['record_id'],'provider_match_id':saved['provider_match_id'],
            'result_id':status['result']['result_id'] if status['result'] else None,
            'conflict_id':str(conflict_id) if conflict_id else None,'result_status':status}

    def record_conflict(self,saved,candidate,reason):
        try:
            with self.database.connect() as connection:
                existing=connection.execute('SELECT result_id FROM fr3_preview.final_results WHERE evidence_kind=%s AND provider_match_id=%s',
                    (result_evidence_kind(saved['document']['evidence_kind']),saved['provider_match_id'])).fetchone()
                conflict_id=self._conflict(connection,saved,candidate,reason,existing[0] if existing else None)
                value=self._receipt(connection,saved,'conflict',conflict_id)
            return value
        except Exception:raise HistoryError('RESULT_LINK_WRITE_FAILED') from None

    def link(self,saved,candidate):
        from psycopg.types.json import Jsonb
        try:
            from .result_linking import fixture_identity
            if (candidate['evidence_kind']!=result_evidence_kind(saved['document']['evidence_kind'])
                    or candidate['identity']!=fixture_identity(saved['document']['fixture'])):
                raise HistoryError('RESULT_IDENTITY_CONFLICT',409)
            facts=digest({k:candidate[k] for k in ['evidence_kind','identity','home_goals','away_goals']})
            with self.database.connect() as connection:
                row=connection.execute('''INSERT INTO fr3_preview.final_results(evidence_kind,provider_match_id,facts_sha256,document)
                    VALUES(%s,%s,%s,%s) ON CONFLICT(evidence_kind,provider_match_id) DO NOTHING RETURNING result_id,facts_sha256,document''',
                    (candidate['evidence_kind'],saved['provider_match_id'],facts,Jsonb(candidate))).fetchone()
                if row is None:
                    row=connection.execute('SELECT result_id,facts_sha256,document FROM fr3_preview.final_results WHERE evidence_kind=%s AND provider_match_id=%s',
                        (candidate['evidence_kind'],saved['provider_match_id'])).fetchone()
                if row[1]!=facts:
                    conflict_id=self._conflict(connection,saved,candidate,'RESULT_FACTS_CONFLICT',row[0])
                    value=self._receipt(connection,saved,'conflict',conflict_id)
                elif (row[2]['source'].get('kickoff_at_utc') is not None and
                    timestamp(row[2]['source']['kickoff_at_utc'])!=timestamp(candidate['source'].get('kickoff_at_utc'))):
                    # A changed source time must not silently preserve an eligible
                    # status. Keep the immutable adopted result and the new evidence.
                    conflict_id=self._conflict(connection,saved,candidate,'RESULT_KICKOFF_CONFLICT',row[0])
                    value=self._receipt(connection,saved,'conflict',conflict_id)
                else:
                    current=statuses(connection,[saved['record_id']])[saved['record_id']]
                    if current['state']=='result_conflict':value=self._receipt(connection,saved,'conflict')
                    else:
                        linked=connection.execute('''INSERT INTO fr3_preview.result_links(record_id,result_id) VALUES(%s,%s)
                            ON CONFLICT(record_id) DO NOTHING RETURNING record_id''',(saved['record_id'],row[0])).fetchone()
                        value=self._receipt(connection,saved,'linked' if linked else 'already_linked')
            return value  # Only after the transaction committed.
        except HistoryError:raise
        except Exception:raise HistoryError('RESULT_LINK_WRITE_FAILED') from None
