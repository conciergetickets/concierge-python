import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone

import pytest

from concierge import WebhookVerificationError, webhooks

SECRET = "whsec_test"


def signed(ts=None):
    ts = ts or datetime.now(timezone.utc)
    body = json.dumps({"event": "ticket_created", "timestamp": ts.isoformat().replace("+00:00", "Z"),
                       "data": {"ticketId": "t1"}}).encode()
    return body, hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()


def test_valid_signature():
    body, sig = signed()
    assert webhooks.verify(body, sig, SECRET)
    assert webhooks.construct_event(body.decode(), sig, SECRET)["data"] == {"ticketId": "t1"}


def test_tampered_body_or_wrong_secret():
    body, sig = signed()
    assert not webhooks.verify(body + b" ", sig, SECRET)
    assert not webhooks.verify(body, sig, "other")
    assert not webhooks.verify(body, None, SECRET)
    with pytest.raises(WebhookVerificationError, match="signature"):
        webhooks.construct_event(body, "00" * 32, SECRET)


def test_replay_tolerance():
    body, sig = signed(datetime.now(timezone.utc) - timedelta(minutes=10))
    assert not webhooks.verify(body, sig, SECRET)
    assert webhooks.verify(body, sig, SECRET, tolerance=None)
    assert webhooks.verify(body, sig, SECRET, tolerance=3600)
