"""Authenticate two retained acquisitions, persist their update, and recover on an empty host."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import BytesIO
import os
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from fyp_replay_api.source_archive import SourceArchiveError, _utc
from fyp_replay_api.strict_release_config import load_strict_source
from fyp_replay_api.strict_season_archive import FILES, SeasonArchiveSchedule, StrictSeasonArchives, _hash


REPOSITORY = Path(__file__).resolve().parents[1]


@pytest.fixture(scope='module')
def releases():
    evidence = REPOSITORY.parents[1] / 'reports/strict-third-render-release-20261125-01'
    manifest = Path(os.environ.get('FYP_TEST_STRICT_SEASON_BUNDLE', evidence / 'unpacked/strict-forecast.json'))
    key = Path(os.environ.get('FYP_STRICT_FORECAST_COLLECTOR_PUBLIC_KEY_FILE',
                              manifest.parents[1] / 'rollback-strict-source-collector-public.pem'))
    ca = Path(os.environ.get('FYP_STRICT_FORECAST_CA_BUNDLE_FILE', REPOSITORY / 'cloud_src/ca-bundle.pem'))
    if not all(p.is_file() for p in (manifest, key, ca)):
        pytest.skip('Provide the retained strict season release and its matching verifier key')
    full = load_strict_source(manifest, public_key=str(key.resolve()), ca_bundle=str(ca.resolve()))
    ordered = sorted(full.selections.values(), key=lambda s: s.source.season_capture()[1])
    old, new = ordered[0], ordered[-1]
    assert old.source.cycle != new.source.cycle
    return SimpleNamespace(selections={1: old}), full, old.source.cycle, new.source.cycle


def pack(cycle, tamper=None):
    stream = BytesIO()
    with ZipFile(stream, 'w', ZIP_DEFLATED) as archive:
        for member in FILES:
            raw = (cycle/member).read_bytes()
            archive.writestr(member, raw + b'1' if member == tamper else raw)
    return stream.getvalue()


def test_real_archive_concurrent_import_and_cold_postgres_restore(releases, pg_database, tmp_path, monkeypatch):
    baseline, full, old_cycle, new_cycle = releases
    old_raw, new_raw = pack(old_cycle), pack(new_cycle)
    service = StrictSeasonArchives(baseline, pg_database, tmp_path/'warm')
    first = service.current()
    assert first.status['source'] == 'release' and len(first.completed) == 100
    # A prior deployment may already have persisted exactly its initial bundle.
    with pg_database.connect() as db:
        db.execute('''INSERT INTO fr3_preview.strict_season_archives
            (season_id,archive_sha256,package_sha256,package,observed_at,completed_matches)
            VALUES (%s,%s,%s,%s,%s,%s)''', (first.status['season_id'], first.status['archive_sha256'],
            _hash(old_raw), old_raw, first.status['observed_at_utc'], len(first.completed)))
    upgraded = StrictSeasonArchives(full, pg_database, tmp_path/'upgraded')
    assert upgraded.status()['source'] == 'release' and upgraded.status()['completed_matches'] == 110

    with ThreadPoolExecutor(max_workers=2) as tasks:
        accepted = list(tasks.map(service.import_archive, (new_raw, new_raw)))
    assert sorted(r['already_accepted'] for r in accepted) == [False, True]
    assert len({r['accepted_at_utc'] for r in accepted}) == 1
    with pytest.raises(SourceArchiveError, match='STRICT_ARCHIVE_STALE'):
        service.import_archive(old_raw)
    with pytest.raises(SourceArchiveError):
        service.import_archive(pack(new_cycle, 'captures/season_results_csv/response.raw'))
    with pg_database.connect() as db:
        assert db.execute('SELECT count(*) FROM fr3_preview.strict_season_archives').fetchone() == (2,)
        assert db.execute("""SELECT
            has_column_privilege(current_user,'fr3_preview.strict_season_archives','accepted_at','INSERT'),
            has_table_privilege(current_user,'fr3_preview.strict_season_archives','UPDATE'),
            has_table_privilege(current_user,'fr3_preview.strict_season_archives','DELETE')""").fetchone() == (False,)*3

    cold = StrictSeasonArchives(baseline, pg_database, tmp_path/'empty')
    final = cold.current()
    assert final.status['source'] == 'postgres' and final.status['archive_sha256'] == accepted[0]['archive_sha256']
    assert first.completed < final.completed and len(final.completed - first.completed) == 10
    for member in FILES:
        assert (final.cycle/member).read_bytes() == (new_cycle/member).read_bytes()
    monkeypatch.setattr(cold, '_verify', lambda *args: pytest.fail('Hot read reloaded archive bytes'))
    assert cold.status() == final.status


@pytest.mark.parametrize('relay', [False, True], ids=['same-signer', 'independent-capture-signer'])
def test_second_collector_end_to_end(releases, pg_database, tmp_path, relay):
    """Exercise upload, proof verification and cold restore with test-only keys."""
    import hashlib
    import time
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from fyp_replay_api.admin_strict_import import router, upload_statement
    from fyp_replay_api.collect_authenticated_sources import admission, signed
    from fyp_replay_api.season_collection_pool import ROLES
    from fyp_replay_api.transport_proof import canonical, load_proof

    baseline, _, _, cycle = releases
    muse = Ed25519PrivateKey.generate()
    capture_key = Ed25519PrivateKey.generate() if relay else muse
    def public(key):
        return key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    keys = dict(additional_public_key=public(muse), muse_capture_public_key=public(capture_key) if relay else None)
    service = StrictSeasonArchives(baseline, pg_database, tmp_path/'warm', **keys)
    original = pack(cycle)
    def package(roles, signer=capture_key, *, wrong_peer=False):
        data = BytesIO()
        with ZipFile(BytesIO(original)) as src, ZipFile(data, 'w', ZIP_DEFLATED) as dest:
            for name in src.namelist():
                raw = src.read(name)
                if name.endswith('/proof.json') and name.split('/')[1] in roles:
                    proof = load_proof(cycle, name.split('/')[1])
                    payload = proof['observation']['payload']
                    if wrong_peer and name.split('/')[1] == 'season_fixtures':
                        csv_peer = load_proof(cycle, 'season_results_csv')['observation']['payload']
                        payload = dict(payload, peer_chain_der_b64=csv_peer['peer_chain_der_b64'])
                    observation = signed(signer, payload)
                    raw = canonical(admission(observation, signer))
                dest.writestr(name, raw)
        return data.getvalue()

    app = FastAPI()
    app.include_router(router)
    app.state.season_archives = service
    def upload(client, raw, uploader=muse):
        stamp = str(int(time.time()))
        digest = hashlib.sha256(raw).hexdigest()
        return client.post('/api/v1/admin/strict-collections/collector', content=raw, headers={
            'Content-Type': 'application/zip', 'X-FYP-Observed-At': stamp,
            'X-FYP-Package-Sha256': digest, 'X-FYP-Collector-Signature': uploader.sign(upload_statement(stamp, digest)).hex()})

    with TestClient(app) as client:
        rejected_packages = [original, package(ROLES[:-1]), package(ROLES, wrong_peer=True)]
        if relay:
            rejected_packages.append(package(ROLES, muse))
            assert upload(client, package(ROLES), capture_key).status_code == 403
            assert service.upload_verifiers[0] == (service.base.verifier, service.base.verifier)
            with pytest.raises(ValueError, match='MUSE_CAPTURE_KEY_MUST_BE_DISTINCT'):
                StrictSeasonArchives(baseline, pg_database, tmp_path/'invalid',
                                     additional_public_key=public(muse), muse_capture_public_key=public(muse))
        for raw in rejected_packages:
            rejected = upload(client, raw)
            assert rejected.status_code == 409 and rejected.json()['error'] == 'SOURCE_CAPTURE_PROOF_UNTRUSTED'
        assert service.status()['source'] == 'release'
        raw = package(ROLES)
        accepted = upload(client, raw)
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()['source'] == 'postgres' and accepted.json()['already_accepted'] is False
        assert upload(client, raw).json()['already_accepted'] is True
    cold = StrictSeasonArchives(baseline, pg_database, tmp_path/'cold', **keys)
    restored = cold.current()
    assert restored.status['archive_sha256'] == accepted.json()['archive_sha256']
    assert cold.cycle_verifier(restored.cycle).key.public_bytes_raw() == capture_key.public_key().public_bytes_raw()


@pytest.mark.parametrize('delta', [-1, 0, 1])
def test_normal_schedule_uses_newer_observation_for_release_or_import(releases, pg_database, tmp_path, delta):
    baseline, _, _, _ = releases
    service = StrictSeasonArchives(baseline, pg_database, tmp_path)
    inventory = service.current()
    observed = _utc(inventory.status['observed_at_utc'])
    # Isolate schedule precedence from the wall-clock date on which this test is run.
    view = SimpleNamespace(state='available', retrieved_at_utc=observed + timedelta(seconds=delta))
    fallback = SimpleNamespace(clock=lambda: observed + timedelta(minutes=1), cached_fixtures=lambda query: view)
    chosen = SeasonArchiveSchedule(service, fallback).fixtures()
    if delta >= 0:
        assert chosen is view
    else:
        assert chosen.schedule_mode == 'archive' and chosen.retrieved_at_utc == observed


def test_retained_models_with_missing_csv_row(releases, tmp_path, monkeypatch):
    """Counterfactuals use in-memory CSV copies; signed provider files stay intact."""
    import csv
    import io
    from epl_prediction.features import build_feature_snapshot
    from epl_prediction.prospective_contracts import CS_FEATURES
    from fyp_replay_api import collected_history as ch
    from fyp_replay_api.model_runtime import load_diagnostic_runtime
    from fyp_replay_api.strict_score_archive import INITIAL_CSV

    full = releases[1]
    mid, selection = max(full.selections.items(), key=lambda pair: pair[1].cutoff_utc)
    source, cutoff = selection.source, selection.cutoff_utc
    fixture = next(f for f in source.offline_schedule(clock=lambda: cutoff).fixtures().items if f.provider_match_id == mid)
    original, _ = ch._accepted(source.history_directory)
    packets, bodies = ch._score_packets(source.cycle, fixture.season_start_date.year)
    config, mapping = tmp_path/'config.json', tmp_path/'mapping.json'
    config.write_bytes(ch._canonical(original['configuration']))
    mapping.write_bytes(ch._canonical(original['team_mapping']))
    evidence = []
    assemble = ch.CompletedArchiveSource.assemble_history
    def capture(*args):
        evidence.append(assemble(*args))
        return evidence[-1]
    monkeypatch.setattr(ch.CompletedArchiveSource, 'assemble_history', staticmethod(capture))
    def rebuild(raw):
        monkeypatch.setattr(ch, '_score_packets', lambda *args: (packets, {**bodies, INITIAL_CSV: raw}))
        doc = ch._make_document(source.cycle, fixture, config, mapping, eligibility_as_of=cutoff)
        ev = evidence[-1]
        return doc, build_feature_snapshot(ev.fixture, ev.history, as_of_utc=cutoff)
    complete, snapshot = rebuild(bodies[INITIAL_CSV])
    assert not complete['input_coverage']['blocked']
    runtime, _ = load_diagnostic_runtime(REPOSITORY/'fyp')
    def outputs(snap):
        result = runtime.run(snap, clock=lambda: cutoff)['tasks']
        assert all(r['status'] == 'computed' for r in result.values())
        return {task:r['output'] for task,r in result.items()}
    reference = outputs(snapshot)
    teams = {fixture.home_team.canonical_team_id, fixture.away_team.canonical_team_id}
    selected = sorted(complete['selected_versions'], key=lambda r:r['match_date'], reverse=True)
    def involves(r):
        return bool(teams & {r['home_team_id'], r['away_team_id']})
    csv_rows = list(csv.DictReader(io.StringIO(bodies[INITIAL_CSV].decode('utf-8-sig'))))
    recent_home = [r for r in selected if fixture.home_team.canonical_team_id
                   in (r['home_team_id'], r['away_team_id'])][:5]
    indirect = next(r for r in selected if not involves(r) and any(
        r['match_date'] < opponent['match_date']
        and {r['home_team_id'], r['away_team_id']} & {opponent['home_team_id'], opponent['away_team_id']}
        for opponent in recent_home))
    cases = [('independent', next(r for r in selected if not involves(r))),
             ('recent', next(r for r in selected if involves(r))), ('opponent', indirect)]
    for dependency, missing in cases:
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=csv_rows[0].keys())
        writer.writeheader()
        writer.writerows(r for position,r in enumerate(csv_rows, 2) if position != missing['csv_position'])
        doc, snap = rebuild(buffer.getvalue().encode())
        gaps = [r for r in doc['selected_versions'] if r['csv_position'] is None]
        assert len(doc['selected_versions']) == len(selected)
        assert [r['provider_match_id'] for r in gaps] == [missing['provider_match_id']]
        if dependency != 'independent':
            with pytest.raises(SourceArchiveError, match='UNVERIFIED_MODEL_INPUTS'):
                ch._require_verified_inputs(doc)
            field = 'shots_avg_5' if dependency == 'recent' else 'opponent_strength_avg_5'
            assert any(field in k for k in doc['input_coverage']['blocked'])
        else:
            ch._require_verified_inputs(doc)
            assert doc['input_coverage']['verified'] == {k:snapshot.feature_map[k] for k in CS_FEATURES}
            assert all(snap.feature_map[k] == snapshot.feature_map[k] for k in CS_FEATURES)
            assert outputs(snap) == reference
