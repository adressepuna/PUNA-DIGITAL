import re
import secrets
import time

from app import app, db, PublicCatalogItem, ApplicationSetting


def test_catalog_is_public_but_administration_is_protected():
    client = app.test_client()
    assert client.get("/tarifs").status_code == 200
    assert client.get("/parametres/catalogue").status_code == 302


def test_catalog_create_update_archive():
    client = app.test_client()
    name = "Polo test " + secrets.token_hex(4)
    item_id = None
    try:
        with client.session_transaction() as sess:
            sess["admin_authenticated"] = True
            sess["admin_role"] = "super_admin"
            sess["admin_username"] = "catalog-test"
            sess["auth_started_at"] = sess["auth_last_activity_at"] = int(time.time())
        page = client.get("/parametres/catalogue")
        assert page.status_code == 200
        token = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
        data = {"csrf_token": token, "action": "save", "name": name, "category": "Vêtements",
                "description": "Article test", "amount": "15", "currency": "USD", "available": "1"}
        assert client.post("/parametres/catalogue", data=data).status_code == 302
        with app.app_context():
            item_id = PublicCatalogItem.query.filter_by(name=name).one().id
        assert name.encode() not in client.get("/tarifs").data
        data.update(item_id=str(item_id), published="1", amount="23.45")
        assert client.post("/parametres/catalogue", data=data).status_code == 302
        result = client.get("/tarifs").data
        assert name.encode() in result and b"23.45" in result
        data["amount"] = "NaN"
        assert client.post("/parametres/catalogue", data=data).status_code == 400
        assert client.post("/parametres/catalogue", data={"csrf_token": token, "action":"archive", "item_id":item_id}).status_code == 302
        assert name.encode() not in client.get("/tarifs").data
    finally:
        if item_id is not None:
            with app.app_context():
                db.session.delete(db.session.get(PublicCatalogItem,item_id))
                db.session.commit()


def test_public_tariffs_use_persisted_settings():
    key = "card_simple_amount"
    with app.app_context():
        setting = ApplicationSetting.query.filter_by(key=key).first()
        old = setting.value if setting else None
        if setting is None:
            setting = ApplicationSetting(key=key,value="43210.75")
            db.session.add(setting)
        else:
            setting.value = "43210.75"
        db.session.commit()
        try:
            assert b"43210.75" in app.test_client().get("/tarifs").data
        finally:
            if old is None:
                db.session.delete(setting)
            else:
                setting.value = old
            db.session.commit()
