import base64
import io
import re
import secrets
from PIL import Image, ImageDraw
from sqlalchemy import create_engine
import pytest
import app as module


@pytest.fixture
def isolated_db(monkeypatch):
    engine=create_engine("sqlite://")
    with module.app.app_context():
        monkeypatch.setitem(module.db.engines,None,engine)
        module.db.create_all()
        yield
        module.db.session.remove()
    engine.dispose()


def png_photo():
    buffer=io.BytesIO()
    Image.new("RGB",(40,40),"white").save(buffer,"PNG")
    buffer.seek(0)
    return buffer


def png_signature():
    im=Image.new("RGBA",(100,60),(255,255,255,0))
    ImageDraw.Draw(im).line((5,50,40,10,90,45),fill=(20,40,90,255),width=3)
    buffer=io.BytesIO()
    im.save(buffer,"PNG")
    return "data:image/png;base64,"+base64.b64encode(buffer.getvalue()).decode()


def token(client):
    from flask import g
    g.pop("csrf_token",None)
    response=client.get("/form-security-token")
    assert response.status_code==200 and "no-store" in response.headers["Cache-Control"]
    return response.get_json()["csrf_token"]


def payload(client,**overrides):
    data=dict(csrf_token=token(client),last_name="TEST",first_name="Dossier",birth_place="Kinshasa",
        birth_date="1999-04-12",nationality="Congolaise",civil_status="Célibataire",
        residence_country="République démocratique du Congo",province="Kinshasa",district="Mont-Amba",
        commune="Limete",physical_address="Adresse fictive",phone="+24381"+secrets.token_hex(4)[:7],
        email="",federation="Test",origin_province="Kinshasa",origin_district="Mont-Amba",
        origin_commune="Limete",category="effectif",education_levels=["Secondaire"],consent="yes",
        notification_languages=["fr"],signature_data=png_signature(),photo=(png_photo(),"test.png","image/png"))
    data.update(overrides)
    return data


def test_public_valid_drc_confirmation_with_mail_failure(isolated_db,monkeypatch):
    def failure(*args,**kwargs):
        raise RuntimeError("mail unavailable (simulated)")
    monkeypatch.setattr(module,"_send_membership_document",failure)
    client=module.app.test_client()
    response=client.post("/adhesion",data=payload(client,email="test@example.invalid"),content_type="multipart/form-data")
    assert response.status_code==200
    assert "Référence de suivi".encode() in response.data
    assert module.MembershipApplication.query.count()==1


def test_diaspora_offline_confirmation_and_validation(isolated_db):
    client=module.app.test_client()
    headers={"X-PUNA-Offline-Sync":"1","Accept":"application/json"}
    response=client.post("/adhesion",data=payload(client,residence_country="France",residence_city="Paris",residence_region="Île-de-France",province="",district="",commune=""),
        content_type="multipart/form-data",headers=headers)
    assert response.status_code==201
    report=response.get_json()
    assert report["recorded"] and report["reference"]
    record=module.MembershipApplication.query.one()
    assert record.province=="Diaspora" and record.residence_city=="Paris"
    assert record.origin_commune=="Limete"
    invalid=client.post("/adhesion",data=payload(client,signature_data="data:image/png;base64,ZHVtbXk="),content_type="multipart/form-data",headers=headers)
    assert invalid.status_code==400 and "signature" in invalid.get_json()["error"].lower()
    assert module.MembershipApplication.query.count()==1


def test_invalid_form_renders_visible_error_preserves_fields(isolated_db):
    client=module.app.test_client()
    response=client.post("/adhesion",data=payload(client,first_name="",photo=(io.BytesIO(b""),"","image/png")),content_type="multipart/form-data")
    assert response.status_code==400
    assert b"server-form-errors" in response.data and b"signature-data" in response.data
    assert b'name="consent" value="yes" required checked' in response.data
    assert module.MembershipApplication.query.count()==0


def test_csrf_error_is_readable(isolated_db):
    client=module.app.test_client()
    response=client.post("/adhesion",data={"csrf_token":"invalid"})
    assert response.status_code==400
    assert b"Formulaire non transmis" in response.data
