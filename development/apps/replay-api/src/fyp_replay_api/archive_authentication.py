"""Trace a strict snapshot back to the retained HTTP captures used to build it."""
from dataclasses import asdict, dataclass
from urllib.parse import parse_qsl, urlsplit

from epl_prediction.features import build_feature_snapshot
from epl_prediction.serialization import content_sha256

from .completed_score_archive import COMPLETION_FILTERS, GAP_FILTERS, read_committed_artifact, read_odds_capture
from .source_archive import API_SOURCE, CSV_SOURCE, _digest, _require, _utc
from .strict_score_archive import INITIAL_API, INITIAL_CSV


@dataclass(frozen=True)
class ExpectedCapture:
    source: str
    role: str
    capture_id: str
    endpoint: str
    parameters: tuple[tuple[str, str], ...]
    http_status: int
    raw_sha256: str
    request_started_at_utc: str
    response_received_at_utc: str
    ingested_at_utc: str

    def as_dict(self):
        return dict(asdict(self), parameters=dict(self.parameters))


@dataclass(frozen=True)
class CaptureInventory:
    snapshot_sha256: str
    captures: tuple[ExpectedCapture, ...]


def _expected(source, role, receipt):
    url = urlsplit(receipt['endpoint'])
    # The source-specific archive readers validated the exact public endpoint and filters.
    parameters = (parse_qsl(url.query, strict_parsing=True) if url.query else
                  receipt.get('request_parameters', receipt.get('parameters', {})).items())
    return ExpectedCapture(
        source, role, receipt['capture_id'], url._replace(query='').geturl(),
        tuple(sorted((key, str(value)) for key, value in parameters)), receipt['http_status'],
        receipt['raw_sha256'], receipt['request_started_at_utc'], receipt['response_received_at_utc'],
        receipt['ingested_at_utc'],
    )


def trace_snapshot_captures(source, fixture, snapshot):
    """Verify every selected revision, then resolve its capture identities in the offline archives."""
    original = source(fixture)
    _require(original is not None, 'AUTH_SNAPSHOT_BINDING_MISMATCH')
    cutoff = snapshot.information_cutoff_utc
    rebuilt = build_feature_snapshot(original.fixture, original.history, as_of_utc=cutoff)
    digest = content_sha256(snapshot)
    _require(content_sha256(rebuilt) == digest, 'AUTH_SNAPSHOT_BINDING_MISMATCH')

    scores = source.scores(fixture)
    receipts, _ = source.scores._read_captures(scores.cutoff_utc, fixture.season_start_date.year)
    api, csv = receipts[INITIAL_API], receipts[INITIAL_CSV]
    bindings, _ = read_committed_artifact(source.directory, 'bindings')
    coverage, _ = read_committed_artifact(source.directory, 'coverage')
    completion, _ = read_odds_capture(source.completion_directory, COMPLETION_FILTERS)
    gap, _ = read_odds_capture(source.directory / 'gap', GAP_FILTERS, empty=True)
    return bound_inventory(fixture, snapshot, scores, bindings, coverage, api, csv, completion, gap)


def bound_inventory(fixture, snapshot, scores, bindings, coverage, api, csv, completion, gap):
    # The fixture uses its HTTP capture ID directly. Joined scores/shots use the
    # digest of a per-match binding. The coverage reference includes the gap query.
    selected = {(ref.group, ref.entity_id): ref.receipt_id for ref in snapshot.selected_revisions}
    expected = {
        ('fixture', snapshot.fixture_id): api['capture_id'],
        ('coverage', fixture.season_label + '/' + snapshot.history_date_exclusive.isoformat()):
            'coverage-' + coverage['content_sha256'],
    }
    links = {link['match_id']: link for link in bindings['matches']}
    for score in scores.matches:
        link = links[score.match_id]
        _require(score.provider_capture_id == api['capture_id'] and score.csv_capture_id == csv['capture_id']
                 and score.provider_version_sha256 == link['score_version_sha256']
                 and score.csv_version_sha256 == link['csv_version_sha256'], 'AUTH_SCORE_BINDING_MISMATCH')
        joined_id = 'bound-result-' + _digest(link)
        expected['result', score.match_id] = joined_id
        if score.csv_position is not None:
            expected['shots', score.match_id] = joined_id
    _require(selected == expected and len(selected) == len(snapshot.selected_revisions)
             and bindings['completion_capture_id'] == completion['capture_id']
             and bindings['completion_raw_sha256'] == completion['raw_sha256']
             and coverage['binding_sha256'] == bindings['content_sha256']
             and coverage['football_data_capture_id'] == api['capture_id']
             and coverage['football_data_raw_sha256'] == api['raw_sha256']
             and coverage['gap_capture_id'] == gap['capture_id'] and coverage['gap_raw_sha256'] == gap['raw_sha256'],
             'AUTH_SNAPSHOT_BINDING_MISMATCH')

    captures = (
        _expected(API_SOURCE, 'season_fixtures', api),
        _expected(CSV_SOURCE, 'season_results_csv', csv),
        _expected('oddspapi', 'historical_completions', completion),
        _expected('oddspapi', 'coverage_gap', gap),
    )
    _require(all(_utc(c.ingested_at_utc) <= snapshot.information_cutoff_utc for c in captures),
             'AUTH_CAPTURE_AFTER_CUTOFF')
    return CaptureInventory(content_sha256(snapshot), captures)
