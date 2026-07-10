from typing import Any

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi
from pydantic import BaseModel

from api.response import ErrorResponse, ValidationErrorResponse


def _component_and_defs(model: type[BaseModel]) -> tuple[dict, dict]:
    schema = model.model_json_schema(ref_template="#/components/schemas/{model}")
    defs = schema.pop("$defs", {})
    return schema, defs


def custom_openapi(app: FastAPI) -> dict[str, Any]:
    """Replaces FastAPI's default HTTPValidationError docs with the real error envelope.

    Every error response in this app is shaped by _error_response() in
    api/v1/middlewares/errors.py, not FastAPI's default validation schema — so the
    auto-generated docs need to be patched to describe what the API actually returns.
    """
    if app.openapi_schema:
        return app.openapi_schema

    schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
    )

    schemas = schema.setdefault("components", {}).setdefault("schemas", {})

    error_schema, error_defs = _component_and_defs(ErrorResponse)
    validation_schema, validation_defs = _component_and_defs(ValidationErrorResponse)
    schemas["ErrorResponse"] = error_schema
    schemas["ValidationErrorResponse"] = validation_schema
    schemas.update(error_defs)
    schemas.update(validation_defs)
    schemas.pop("HTTPValidationError", None)
    schemas.pop("ValidationError", None)

    for path_item in schema.get("paths", {}).values():
        for operation in path_item.values():
            if not isinstance(operation, dict) or "responses" not in operation:
                continue

            for status_code, response in operation["responses"].items():
                if status_code == "422":
                    ref = "#/components/schemas/ValidationErrorResponse"
                elif status_code.isdigit() and int(status_code) >= 400:
                    if "content" in response:
                        continue
                    ref = "#/components/schemas/ErrorResponse"
                else:
                    continue

                response["content"] = {"application/json": {"schema": {"$ref": ref}}}

    app.openapi_schema = schema
    return schema
