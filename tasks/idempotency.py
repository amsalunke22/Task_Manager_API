
import json

from copy import deepcopy
from functools import wraps
from threading import Lock

from rest_framework import status
from rest_framework.response import Response

from .api_errors import error_response


# In-memory store shared by requests in one Python process.
IDEMPOTENCY_STORE = {}

# Protect the dictionary and request execution against
# concurrent threads within the same process.
IDEMPOTENCY_LOCK = Lock()


def idempotent_post(view_func):
    """
    Add optional idempotency to a POST endpoint.

    Same key + same request:
        Return original successful response.

    Same key + different request:
        Return HTTP 422.

    Missing key:
        Execute endpoint normally.

    Only successful responses are cached.
    """

    @wraps(view_func)
    def wrapper(self, request, *args, **kwargs):

        # Step 1: Read the optional header.
        key = request.headers.get("Idempotency-Key")

        if key is None:
            return view_func(self, request, *args, **kwargs)

        key = key.strip()

        # Step 2: Validate the key.
        if not key or len(key) > 128:
            return error_response(
                code="VALIDATION_ERROR",
                message="Invalid idempotency key",
                details=[{
                    "field": "Idempotency-Key",
                    "issue": "Must contain 1 to 128 characters",
                }],
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Step 3: Create a deterministic request fingerprint.
        fingerprint = json.dumps(
            {
                "method": request.method,
                "path": request.path,
                "body": request.data,
            },
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )

        # Step 4: Synchronize access to the in-memory store.
        with IDEMPOTENCY_LOCK:

            existing = IDEMPOTENCY_STORE.get(key)

            if existing is not None:

                # Same key, different request.
                if existing["body"] != fingerprint:
                    return error_response(
                        code="IDEMPOTENCY_CONFLICT",
                        message=(
                            "Idempotency key was already "
                            "used with a different request"
                        ),
                        details=[{
                            "field": "Idempotency-Key",
                            "issue": "Key already used",
                        }],
                        status=422,
                    )

                # Same key, same request: replay result.
                cached = existing["response"]

                return Response(
                    deepcopy(cached["data"]),
                    status=cached["status"],
                    headers=cached["headers"].copy(),
                )

            # Step 5: Execute the real API operation.
            response = view_func(
                self, request, *args, **kwargs
            )

            # Step 6: Cache only successful responses.
            if 200 <= response.status_code < 300:
                IDEMPOTENCY_STORE[key] = {
                    "body": fingerprint,
                    "response": {
                        "status": response.status_code,
                        "data": deepcopy(response.data),
                        "headers": dict(response.items()),
                    },
                }

            return response

    return wrapper
