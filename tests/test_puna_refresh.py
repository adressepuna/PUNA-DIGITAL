from io import BytesIO
import json
import urllib.request

import pytest
from sqlalchemy import create_engine
from app import (app, db, _card_period, _illustrated_news, PartyNews,
                 MembershipApplication, ApplicationSetting)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setitem(app.config, 'WTF_CSRF_ENABLED', False)
    with app.app_context():
        monkeypatch.setitem(db.engines, None, create_engine("sqlite://"))
        db.create_all()
        yield app.test_client()
        db.session.remove()


def login(client):
    with client.session_transaction() as session:
        session.update(admin_authenticated=True, admin_role="super_admin", admin_username="test")
        session["auth_started_at"] = session["auth_last_activity_at"] = int(__import__("time").time())


def test_card_dates():
    period = _card_period("2024-02-28T23:30:00Z")
    assert period["issue_date"] == "29/02/2024"
    assert period["valid_until"] == "28/02/2025"


def test_card_reprint(client):
    login(client)
    member = MembershipApplication(reference="TEST1", first_name="Test", last_name="Nom",
        email="test@example.org", phone="01", province="Kinshasa", city="Kinshasa",
        consent=True, status="approved", member_number="TEST123")
    db.session.add(member)
    db.session.commit()
    key = "card_issued_" + str(member.id)
    path = "/membres/TEST1/carte"
    assert client.get(path).status_code == 200
    assert not ApplicationSetting.query.filter_by(key=key).first()
    assert client.post(path+"/delivrer",follow_redirects=True).status_code == 200
    stamp = ApplicationSetting.query.filter_by(key=key).one().value
    assert client.post(path+"/delivrer").status_code == 302
    assert ApplicationSetting.query.filter_by(key=key).one().value == stamp


def test_gallery_filter(client):
    for i, url in enumerate([None, "", "https://example.org/a.jpg"]):
        db.session.add(PartyNews(title=str(i), content="a", summary="b", image_url=url, is_published=True))
    db.session.commit()
    assert [n.title for n in _illustrated_news().all()] == ["2"]


def test_assistant_modes(client):
    api = "/api/assistant"
    assert "un an" in client.post(api,json={"message":"Ma carte de membre ?"}).json["answer"]
    query = {"message":"membres", "mode":"gestion"}
    assert client.post(api,json=query).status_code in (302,401,403)
    login(client)
    assert client.post(api,json=query).json["sources"][0]["url"]


def test_general_mode(client, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY","test")
    def reply(req, timeout):
        assert json.loads(req.data)["input"] == "Deux plus deux ?"
        return BytesIO(b'{"output":[{"type":"message","content":[{"type":"output_text","text":"4"}]}]}')
    monkeypatch.setattr(urllib.request,"urlopen",reply)
    assert client.post("/api/assistant",json={"mode":"general","message":"Deux plus deux ?"}).json["answer"]=="4"


def test_social_links(client):
    from app import inject_branding
    with app.test_request_context("/"):
        db.session.add(ApplicationSetting(key="social_facebook", value="https://www.facebook.com/"))
        db.session.add(ApplicationSetting(key="social_youtube", value="https://www.youtube.com/@example"))
        db.session.commit()
        links = inject_branding()["social_links"]
        assert not links["facebook"]
        assert links["youtube"].endswith("@example")
