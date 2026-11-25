"""An accepted later match roster retains earlier completion revision evidence."""
import copy
import json

import pytest

from fyp_replay_api import collected_completion_freshness as completion
from fyp_replay_api import completion_ledger
from fyp_replay_api.source_archive import SourceArchiveError, _digest, _utc


@pytest.fixture
def expanded_collection(monkeypatch):
    scope = {'tournamentId': 17, 'statusId': 2,
             'from': '2026-08-21T00:00:00Z', 'to': '2026-11-24T00:00:00Z'}
    gap = {'tournamentId': 17, 'from': scope['to'], 'to': '2026-11-27T00:00:00Z'}
    selected = dict(capture_id='current-full-roster', raw_sha256='selected-body',
                    ingested_at_utc='2026-11-25T08:01:00Z', response_received_at_utc='2026-11-25T08:00:00Z')
    rows, links = [], []
    for index in (1, 2):
        row = dict(fixtureId=f'odds-{index}', statusId=2,
                   participant1Id=index, participant2Id=index+10, sportId=10,
                   seasonId=140756, tournamentId=17, startTime=f'2026-11-{index:02d}T15:00:00Z',
                   trueEndTime=f'2026-11-{index:02d}T17:00:00Z')
        rows.append(row)
        links.append(dict(completion_fixture_id=row['fixtureId'], match_id=f'match-{index}',
                          provider_match_id=500+index, score_version_sha256=f'new-score-{index}',
                          completion_version_sha256=_digest(row), completed_at_utc=row['trueEndTime']))
    history = dict(bindings=dict(matches=links, completion_capture_id=selected['capture_id'],
                                 completion_raw_sha256=selected['raw_sha256'], content_sha256='new-binding'),
                   captures={'historical_completions': selected})
    old_link = dict(links[0], score_version_sha256='old-score-1')
    old_version = dict(football_data_match_id=501, score_version_sha256='old-score-1',
                       oddspapi_fixture_id='odds-1', trueEndTime='2026-11-01T17:00:15Z',
                       version_sha256='accepted-correction', received_at_utc='2026-11-25T09:29:00Z',
                       capture_id='old-roster-later-correction', batch_id='old-roster-later-correction',
                       raw_sha256='correction-body', accepted_at_utc='2026-11-25T09:30:00Z')
    legacy = dict(complete=True, reason=None, batches=[dict(capture_id=old_version['capture_id'],
                                                          accepted_at_utc=old_version['accepted_at_utc'])],
                  versions={'match-1': old_version})
    monkeypatch.setattr(completion, '_accepted', lambda path: (history, '2026-11-25T09:00:00Z'))
    monkeypatch.setattr(completion, '_history_scopes', lambda cycle, document: (scope, gap))

    def packets(cycle, *, scopes):
        assert scopes == (scope, gap)
        return selected, rows, {}

    monkeypatch.setattr(completion, '_odds_packets', packets)
    monkeypatch.setattr(completion, 'read_completion_ledger', lambda *args: copy.deepcopy(legacy))
    monkeypatch.setattr(completion, 'bound_roster', lambda *args: (
        'old-binding', {'odds-1': old_link}, {'odds-1': rows[0]}, _utc('2026-11-18T00:00:00Z')))
    review_requests = []

    def absent_review(*args):
        review_requests.append(args[-1])
        raise FileNotFoundError()

    monkeypatch.setattr(completion, '_packet', absent_review)
    return dict(links=links, rows=rows, legacy=legacy, old_link=old_link, selected=selected,
                scope=scope, review_requests=review_requests)


def read_current():
    return completion.read_collected_completion_ledger(
        'synthetic-cycle', _utc('2026-11-25T10:00:00Z'),
        legacy_ledger='ledger', legacy_bindings='bindings', legacy_completion='completion')


def test_expanded_roster_merges_only_bound_legacy_corrections(expanded_collection):
    state = expanded_collection
    result = read_current()
    assert result['complete'] and result['reason'] is None
    assert set(result['versions']) == {'match-1', 'match-2'}
    corrected = result['versions']['match-1']
    assert corrected['capture_id'] == 'old-roster-later-correction'
    assert corrected['trueEndTime'] == '2026-11-01T17:00:15Z'
    assert corrected['prior_score_version_sha256'] == 'old-score-1'
    assert corrected['score_version_sha256'] == 'new-score-1'
    assert result['versions']['match-2']['capture_id'] == state['selected']['capture_id']
    assert result['versions']['match-2']['trueEndTime'] == state['rows'][1]['trueEndTime']
    assert result['source_comparison']['accepted_ledger_matches'] == 1
    assert result['source_comparison']['bound_capture']['roster_count'] == 2
    assert state['review_requests'] == [{key: value for key, value in state['scope'].items() if key != 'statusId'}]


@pytest.mark.parametrize('field,value', [
    ('provider_match_id', 999), ('completion_fixture_id', 'other-odds'), ('match_id', 'removed-match'),
])
def test_expanded_roster_rejects_changed_or_removed_legacy_identity(expanded_collection, field, value):
    expanded_collection['old_link'][field] = value
    with pytest.raises(SourceArchiveError, match='COMPLETION_LEDGER_ROSTER_MISMATCH'):
        read_current()


def test_new_baseline_does_not_hide_unresolved_legacy_revision(expanded_collection):
    expanded_collection['legacy'].update(complete=False, reason='COMPLETION_BATCH_FIXTURE_UNRESOLVED')
    result = read_current()
    assert result['complete'] is False
    assert result['reason'] == 'COMPLETION_BATCH_FIXTURE_UNRESOLVED'


def test_dynamic_review_requires_the_exact_fixture_scope(expanded_collection):
    state = expanded_collection
    scope = {key: value for key, value in state['scope'].items() if key != 'statusId'}
    raw = json.dumps(state['rows']).encode()
    receipt = dict(capture_id='review', endpoint=completion_ledger.BULK, parameters=scope, http_status=200,
                   raw_sha256=completion_ledger.hashlib.sha256(raw).hexdigest(),
                   request_started_at_utc='2026-11-25T09:40:00Z', received_at_utc='2026-11-25T09:41:00Z')
    links = {link['completion_fixture_id']: link for link in state['links']}
    original = {row['fixtureId']: row for row in state['rows']}
    result = completion_ledger.materialize(((receipt, raw),), links, original, scope=scope)
    assert set(result) == {'match-1', 'match-2'}
    with pytest.raises(SourceArchiveError, match='COMPLETION_LEDGER_REQUEST_INVALID'):
        completion_ledger.materialize(((receipt, raw),), links, original)
    with pytest.raises(SourceArchiveError, match='COMPLETION_LEDGER_REQUEST_INVALID'):
        completion_ledger.materialize(((receipt, raw),), links, original,
                                      scope=dict(scope, to='2026-11-21T00:00:00Z'))
