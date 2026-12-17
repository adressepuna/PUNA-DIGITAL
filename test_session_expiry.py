from datetime import datetime, timezone

import pytest
from flask import session
from app import app, _start_authenticated_session, enforce_authenticated_session_expiry


@pytest.mark.parametrize("identity", [{"admin_authenticated": True, "admin_user_id": 1}, {"member_account_id": 1}])
@pytest.mark.parametrize("age,idle", [(3600, 1800), (28800, 1), (None, None)])
def test_expired_session_cleared(identity, age, idle):
    with app.test_request_context("/api/assistant"):
        session.update(identity)
        session["language"] = "fr"
        now = int(datetime.now(timezone.utc).timestamp())
        if age is not None:
            session["auth_started_at"] = now - age
            session["auth_last_activity_at"] = now - idle
        response, status = enforce_authenticated_session_expiry()
        assert status == 401
        assert response.get_json()["error"] == "session_expired"
        assert not session.get("admin_authenticated")
        assert not session.get("member_account_id")
        assert session["language"] == "fr"


def test_active_session_renews_idle_not_absolute():
    with app.test_request_context("/connexion"):
        session["admin_authenticated"] = True
        _start_authenticated_session()
        started = session["auth_started_at"]
        assert session.permanent
        assert enforce_authenticated_session_expiry() is None
        assert session["auth_started_at"] == started


def test_background_api_does_not_extend_session():
    with app.test_request_context("/api/assistant"):
        session["member_account_id"] = 1
        _start_authenticated_session()
        session["auth_last_activity_at"] -= 60
        session["auth_started_at"] -= 60
        last = session["auth_last_activity_at"]
        assert enforce_authenticated_session_expiry() is None
        assert session["auth_last_activity_at"] == last
