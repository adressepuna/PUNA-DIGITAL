from io import BytesIO
from PIL import Image
from app import app, db, DocumentMark, ApplicationSetting, DOCUMENT_DEFAULTS, _document_settings


def test_mark_rotation_and_access(monkeypatch):
    monkeypatch.setitem(app.config, "WTF_CSRF_ENABLED", False)
    client = app.test_client()
    with client.session_transaction() as session:
        session.update(admin_authenticated=True, admin_role="finances", admin_username="test")
        session["auth_started_at"] = session["auth_last_activity_at"] = int(__import__("time").time())
    url = "/parametres/cartes"
    assert client.get(url).status_code == 403
    with client.session_transaction() as session:
        session["admin_role"] = "super_admin"
    assert "no-store" in client.get(url).headers["Cache-Control"]
    def image():
        data = BytesIO()
        Image.new("RGB", (50, 40), "blue").save(data, "PNG")
        data.seek(0)
        return data, "image.png"
    with app.app_context():
        from sqlalchemy import create_engine
        monkeypatch.setitem(db.engines, None, create_engine("sqlite://"))
        db.create_all()
        client.post(url, data=dict(DOCUMENT_DEFAULTS, signature=image(), stamp=image()))
        assert DocumentMark.query.count() == 2
        client.post(url, data=dict(DOCUMENT_DEFAULTS, sg_name="Test", stamp=(BytesIO(b"bad"), "test.png")))
        assert _document_settings()["sg_name"] == DOCUMENT_DEFAULTS["sg_name"]
        client.post(url, data=dict(DOCUMENT_DEFAULTS, sg_name="Test"))
        doc = _document_settings()
        assert doc["stamp"] and "signature" not in doc and doc["sg_name"] == "Test"
