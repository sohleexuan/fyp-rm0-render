"""Inspect four source authentication cases from the production page over loopback."""
import argparse
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import sys

from replay_freshness_cycle_page import browse_checks, sha_file
import replay_model_preparation as replay


def run(fixture, cases, retained_files, dist, playwright, output):
    assert set(cases) == {'trusted', 'missing', 'swapped', 'late'} and not output.exists()
    retained = {Path(p): sha_file(Path(p)) for p in retained_files}
    apps, readers, listings = {}, {}, {}
    network = replay.NetworkAudit()
    sys.addaudithook(network)
    start = datetime.now(timezone.utc)
    for name, case in cases.items():
        cutoff = case['cutoff']
        assert cutoff <= start < fixture.kickoff_at_utc
        app = replay.create_app(strict_history_source=case['source'], strict_input_cutoff_utc=cutoff)
        listings[name] = app.state.upcoming_service
        assert listings[name].provider.local_reads == 1
        service = app.state.preparation_service
        readers[name] = service.evidence_reader = replay.RecordingReader(service.evidence_reader)
        apps[name] = app
    receipt, spies = browse_checks(apps, dist, playwright, 'source_authentication')
    finish = datetime.now(timezone.utc)
    assert len(receipt['cases']) == len(cases) and finish < fixture.kickoff_at_utc
    assert all(s.provider.local_reads == 1 for s in listings.values())
    assert network.external_attempts == network.oddspapi_requests == 0
    assert all(sha_file(p) == digest for p, digest in retained.items())
    bodies = {}
    for name, result in receipt['cases'].items():
        body = bodies[name] = result.pop('body')
        snapshot = readers[name].evidence.declaration
        assert snapshot.snapshot.information_cutoff_utc == cases[name]['cutoff']
        assert start <= replay.utc(body['checked_at_utc']) <= finish
        result.update(information_cutoff_utc=cases[name]['cutoff'].isoformat(), checked_at_utc=body['checked_at_utc'],
                      feature_snapshot_sha256=snapshot.feature_snapshot_sha256,
                      full_response_file=name+'.json', response_file_sha256=hashlib.sha256(replay.encoded(body)).hexdigest())
    # Only the proof holdings differ across a same-cutoff replay.
    for name in ('missing', 'swapped', 'late'):
        if cases[name]['cutoff'] == cases['trusted']['cutoff']:
            assert receipt['cases'][name]['feature_snapshot_sha256'] == receipt['cases']['trusted']['feature_snapshot_sha256']
            for check in ('freshness', 'model', 'snapshot'):
                assert bodies[name]['checks'][check] == bodies['trusted']['checks'][check]
    receipt.update(provider_match_id=fixture.provider_match_id, started_at_utc=start.isoformat(), completed_at_utc=finish.isoformat(),
                   local_schedule_cache_loads={name:s.provider.local_reads for name,s in listings.items()},
                   external_server_requests=network.external_attempts, oddspapi_requests=network.oddspapi_requests,
                   model_inference_calls=sum(s.call_count for s in spies[:2]), model_deserializations=spies[2].call_count,
                   retained_files_checked={str(p):digest for p,digest in retained.items()},
                   built_assets={str(p.relative_to(dist)):sha_file(p) for p in dist.rglob('*') if p.is_file()})
    output.mkdir(parents=True, exist_ok=False)
    for name, body in bodies.items():
        replay.persist(output/(name+'.json'), replay.encoded(body))
    replay.persist(output/'receipt.json', replay.encoded(receipt))
    return receipt


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('cycle', 'dist', 'playwright', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    from source_authentication_cases import build_cases
    fixture, cases, retained = build_cases(args.cycle.resolve())
    run(fixture, cases, retained, args.dist.resolve(), args.playwright.resolve(), args.output.resolve())
    print(args.output/'receipt.json')
