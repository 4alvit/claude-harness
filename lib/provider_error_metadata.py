"""Closed vocabulary for provider diagnostics; never retain arbitrary response text."""

import re

ERROR_VALUES = {
    "code": frozenset({
        "invalid_request", "invalid_request_error", "invalid_parameter", "invalid_argument",
        "invalid_value", "unsupported_parameter", "unsupported_value", "context_length_exceeded",
        "max_tokens_exceeded", "model_not_found", "rate_limit_exceeded", "insufficient_quota",
        "authentication_error", "permission_denied", "server_error", "content_policy_violation",
    }),
    "type": frozenset({
        "invalid_request_error", "authentication_error", "permission_error", "access_denied",
        "not_found_error", "rate_limit_error", "api_error", "server_error", "overloaded_error",
    }),
    "param": frozenset({
        "model", "messages", "tools", "tool_choice", "parallel_tool_calls", "max_tokens",
        "max_completion_tokens", "temperature", "top_p", "stream", "stream_options",
        "response_format", "reasoning", "reasoning_effort",
    }),
}
ERROR_BODY_STATUSES = frozenset({
    "parsed", "empty", "invalid_json", "unrecognized", "too_large", "unsupported_encoding",
    "timeout", "read_error", "cancelled",
})
METADATA_VALUES = {"temporary_error_" + field: values for field, values in ERROR_VALUES.items()}
METADATA_VALUES["temporary_error_body_status"] = ERROR_BODY_STATUSES
_ZENMUX_REQUEST_ID = re.compile(r"[A-Fa-f0-9]{32}\Z")


def safe_zenmux_request_id(value):
    """Retain only the observed fixed-width hexadecimal provider request ID."""
    return value if isinstance(value, str) and _ZENMUX_REQUEST_ID.fullmatch(value) else None


def error_metadata(body):
    """Project only exact known values from an OpenAI-shaped error object."""
    error = body.get("error") if isinstance(body, dict) else None
    if not isinstance(error, dict):
        return {"temporary_error_body_status": "unrecognized"}
    result = {"temporary_error_body_status": "parsed"}
    for field, allowed in ERROR_VALUES.items():
        value = error.get(field)
        if isinstance(value, str) and value in allowed:
            result["temporary_error_" + field] = value
    return result


def safe_metadata(event):
    """Validate again at the durable journal boundary, including caller-supplied events."""
    return {key: event[key] for key, allowed in METADATA_VALUES.items()
            if isinstance(event.get(key), str) and event[key] in allowed}
