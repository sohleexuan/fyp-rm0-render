"""Administrator access to the current signed season collection."""
import hashlib
import re
import time

from cryptography.exceptions import InvalidSignature

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from .admin_auth import require_admin, require_admin_zip
from .source_archive import SourceArchiveError


router = APIRouter(prefix='/api/v1/admin/strict-collections')
MAX_UPLOAD_BYTES = 8 * 1024 * 1024


def _service(request):
    if request.query_params:
        raise HTTPException(400, 'INVALID_REQUEST')
    service = getattr(request.app.state, 'season_archives', None)
    if service is None:
        raise HTTPException(404)
    return service


@router.get('', dependencies=[Depends(require_admin)])
def collection_status(request: Request):
    return _service(request).status()


@router.post('', dependencies=[Depends(require_admin_zip)])
async def import_collection(request: Request):
    return await _import(request, _service(request))


def upload_statement(stamp, digest):
    return f'fyp-epl-season-import-v1\n{stamp}\n{digest}'.encode('ascii')


@router.post('/collector')
async def collector_import(request: Request):
    service = _service(request)
    if request.headers.get('content-type') != 'application/zip':
        raise HTTPException(415)
    stamp = request.headers.get('x-fyp-observed-at', '')
    digest = request.headers.get('x-fyp-package-sha256', '')
    signature = request.headers.get('x-fyp-collector-signature', '')
    if (not re.fullmatch(r'[0-9]{10}', stamp) or abs(time.time() - int(stamp)) > 300
            or not re.fullmatch(r'[a-f0-9]{64}', digest) or not re.fullmatch(r'[a-f0-9]{128}', signature)):
        raise HTTPException(403)
    statement = upload_statement(stamp, digest)
    signature_bytes = bytes.fromhex(signature)
    for uploader, verifier in service.upload_verifiers:
        try:
            uploader.key.verify(signature_bytes, statement)
        except InvalidSignature:
            continue
        return await _import(request, service, digest=digest, verifier=verifier)
    raise HTTPException(403)


async def _import(request, service, digest=None, verifier=None):
    lengths = request.headers.getlist('content-length')
    if lengths:
        if len(lengths) != 1 or re.fullmatch(r'[0-9]{1,19}', lengths[0]) is None:
            raise HTTPException(400, 'INVALID_REQUEST')
        if int(lengths[0]) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, 'REQUEST_TOO_LARGE')
    payload = bytearray()
    async for chunk in request.stream():
        if len(payload) + len(chunk) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, 'REQUEST_TOO_LARGE')
        payload.extend(chunk)
    if not payload:
        raise HTTPException(400, 'INVALID_REQUEST')
    if digest is not None and hashlib.sha256(payload).hexdigest() != digest:
        raise HTTPException(400, 'INVALID_REQUEST')
    try:
        receipt = await run_in_threadpool(service.import_archive, bytes(payload), verifier=verifier)
        jobs = getattr(request.app.state, 'forecast_jobs', None)
        if jobs is not None and not receipt['already_accepted']:
            jobs.archive_accepted()
        return receipt
    except SourceArchiveError as error:
        code = error.code
        if not isinstance(code, str) or re.fullmatch(r'[A-Z][A-Z0-9_]{0,79}', code) is None:
            code = 'STRICT_COLLECTION_IMPORT_FAILED'
        return JSONResponse({'error': code}, status_code=409)
