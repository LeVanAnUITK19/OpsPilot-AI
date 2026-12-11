from collections.abc import Mapping

from fastapi import Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError


class ErrorDetail(BaseModel):
    code: str
    message: str
    request_id: str


class Error(BaseModel):
    error: ErrorDetail


class ApiError(Exception):
    def __init__(
        self, status: int, code: str, message: str, headers: Mapping[str, str] | None = None
    ) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.headers = headers


def error_response(request: Request, error: ApiError) -> JSONResponse:
    body = Error(
        error=ErrorDetail(
            code=error.code, message=error.message, request_id=request.state.request_id
        )
    )
    return JSONResponse(body.model_dump(), status_code=error.status, headers=error.headers)


def not_found() -> ApiError:
    return ApiError(404, "NOT_FOUND", "The requested resource was not found.")


def forbidden() -> ApiError:
    return ApiError(403, "FORBIDDEN", "You do not have permission for this operation.")


def check_unique(error: IntegrityError, message: str) -> None:
    if getattr(error.orig, "sqlstate", None) == "23505":
        raise ApiError(409, "INVALID_STATE", message) from error
