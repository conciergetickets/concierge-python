from typing import Any, Optional


class ConciergeError(Exception):
    """Base class for every error raised by this SDK."""


class APIError(ConciergeError):
    """The API returned an error response (or the request could not complete)."""

    def __init__(self, message: str, status: Optional[int] = None, code: Optional[str] = None, body: Any = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.body = body


class AuthenticationError(APIError):
    """401: missing or invalid key."""


class PermissionError(APIError):  # noqa: A001 - name required by the public API
    """403: key belongs to another guild or lacks permission."""


class NotFoundError(APIError):
    """404."""


class RateLimitError(APIError):
    """429 after all retries were used."""

    def __init__(self, *args: Any, retry_after: Optional[float] = None, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self.retry_after = retry_after


class ToolError(APIError):
    """A tool call returned isError: true, or a JSON-RPC error."""


class WebhookVerificationError(ConciergeError):
    """Webhook signature or timestamp check failed."""


_BY_STATUS = {401: AuthenticationError, 403: PermissionError, 404: NotFoundError, 429: RateLimitError}


def error_for(status: int, body: Any, retry_after: Optional[float] = None) -> APIError:
    msg = body.get("error") if isinstance(body, dict) else None
    code = body.get("code") if isinstance(body, dict) else None
    msg = str(msg or body or f"HTTP {status}")
    cls = _BY_STATUS.get(status, APIError)
    if cls is RateLimitError:
        return RateLimitError(msg, status=status, code=code, body=body, retry_after=retry_after)
    return cls(msg, status=status, code=code, body=body)
