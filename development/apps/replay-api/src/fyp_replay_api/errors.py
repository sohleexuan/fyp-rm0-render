"""Safe fixed public errors; no exception text or resource paths."""
from .schemas import ErrorDetail, ErrorResponse

MESSAGES = {
    "NOT_FOUND": "The selected synthetic catalog item is unavailable.",
    "INVALID_SCOPE": "The selected item does not belong to this fixture or catalog.",
    "CATALOG_CHANGED": "The catalog selection is stale. Refresh the catalog.",
    "INVALID_QUERY": "One or more query fields are invalid.",
    "INVALID_RETAINED_EVIDENCE": "Saved display content is invalid or unavailable.",
    "SERVICE_FAILURE": "The display service could not complete this request.",
    "METHOD_NOT_ALLOWED": "This display operation supports GET requests only.",
    "REQUEST_REJECTED": "The display request could not be accepted.",
    "DATABASE_UNAVAILABLE": "The display database is temporarily unavailable.",
    "CATALOG_UNAVAILABLE": "No synthetic catalog is active.",
}


class ApiError(Exception):
    def __init__(self, code: str, status: int, *, field: str | None = None, retryable: bool = False):
        self.code = code
        self.status = status
        self.field = field
        self.retryable = retryable
        super().__init__(code)


def public_error(error: ApiError, request_id: str) -> ErrorResponse:
    return ErrorResponse(error=ErrorDetail(
        code=error.code, message=MESSAGES.get(error.code, MESSAGES["SERVICE_FAILURE"]),
        component_id=None, request_id=request_id, retryable=error.retryable,
        details={"field": error.field} if error.field else {},
    ))
