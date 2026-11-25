"""Explicit administrator settlement from retained snapshots; no HTTP client."""
from datetime import date
import json
from pathlib import Path

from .current_season import season_identity
from .development_history_db import HistoryError,ROOT
from .provider_input import digest
from .result_linking_db import REAL_RESULT_DOMAIN,result_evidence_kind
from .upcoming import ENDPOINT,ProviderFailure,identifier,timestamp,utc_now

VERSION='retained-final-result-v1'


class ResultRejected(Exception):
    def __init__(self,code,*,conflict=None):self.code,self.conflict=code,conflict;super().__init__(code)


def fixture_identity(fixture):
    if (fixture['provider'],fixture['competition_id'],fixture['competition_code'])!=('football-data.org',2021,'PL'):
        raise ValueError()
    home=identifier(fixture['home_team']['provider_id']);away=identifier(fixture['away_team']['provider_id'])
    if home==away:raise ValueError()
    return {'provider':'football-data.org','competition_id':2021,'competition_code':'PL',
        'provider_match_id':identifier(fixture['provider_match_id']),'season_id':identifier(fixture['season_id']),
        'season_start_date':date.fromisoformat(fixture['season_start_date']).isoformat(),
        'season_end_date':date.fromisoformat(fixture['season_end_date']).isoformat(),
        'home_team_id':home,'away_team_id':away}


