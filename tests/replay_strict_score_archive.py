"""Replay the retained November 13 score archive through preparation, offline."""
import argparse
from datetime import datetime, timedelta, timezone
from ipaddress import ip_address
import json
from pathlib import Path
import sys

from fastapi.testclient import TestClient


ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'development/apps/replay-api/src'), str(ROOT / 'fyp/src')]

from fyp_replay_api.strict_score_archive import ArchivedScoreSource
from fyp_replay_api.upcoming import UpcomingFixture, UpcomingResponse
from fyp_replay_api.upcoming_main import create_app


class RetainedSchedule:
    def __init__(self, fixture, checked_at):
        self.fixture = fixture
        self.checked_at = checked_at

    def clock(self):
        return self.checked_at

    def cached_fixtures(self):
        listed_at = self.fixture.condition_checks.checked_at_utc
        return UpcomingResponse(state='available', issue=None, retrieved_at_utc=listed_at,
            checked_at_utc=listed_at, next_refresh_at_utc=listed_at + timedelta(minutes=5),
            window_start_date=listed_at.date(), window_end_date_exclusive=listed_at.date() + timedelta(days=14),
            cached=True, warnings=[], items=[self.fixture])


def offline_guard(event, args):
    if event == 'socket.connect':
        address = args[1]
        host = address[0] if isinstance(address, tuple) else None
    elif event == 'socket.getaddrinfo':
        host = args[0]
    else:
        return
    # The Windows asyncio event loop can use a numeric loopback socket pair.
    try:
        if ip_address(host).is_loopback:
            return
    except ValueError:
        pass
    raise RuntimeError('OFFLINE_SCORE_REPLAY_NETWORK_BLOCKED')


def as_utc(value):
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError('ARCHIVE_TIMESTAMP_LACKS_TIMEZONE')
    return parsed.astimezone(timezone.utc)


def replay(directory):
    acceptance = json.loads((directory / 'acceptance.json').read_bytes())
    cutoff = json.loads((directory / 'cutoff.json').read_bytes())
    fixture = UpcomingFixture.model_validate_json(json.dumps(acceptance['fixture']))
    assert fixture.provider_match_id == 560643, 'Unexpected fixture in the retained archive'
    checked_at = as_utc(cutoff['checked_at_utc'])
    app = create_app(RetainedSchedule(fixture, checked_at), strict_history_source=ArchivedScoreSource(directory))
    with TestClient(app) as client:
        response = client.get(f'/api/v1/upcoming-fixtures/{fixture.provider_match_id}/preparation')
    assert response.status_code == 200, 'Preparation did not return HTTP 200'
    body = response.json()
    archive = body['score_archive']
    assert body['status'] == 'blocked'
    assert body['checks']['snapshot'] == {'status': 'blocked', 'reason_code': 'STRICT_ARCHIVE_FACTS_MISSING'}
    assert body['snapshot_checks_passed'] is False
    assert body['predictions_available'] is False
    assert as_utc(body['checked_at_utc']) == checked_at
    assert archive['capture_count'] == 2
    assert archive['matches_verified'] == 100
    assert archive['missing_actual_full_time_utc'] == 100
    assert archive['independent_coverage_verified'] is False
    assert as_utc(archive['cutoff_utc']) == as_utc(cutoff['input_cutoff_utc'])
    return {'provider_match_id': fixture.provider_match_id, 'http_status': response.status_code,
        'status': body['status'], 'snapshot_reason': body['checks']['snapshot']['reason_code'],
        'snapshot_checks_passed': body['snapshot_checks_passed'],
        'predictions_available': body['predictions_available'], 'checked_at_utc': body['checked_at_utc'],
        'score_archive': {name: archive[name] for name in ('capture_count', 'matches_verified',
            'missing_actual_full_time_utc', 'independent_coverage_verified', 'cutoff_utc')}}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path, help='Path to the retained provider-observed acceptance directory')
    args = parser.parse_args()
    sys.addaudithook(offline_guard)
    print(json.dumps(replay(args.archive), indent=2))
