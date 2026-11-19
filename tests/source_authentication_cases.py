"""Open the four local proof holdings for the same accepted strict snapshot."""
from datetime import datetime, timezone
from functools import partial
import json
import os
from pathlib import Path

from fyp_replay_api.collected_history import CollectedHistorySource
from fyp_replay_api.transport_proof import TransportVerifier, load_proof, read_capture
from fyp_replay_api.upcoming import UpcomingFixture, check_match_conditions, load_aliases, project


def build_cases(cycle):
    cycle = Path(cycle)
    root = Path(os.environ['LOCALAPPDATA']) / 'FYP/strict-source-collector/v1'
    public_key = root / 'observer-public.pem'
    verifier = TransportVerifier(public_key)
    clock = json.loads((cycle/'cutoff.json').read_bytes())
    cutoff = datetime.fromisoformat(clock['information_cutoff_utc'])
    latest = cycle.parent/'strict-freshness-cycle-560643-20261118-01'
    settings = dict(verifier=verifier, accepted_schedules=latest/'accepted-schedules.json',
                    freshness_policy=latest/'policy')
    late = cycle/'faults/late/coverage_gap-proof.json'

    def get_proof(case, role):
        if case == 'missing' and role == 'coverage_gap':
            return None
        if case == 'late' and role == 'coverage_gap':
            return json.loads(late.read_bytes())
        if case == 'swapped' and role == 'historical_completions':
            return load_proof(cycle, 'completion_review')
        return load_proof(cycle, role)

    expected, body = read_capture(cycle, 'historical_completions')
    substituted, second_body = read_capture(cycle, 'completion_review')
    assert expected['capture_id'] != substituted['capture_id']
    assert expected['raw_sha256'] == substituted['raw_sha256'] and second_body == body
    assert expected['parameters'] != substituted['parameters']
    cases = {}
    for case in ('trusted', 'missing', 'swapped', 'late'):
        if case == 'trusted':
            source = CollectedHistorySource(cycle, accepted_schedules=settings['accepted_schedules'],
                                            freshness_policy=settings['freshness_policy'])
        else:
            source = CollectedHistorySource(cycle, proof_loader=partial(get_proof, case), **settings)
        cases[case] = dict(source=source, cutoff=cutoff, listing_payload=source.season_payload())
    items, _ = project(cases['trusted']['listing_payload'], load_aliases())
    fixture, = (item for item in items if item.provider_match_id == 560643)
    now = datetime.now(timezone.utc)
    assert cutoff <= now < fixture.kickoff_at_utc
    fixture = UpcomingFixture(**fixture.model_dump(), condition_checks=check_match_conditions(fixture, now))
    files = [cycle/'history.sqlite', cycle/'captures.sqlite', cycle/'cutoff.json', public_key, late]
    files.extend(p for p in (cycle/'captures').rglob('*') if p.is_file())
    return fixture, cases, files
