"""Closed HTTP boundary. No model import, loader, executor or provider call."""
from fastapi import APIRouter, HTTPException, Path, Request
from fastapi.responses import JSONResponse

router = APIRouter(prefix='/api/v1/upcoming-fixtures')


@router.post('/{provider_match_id}/inference')
async def disabled_inference(request: Request, provider_match_id: int = Path(gt=0, le=9_007_199_254_740_991)):
    if request.query_params:
        raise HTTPException(400, 'INFERENCE_ACCEPTS_MATCH_ID_ONLY')
    async for chunk in request.stream():
        if chunk: raise HTTPException(400, 'INFERENCE_ACCEPTS_MATCH_ID_ONLY')
    return JSONResponse({'provider_match_id': provider_match_id, 'status': 'disabled',
        'reason': 'REAL_INFERENCE_DISABLED', 'predictions_available': False,
        'tasks': {task: {'status': 'unavailable', 'reason': 'REAL_INFERENCE_DISABLED', 'output': None}
                  for task in ('wdl', 'ou', 'goals')}}, status_code=503)
