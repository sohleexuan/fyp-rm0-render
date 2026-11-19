"""Background-only OddsPapi batch ingestion. No page or preparation module imports this command."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import build_opener, HTTPRedirectHandler, Request
from uuid import uuid4

from .completed_score_archive import read_odds_capture
from .completion_ledger import BULK, DETAIL, SCOPE, append_batch, bound_roster, capture_rows
from .source_archive import SourceArchiveError, _require


def _local_key():
    key = os.environ.get('ODDSPAPI_API_KEY')
    if not key and os.name == 'nt':
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment') as environment:
            key = winreg.QueryValueEx(environment, 'ODDSPAPI_API_KEY')[0]
    _require(isinstance(key, str) and key, 'LOCAL_API_KEY_MISSING')
    return key


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise SourceArchiveError('UNEXPECTED_API_REDIRECT')


def fetch(endpoint, parameters):
    key = _local_key()
    request = Request(endpoint + '?' + urlencode(dict(parameters, apiKey=key)),
                      headers={'Accept': 'application/json'})
    started = datetime.now(timezone.utc)
    try:
        response = build_opener(NoRedirect).open(request, timeout=60)
    except HTTPError as error:
        if error.code != 404:
            error.close()
            raise SourceArchiveError('ODDSPAPI_HTTP_' + str(error.code)) from None
        response = error
    except URLError:
        raise SourceArchiveError('ODDSPAPI_TRANSPORT_ERROR') from None
    with response:
        raw = response.read()
        received = datetime.now(timezone.utc)
        _require(key.encode() not in raw, 'ODDSPAPI_RESPONSE_CONTAINS_CREDENTIAL')
        return dict(endpoint=endpoint, parameters=parameters, capture_id=str(uuid4()),
                    http_status=response.status, raw_sha256=hashlib.sha256(raw).hexdigest(),
                    request_started_at_utc=started.isoformat(), received_at_utc=received.isoformat()), raw


def ingest(path, bindings, original, bulk_archive=None, collect_missing=False):
    _, links, _, _ = bound_roster(bindings, original)
    if bulk_archive is None:
        captures = [fetch(BULK, SCOPE)]
    else:
        directory = Path(bulk_archive).resolve()
        receipt, _ = read_odds_capture(directory, SCOPE)
        captures = [(dict(endpoint=BULK, parameters=SCOPE, capture_id=receipt['capture_id'],
                          http_status=receipt['http_status'], raw_sha256=receipt['raw_sha256'],
                          request_started_at_utc=receipt['request_started_at_utc'],
                          received_at_utc=receipt['response_received_at_utc'],
                          bulk_archive_ingested_at_utc=receipt['ingested_at_utc']),
                     (directory / 'response.json').read_bytes())]
    missing = links.keys() - capture_rows(*captures[0]).keys()
    _require(not missing or bulk_archive is None or collect_missing, 'COMPLETION_LEDGER_ID_LOOKUP_REQUIRED')
    for fixture_id in sorted(missing):
        captures.append(fetch(DETAIL, {'fixtureId': fixture_id}))
    return append_batch(path, bindings, original, captures)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('ledger', type=Path)
    parser.add_argument('bindings', type=Path)
    parser.add_argument('original', type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--bulk-archive', type=Path, help='Verify and import an existing bulk capture')
    mode.add_argument('--collect', action='store_true', help='Run a new network batch')
    parser.add_argument('--collect-missing', action='store_true', help='Resolve missing archived IDs by network')
    args = parser.parse_args()
    try:
        print(json.dumps(ingest(args.ledger, args.bindings, args.original,
                                args.bulk_archive, args.collect_missing)))
    except SourceArchiveError as error:
        parser.exit(1, error.code + '\n')
