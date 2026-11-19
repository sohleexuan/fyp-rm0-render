"""Opt-in checks against a disposable copy of the November 13 score archive."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import sqlite3

import pytest

from fyp_replay_api.source_archive import SourceArchiveError
from fyp_replay_api.strict_score_archive import ArchivedScoreEvidence, ArchivedScoreSource
from fyp_replay_api.upcoming import UpcomingFixture


@pytest.fixture
def score_archive(tmp_path):
    configured_path = os.environ.get('FYP_TEST_SCORE_ARCHIVE')
    if not configured_path:
        pytest.skip('Set FYP_TEST_SCORE_ARCHIVE to the November 13 score archive directory')
    archive = Path(configured_path).resolve()
    if not (archive / 'archive.sqlite').is_file():
        pytest.fail('FYP_TEST_SCORE_ARCHIVE must contain archive.sqlite')
    copy = tmp_path / 'score-archive'
    shutil.copytree(archive, copy)
    return copy


def read_json(path):
    return json.loads(path.read_bytes())


def write_json(path, value):
    path.write_text(json.dumps(value), encoding='utf-8')


@pytest.fixture
def archived_fixture(score_archive):
    acceptance = read_json(score_archive / 'acceptance.json')
    return UpcomingFixture.model_validate_json(json.dumps(acceptance['fixture']))


def test_reads_cutoff_bound_scores_without_changing_the_archive(score_archive, archived_fixture):
    originals = {path: path.read_bytes() for path in score_archive.rglob('*') if path.is_file()}

    result = ArchivedScoreSource(score_archive)(archived_fixture)

    assert isinstance(result, ArchivedScoreEvidence)
    assert archived_fixture.provider_match_id == 560643
    assert result.cutoff_utc == datetime(2026, 11, 13, 15, 37, 43, 166802, tzinfo=timezone.utc)
    assert result.capture_count == 2
    assert len(result.matches) == 100
    assert {path: path.read_bytes() for path in score_archive.rglob('*') if path.is_file()} == originals


@pytest.mark.parametrize(('field', 'replacement'), [
    ('provider_match_id', 560643),
    ('provider_version_sha256', '0' * 64),
    ('provider_capture_id', 'after-cutoff-provider'),
    ('csv_version_sha256', '0' * 64),
])
def test_rejects_tampered_selected_version(score_archive, archived_fixture, field, replacement):
    path = score_archive / 'selected-versions.json'
    rows = read_json(path)
    assert rows[0][field] != replacement
    rows[0][field] = replacement
    write_json(path, rows)

    with pytest.raises(SourceArchiveError):
        ArchivedScoreSource(score_archive)(archived_fixture)


def test_rejects_tampered_database_version(score_archive, archived_fixture):
    selected = read_json(score_archive / 'selected-versions.json')[0]
    with closing(sqlite3.connect(score_archive / 'archive.sqlite')) as connection, connection:
        update = connection.execute(
            'UPDATE versions SET payload_json = ? WHERE capture_id = ? AND source_match_id = ?',
            ('{}', selected['provider_capture_id'], str(selected['provider_match_id'])),
        )
        assert update.rowcount == 1

    with pytest.raises(SourceArchiveError):
        ArchivedScoreSource(score_archive)(archived_fixture)


def test_rejects_cutoff_before_selected_observations(score_archive, archived_fixture):
    path = score_archive / 'cutoff.json'
    times = read_json(path)
    original_cutoff = datetime.fromisoformat(times['input_cutoff_utc'])
    times['input_cutoff_utc'] = (original_cutoff - timedelta(seconds=2)).isoformat()
    write_json(path, times)

    with pytest.raises(SourceArchiveError):
        ArchivedScoreSource(score_archive)(archived_fixture)


def test_never_supplies_evidence_for_another_fixture(score_archive, archived_fixture):
    other_fixture = archived_fixture.model_copy(update={'provider_match_id': 560644})

    assert ArchivedScoreSource(score_archive)(other_fixture) is None


def test_rejects_changed_fixture_identity_for_the_archived_provider_id(score_archive, archived_fixture):
    later = archived_fixture.kickoff_at_utc + timedelta(days=1)
    rescheduled = archived_fixture.model_copy(update={'kickoff_at_utc': later})

    with pytest.raises(SourceArchiveError):
        ArchivedScoreSource(score_archive)(rescheduled)
