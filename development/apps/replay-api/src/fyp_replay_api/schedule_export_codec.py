"""Keep schedule exports bounded to one decoded snapshot or capture at a time."""
import base64
import json
import zlib

from .source_archive import MAX_RAW_BYTES, SourceArchiveError, _canonical

PACKED_VERSION = 'accepted-schedule-export-receipt-v2'
# A cache entry includes a decoded schedule and base64 representations of two sources.
MAX_DOCUMENT = 8 * MAX_RAW_BYTES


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
