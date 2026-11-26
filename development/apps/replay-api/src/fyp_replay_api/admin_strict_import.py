"""Administrator access to the current signed season collection."""
import re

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
    service = _service(request)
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
    try:
        return await run_in_threadpool(service.import_archive, bytes(payload))
    except SourceArchiveError as error:
        code = error.code
        if not isinstance(code, str) or re.fullmatch(r'[A-Z][A-Z0-9_]{0,79}', code) is None:
            code = 'STRICT_COLLECTION_IMPORT_FAILED'
        return JSONResponse({'error': code}, status_code=409)
