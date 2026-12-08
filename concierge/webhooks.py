"""Verify webhooks sent by Concierge (X-Concierge-Signature = hex HMAC-SHA256 of the raw body)."""
import hashlib
import hmac
import json
import time
from datetime import datetime
from typing import Any, Dict, Optional, Union

from .errors import WebhookVerificationError

SIGNATURE_HEADER = "X-Concierge-Signature"
EVENT_HEADER = "X-Concierge-Event"


def _check(raw_body: Union[bytes, str], signature: Optional[str], secret: str,
           tolerance: Optional[float]) -> Dict[str, Any]:
    if isinstance(raw_body, str):
        raw_body = raw_body.encode()
    if not secret:
        raise WebhookVerificationError("webhook secret is empty")
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    if not signature or not hmac.compare_digest(expected, signature.strip().lower()):
        raise WebhookVerificationError("signature mismatch")
    try:
        event = json.loads(raw_body)
    except ValueError as exc:
        raise WebhookVerificationError("body is not valid JSON") from exc
    if not isinstance(event, dict):
        raise WebhookVerificationError("body is not a JSON object")
    if tolerance is not None:
        # The signature does not cover a separate timestamp header, so replay is limited via body.timestamp.
        try:
            ts = datetime.fromisoformat(str(event["timestamp"]).replace("Z", "+00:00")).timestamp()
        except (KeyError, ValueError) as exc:
            raise WebhookVerificationError("missing or invalid timestamp") from exc
        if abs(time.time() - ts) > tolerance:
            raise WebhookVerificationError("timestamp outside tolerance")
    return event


def verify(raw_body: Union[bytes, str], signature: Optional[str], secret: str,
           tolerance: Optional[float] = 300) -> bool:
    """Return True if the signature matches and (unless tolerance=None) the timestamp is recent."""
    try:
        _check(raw_body, signature, secret, tolerance)
        return True
    except WebhookVerificationError:
        return False


def construct_event(raw_body: Union[bytes, str], signature: Optional[str], secret: str,
                    tolerance: Optional[float] = 300) -> Dict[str, Any]:
    """Verify and return the parsed event ({event, timestamp, data}); raises WebhookVerificationError."""
    return _check(raw_body, signature, secret, tolerance)
