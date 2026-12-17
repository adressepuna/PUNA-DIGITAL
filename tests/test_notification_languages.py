from types import SimpleNamespace

import app as module


def test_bilingual_activation_email(monkeypatch):
    calls = []
    monkeypatch.setattr(module, "_pdf_document", lambda *args: b"pdf")
    monkeypatch.setattr(module, "_member_password_reset_token", lambda account: "test-token")
    def capture(member, subject, message, channels, **kwargs):
        calls.append((subject, message, channels, kwargs))
        return {channel: True for channel in channels}
    monkeypatch.setattr(module, "_send_member_multichannel", capture)
    member = SimpleNamespace(reference="TEST", member_number="TEST1", first_name="Test",
        last_name="Nom", post_nom="Postnom", email="test@example.org", category="effectif",
        reviewed_at=None, notification_languages="fr,en")
    with module.app.test_request_context("/"):
        assert module._send_member_welcome_email(member, object())
    assert len(calls) == 2
    assert "Nom Postnom Test" in calls[0][1]
    assert "Membership approved" in calls[0][0]
    assert "test-token" in calls[0][1]
    assert "test-token" not in calls[1][1]
    assert calls[0][2] == ("email",)
    assert calls[0][3]["attachment_bytes"] == b"pdf"


def test_language_choices_visible():
    response = module.app.test_client().get("/adhesion")
    assert response.status_code == 200
    assert response.data.count(b'name="notification_languages"') == 3
