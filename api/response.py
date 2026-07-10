from typing import Generic, Optional, TypeVar

from fastapi import status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel

DataT = TypeVar("DataT")


class SuccessResponse(BaseModel, Generic[DataT]):
    """Documents the JSON envelope every success_response() call actually returns.

    Set as a route's response_model purely for accurate OpenAPI docs — success_response()
    returns a JSONResponse directly, so FastAPI won't validate against this at runtime.
    """

    success: bool = True
    status_code: int
    message: str
    data: DataT


class ErrorResponse(BaseModel):
    """Shape of every error body produced by api/v1/middlewares/errors.py's _error_response()."""

    success: bool = False
    status_code: int
    message: str


class ValidationErrorDetail(BaseModel):
    field: str
    message: str
    type: str


class ValidationErrorResponse(ErrorResponse):
    """Shape returned for 422s specifically — _error_response() with an `errors` list."""

    status_code: int = 422
    errors: list[ValidationErrorDetail]


def success_response(
    message: str, status_code: int = status.HTTP_200_OK, data: Optional[dict] = None
) -> JSONResponse:
    response: dict = {
        "success": True,
        "status_code": status_code,
        "message": message,
        "data": data,
    }
    return JSONResponse(status_code=status_code, content=jsonable_encoder(response))
