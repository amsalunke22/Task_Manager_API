
from collections.abc import Mapping

from rest_framework.response import Response
from rest_framework.exceptions import (
    ValidationError,
    ParseError,
)
from rest_framework.views import exception_handler


def error_payload(code, message, details=None):
    """Create the standard error dictionary."""

    return {
        "error": {
            "code": str(code),
            "message": str(message),
            "details": [
                {
                    "field": str(item["field"]),
                    "issue": str(item["issue"]),
                }
                for item in (details or [])
            ],
        }
    }


def error_response(code, message, details, status):
    """Return a standardized HTTP error response."""

    return Response(
        error_payload(code, message, details),
        status=status,
    )


def serializer_error_details(errors):
    """Convert serializer errors to field/issue pairs."""

    details = []

    def walk(value, field=""):
        if isinstance(value, Mapping):
            for key, item in value.items():
                name = (
                    f"{field}.{key}"
                    if field
                    else str(key)
                )
                walk(item, name)

        elif isinstance(value, (list, tuple)):
            for index, item in enumerate(value):
                if isinstance(item, (Mapping, list, tuple)):
                    walk(item, f"{field}[{index}]")
                else:
                    walk(item, field)

        else:
            details.append({
                "field": field or "non_field_errors",
                "issue": str(value),
            })

    walk(errors)
    return details


def api_exception_handler(exc, context):
    """Convert handled DRF exceptions to our error format."""

    response = exception_handler(exc, context)

    if response is None:
        return None

    if isinstance(exc, ValidationError):
        code = "VALIDATION_ERROR"
        message = "Validation failed"
        details = serializer_error_details(response.data)

    elif isinstance(exc, ParseError):
        code = "INVALID_JSON"
        message = "Malformed request body"
        details = serializer_error_details(response.data)

    elif response.status_code == 404:
        code = "NOT_FOUND"
        message = "Resource not found"
        details = []

    else:
        code = "HTTP_ERROR"
        message = "Request could not be processed"
        details = []

    response.data = error_payload(code, message, details)

    return response
