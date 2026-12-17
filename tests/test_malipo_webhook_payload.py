import hashlib
import hmac
import json
from datetime import datetime, timezone

import pytest
from app import app


def post_event(monkeypatch, event, valid=True):
    secret = "a" * 64
    monkeypatch.setenv("MALIPO_WEBHOOK_SECRET", secret)
    raw = json.dumps(event).encode()
    timestamp = datetime.now(timezone.utc).isoformat()
    signature = hmac.new(secret.encode(), timestamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
    return app.test_client().post("/webhooks/malipo", data=raw, content_type="application/json",
        headers={"X-Webhook-Timestamp": timestamp, "X-Webhook-Signature": signature if valid else "0" * 64})


@pytest.mark.parametrize("data", [{"object": {"id": "ch_unknown_regression"}}, {"object": "charge", "id": "ch_unknown_regression"}, {"id": "ch_unknown_regression"}])
def test_signed_unknown_charge_ignored(monkeypatch, data):
    event = {"id": "evt_unknown_regression", "type": "charge.succeeded", "data": data}
    result = post_event(monkeypatch, event)
    assert result.status_code == 200
    assert result.json == {"ok": True, "ignored": True}


@pytest.mark.parametrize("data", ["charge", {"object": "charge"}, {"object": "unexpected", "id": "ch_x"}, {"object": {"id": 12}}])
def test_malformed_signed_charge_returns_400(monkeypatch, data):
    result = post_event(monkeypatch, {"id": "evt_bad", "type": "charge.succeeded", "data": data})
    assert result.status_code == 400
    assert result.json["error"] == "invalid_event"


def test_unsigned_flat_payload_is_rejected(monkeypatch):
    result = post_event(monkeypatch, {"id": "evt_bad", "type": "charge.succeeded", "data": {"object": "charge", "id": "ch_x"}}, valid=False)
    assert result.status_code == 400
    assert result.json["error"] == "invalid_signature"


def test_signed_nonpayment_event_ignored(monkeypatch):
    result = post_event(monkeypatch, {"id": "evt_test", "type": "webhook.test", "data": {"object": "test"}})
    assert result.status_code == 200
    assert result.json["ignored"] is True
