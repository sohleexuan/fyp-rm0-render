"""Keep schedule exports bounded to one decoded snapshot or capture at a time."""
import base64
import json
import hashlib
import ijson
import zlib

from .source_archive import MAX_RAW_BYTES, SourceArchiveError, _canonical, _require

PACKED_VERSION = 'accepted-schedule-export-receipt-v2'
# A cache entry includes a decoded schedule and base64 representations of two sources.
MAX_DOCUMENT = 8 * MAX_RAW_BYTES
LEGACY_STREAM_THRESHOLD = 16 * 1024 * 1024


def pack_document(value):
    raw = _canonical(value)
    if len(raw) > MAX_DOCUMENT:
        raise SourceArchiveError('FRESHNESS_EXPORT_DOCUMENT_TOO_LARGE')
    return base64.b64encode(zlib.compress(raw, level=1)).decode('ascii')


def unpack_document(value):
    try:
        decoder = zlib.decompressobj()
        raw = decoder.decompress(base64.b64decode(value, validate=True), MAX_DOCUMENT + 1)
        if len(raw) > MAX_DOCUMENT or not decoder.eof or decoder.unused_data:
            raise ValueError
        return json.loads(raw)
    except (TypeError, ValueError, zlib.error) as error:
        raise SourceArchiveError('FRESHNESS_EXPORT_DOCUMENT_INVALID') from error

def read_export(path, receipt):
    """Authenticate the retained bytes before converting large legacy exports in memory."""
    packed = receipt['schema_version'] == PACKED_VERSION
    with path.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        _require(digest == receipt['export_sha256'], 'FRESHNESS_EXPORT_RECEIPT_INVALID')
        stream.seek(0)
        if packed:
            return json.load(stream), True
        _require(receipt['schema_version'] == 'accepted-schedule-export-receipt-v1',
                 'FRESHNESS_EXPORT_RECEIPT_INVALID')
        if path.stat().st_size <= LEGACY_STREAM_THRESHOLD:
            return json.load(stream), False
        try:
            return _stream_legacy(stream), True
        except ijson.JSONError as error:
            raise SourceArchiveError('FRESHNESS_EXPORT_RECEIPT_INVALID') from error


def _stream_legacy(stream):
    ledger = {}
    containers = {}
    for key, event, value in ijson.parse(stream, use_float=True):
        if key in ('season_id', 'complete_through_utc') and event in ('number', 'string'):
            ledger[key] = value
        if key in ('snapshots', 'captures') and event.startswith('start_'):
            containers[key] = event
    _require(containers == {'snapshots': 'start_array', 'captures': 'start_map'}
             and ledger.keys() == {'season_id', 'complete_through_utc'}, 'FRESHNESS_EXPORT_RECEIPT_INVALID')
    stream.seek(0)
    ledger['captures'] = {}
    for cid, cap in ijson.kvitems(stream, 'captures', use_float=True):
        cap['document'] = pack_document(cap['document'])
        ledger['captures'][cid] = cap
    stream.seek(0)
    ledger['snapshots'] = []
    for row in ijson.items(stream, 'snapshots.item', use_float=True):
        row['entry'] = pack_document(row['entry'])
        ledger['snapshots'].append(row)
    return ledger
