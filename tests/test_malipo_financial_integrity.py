from decimal import Decimal

import pytest
from sqlalchemy import create_engine

import app as module


@pytest.fixture
def records(monkeypatch):
    engine = create_engine("sqlite://")
    with module.app.app_context():
        monkeypatch.setitem(module.db.engines, None, engine)
        module.db.create_all()
        member = module.MembershipApplication(reference="PUNA-ABCDEF1234", first_name="Test", last_name="Test",
            email="test@example.invalid", phone="+243810000000", province="Kinshasa", city="Kinshasa",
            consent=True, status="approved")
        contribution = module.ContributionRequest(reference="PAY-ABCDEF1234", member_reference=member.reference,
            amount=Decimal("3"), currency="USD", method="mpesa", payer_phone="+243810000000", status="test_pending")
        module.db.session.add_all([member, contribution])
        module.db.session.flush()
        gateway = module.GatewayTransaction(contribution_id=contribution.id, provider="malipo_sandbox",
            provider_charge_id="ch_test_isolated", public_token="test_token", idempotency_key="key_original",
            network="VODACOM_MPESA", amount_minor=3, currency="USD", status="pending")
        module.db.session.add(gateway)
        module.db.session.commit()
        yield member, contribution, gateway
        module.db.session.remove()
    engine.dispose()


def charge(**kwargs):
    return dict(id="ch_test_isolated", amount=3, currency="USD", status="succeeded", **kwargs)


def test_sandbox_does_not_book_or_send_receipt(monkeypatch, records):
    member, contribution, gateway = records
    monkeypatch.setenv("MALIPO_API_KEY", "sk_test_example")
    def forbidden(*args, **kwargs):
        pytest.fail("A sandbox payment must not send an official notification or receipt")
    monkeypatch.setattr(module, "_send_contribution_receipt", forbidden)
    monkeypatch.setattr(module, "_notify_member", forbidden)
    assert module._malipo_apply_charge(gateway, charge()) == "test_succeeded"
    assert contribution.status == "test_succeeded"
    assert module.FinanceEntry.query.count() == 0
    assert contribution.provider_transaction is None
    assert module.ApplicationSetting.query.count() == 0


def test_mode_mismatch_never_books(monkeypatch, records):
    _, contribution, gateway = records
    monkeypatch.setenv("MALIPO_API_KEY", "sk_live_example")
    with pytest.raises(ValueError):
        module._malipo_apply_charge(gateway, charge())
    assert module.FinanceEntry.query.count() == 0
    assert contribution.status == "test_pending"


@pytest.mark.parametrize("amount", [2, 3.5, True, "3"])
def test_invalid_amount_never_books(monkeypatch, records, amount):
    _, contribution, gateway = records
    monkeypatch.setenv("MALIPO_API_KEY", "sk_test_example")
    event = charge()
    event["amount"] = amount
    with pytest.raises(ValueError):
        module._malipo_apply_charge(gateway, event)
    assert contribution.status == "test_pending"


def test_live_confirmation_is_idempotent_and_marks_dues(monkeypatch, records):
    member, contribution, gateway = records
    monkeypatch.setenv("MALIPO_API_KEY", "sk_live_example")
    gateway.provider = "malipo_live"
    contribution.status = "pending"
    setting = module.ApplicationSetting(key="dues_period_"+str(member.id)+"_"+contribution.created_at.strftime("%Y-%m"),
        value="pending:"+contribution.reference)
    module.db.session.add(setting)
    module.db.session.commit()
    receipts = []
    monkeypatch.setattr(module, "_send_contribution_receipt", lambda *args: receipts.append(True))
    monkeypatch.setattr(module, "_notify_member", lambda *args: None)
    monkeypatch.setattr(module, "_audit", lambda *args: None)
    assert module._malipo_apply_charge(gateway, charge()) == "confirmed"
    assert module._malipo_apply_charge(gateway, charge()) == "confirmed"
    assert module.FinanceEntry.query.count() == 1
    assert receipts == [True]
    assert setting.value == "paid:"+contribution.reference
    assert contribution.provider_transaction == gateway.provider_charge_id


def test_legacy_gateway_requires_review(monkeypatch, records):
    _, contribution, gateway = records
    gateway.provider = "malipo"
    monkeypatch.setenv("MALIPO_API_KEY", "sk_live_example")
    with pytest.raises(ValueError):
        module._malipo_apply_charge(gateway, charge())
    assert contribution.status == "test_pending"


def test_retry_reuses_same_key_and_body_after_timeout(monkeypatch, records):
    from flask import session
    _, contribution, gateway = records
    ref = contribution.reference
    gateway.provider_charge_id = None
    module.db.session.commit()
    monkeypatch.setenv("MALIPO_API_KEY", "sk_test_example")
    monkeypatch.setenv("MALIPO_WEBHOOK_SECRET", "a" * 64)
    monkeypatch.setattr(module, "_module_access", lambda section: True)
    attempts = []
    def simulate(method, path, payload, idempotency_key):
        attempts.append((method, path, payload, idempotency_key))
        if len(attempts) == 1:
            raise TimeoutError()
        return {"id": "ch_test_retried", "status": "pending"}
    monkeypatch.setattr(module, "_malipo_api_request", simulate)
    for _ in range(2):
        with module.app.test_request_context("/cotisation/paiement/"+ref, method="POST"):
            session["admin_authenticated"] = True
            assert module.malipo_start(ref).status_code == 302
    assert len(attempts) == 2
    assert attempts[0] == attempts[1]
    assert attempts[0][-1] == "key_original"
    assert module.GatewayTransaction.query.count() == 1
    assert module.FinanceEntry.query.count() == 0


def test_sandbox_cannot_launch_real_pending_contribution(monkeypatch, records):
    from flask import session
    from werkzeug.exceptions import Conflict
    _, contribution, _ = records
    contribution.status = "pending"
    module.db.session.commit()
    monkeypatch.setenv("MALIPO_API_KEY", "sk_test_example")
    monkeypatch.setenv("MALIPO_WEBHOOK_SECRET", "a" * 64)
    monkeypatch.setattr(module, "_module_access", lambda section: True)
    with module.app.test_request_context("/cotisation/paiement/"+contribution.reference, method="POST"):
        session["admin_authenticated"] = True
        with pytest.raises(Conflict):
            module.malipo_start(contribution.reference)