class CachedFinalResults:
    """The server controls the directory and the provenance domain, never a client.

    Synthetic instances are test-only and cannot supply selected-model records.
    Every call re-reads the bytes; no TTL refresh or first-FINISHED substitution.
    """
    def __init__(self,directory=ROOT/'.runtime/fr3-current-season',*,synthetic=False,clock=utc_now):
        self.directory,self.synthetic,self.clock=Path(directory),synthetic,clock

    def read(self,fixture,evidence_kind):
        required='synthetic_test' if self.synthetic else REAL_RESULT_DOMAIN
        if result_evidence_kind(evidence_kind)!=required:raise ResultRejected('RESULT_SOURCE_DOMAIN_MISMATCH')
        try:
            path=self.directory/f'season-{identifier(fixture["season_id"])}.json'
            with path.open('rb') as stream:raw=stream.read(2_500_001)
            if len(raw)>2_500_000:raise ValueError()
            entry=json.loads(raw)
        except FileNotFoundError:raise ResultRejected('RESULT_SOURCE_UNAVAILABLE') from None
        except (OSError,ValueError,TypeError,KeyError):raise ResultRejected('RESULT_SOURCE_INVALID') from None
        return self.verify(entry,fixture,evidence_kind)

    def verify(self,entry,fixture,evidence_kind):
        evidence_kind=result_evidence_kind(evidence_kind)
        if evidence_kind!=('synthetic_test' if self.synthetic else REAL_RESULT_DOMAIN):
            raise ResultRejected('RESULT_SOURCE_DOMAIN_MISMATCH')
        try:
            expected=fixture_identity(fixture);payload=entry['payload'];record=entry['record']
            fingerprint=digest(payload)
            if record['response_sha256']!=fingerprint or (record['source'],record['endpoint'])!=('football-data.org',ENDPOINT):
                raise ValueError()
            if self.synthetic!= (entry.get('synthetic_test') is True):raise ValueError()
            fetched=timestamp(record['fetched_at_utc']);started=timestamp(record['fetched_started_at_utc'])
            if fetched is None or started is None or not started<=fetched<=self.clock():raise ValueError()
            matches=payload['matches']
            if not isinstance(matches,list) or not 1<=len(matches)<=500 or type(payload['resultSet']['count'])is not int or payload['resultSet']['count']!=len(matches):
                raise ValueError()
            ids=[identifier(m['id']) for m in matches]
            if len(set(ids))!=len(ids):raise ResultRejected('RESULT_DUPLICATE_MATCH_ID')
            if expected['provider_match_id'] not in ids:raise ResultRejected('RESULT_NOT_IN_SOURCE')
            match=matches[ids.index(expected['provider_match_id'])]
            sid,start,end=season_identity(match['season'])
            observed={'provider':'football-data.org','competition_id':identifier(match['competition']['id']),
                'competition_code':match['competition']['code'],'provider_match_id':identifier(match['id']),
                'season_id':sid,'season_start_date':start.isoformat(),'season_end_date':end.isoformat(),
                'home_team_id':identifier(match['homeTeam']['id']),'away_team_id':identifier(match['awayTeam']['id'])}
            source={'name':'Synthetic test snapshot' if self.synthetic else 'football-data.org','endpoint':ENDPOINT,
                'response_sha256':fingerprint,'match_content_sha256':digest(match),
                'fetched_started_at_utc':started.isoformat(),'fetched_at_utc':fetched.isoformat(),
                'provider_updated_at_utc':None,'actual_completed_at_utc':None,'original_published_at_utc':None,
                'independently_verified':False,'verification_scope':VERSION}
            if (payload['competition']['id'],payload['competition']['code'])!=(2021,'PL'):
                raise ResultRejected('RESULT_COMPETITION_MISMATCH',conflict={'identity':observed,'source':source})
            if (season_identity({'id':record['season_id'],'startDate':record['season_start_date'],'endDate':record['season_end_date']})!=(sid,start,end) or
                record['requested_season_year']!=start.year or str(payload.get('filters',{}).get('season',start.year))!=str(start.year) or
                observed!=expected):
                raise ResultRejected('RESULT_IDENTITY_CONFLICT',conflict={'identity':observed,'source':source})
            if match.get('status')!='FINISHED':raise ResultRejected('RESULT_NOT_FINISHED')
            score=match.get('score');full=score.get('fullTime') if isinstance(score,dict) else None
            if not isinstance(full,dict) or any(type(full.get(k))is not int or not 0<=full[k]<=100 for k in ['home','away']):
                raise ResultRejected('RESULT_FULL_TIME_SCORE_INVALID')
            if score.get('duration')!='REGULAR':raise ResultRejected('RESULT_DURATION_UNSUPPORTED')
            kickoff=timestamp(match.get('utcDate'))
            if kickoff is None or not start<=kickoff.date()<=end or kickoff>fetched:raise ResultRejected('RESULT_SOURCE_TIME_INVALID')
            source['kickoff_at_utc']=kickoff.isoformat()
            source['kickoff_time_basis']='provider_utcDate_in_retained_snapshot'
            updated=timestamp(match.get('lastUpdated'))
            if match.get('lastUpdated') is not None and (updated is None or updated>fetched):raise ResultRejected('RESULT_SOURCE_TIME_INVALID')
            source['provider_updated_at_utc']=updated.isoformat() if updated else None
            home,away=full['home'],full['away'];wdl='H' if home>away else 'A' if away>home else 'D'
            if score.get('winner') not in (None,{'H':'HOME_TEAM','A':'AWAY_TEAM','D':'DRAW'}[wdl]):
                raise ResultRejected('RESULT_SCORE_FIELDS_CONFLICT',conflict={'identity':observed,'source':source,'home_goals':home,'away_goals':away})
            return {'verification_version':VERSION,'evidence_kind':evidence_kind,'identity':expected,
                'home_goals':home,'away_goals':away,'wdl':wdl,'ou_2_5':'Under' if home+away<=2 else 'Over','source':source}
        except ResultRejected:raise
        except (ValueError,TypeError,KeyError,AttributeError,OverflowError,ProviderFailure):
            raise ResultRejected('RESULT_SOURCE_INVALID') from None


class ResultLinkService:
    def __init__(self,store,reader=None):self.store,self.reader=store,reader

    def link(self,record_id):
        if self.reader is None:raise HistoryError('RESULT_LINKING_DISABLED')
        saved=self.store.detail(record_id);document=saved['document']
        try:candidate=self.reader.read(document['fixture'],document['evidence_kind'])
        except ResultRejected as error:
            if error.conflict is None:raise HistoryError(error.code,409) from None
            from .result_linking_db import ResultStore
            return ResultStore(self.store.database).record_conflict(saved,error.conflict,error.code)
        from .result_linking_db import ResultStore
        return ResultStore(self.store.database).link(saved,candidate)
