import json
import re
import time
from decimal import Decimal
from io import BytesIO

import pytest
from PIL import Image
from sqlalchemy import create_engine
import app as module


@pytest.fixture
def item(monkeypatch):
    engine=create_engine("sqlite://")
    with module.app.app_context():
        monkeypatch.setitem(module.db.engines,None,engine)
        module.db.create_all()
        product=module.PublicCatalogItem(name="Polo",category="Vêtements",amount=Decimal("10"),
            currency="USD",published=True,available=True)
        module.db.session.add(product)
        module.db.session.flush()
        module.db.session.add(module.CatalogStock(item_id=product.id,on_hand=5,reserved=0,threshold=2,
            alert_email="stock@example.invalid",low_alerted=False))
        module.db.session.commit()
        yield product.id
        module.db.session.remove()
    engine.dispose()


def order_for(item,ref):
    order=module.StoreOrder(reference=ref,token=ref,checkout_key=ref,lines_json="[]",
        amount=Decimal("30"),currency="USD",customer_name="Test",email="test@example.invalid",
        phone="+243000000001",network="ORANGE_MONEY",mode="live",charge_id=ref,status="pending")
    module.db.session.add(order)
    module.db.session.flush()
    return order


def test_reserve_and_confirm_alert_once(item,monkeypatch):
    monkeypatch.setenv("MALIPO_API_KEY","sk_live_example")
    sent=[]
    monkeypatch.setattr(module,"_send_member_email",lambda *args: sent.append(args) or True)
    order=order_for(item,"ORDER1")
    line={"id":item,"qty":3,"price":"10.00","currency":"USD"}
    module._catalog_reserve(order,[line])
    module.db.session.commit()
    stock=module.db.session.get(module.CatalogStock,item)
    assert stock.on_hand==5 and stock.reserved==3
    other=order_for(item,"ORDER2")
    with pytest.raises(ValueError):
        module._catalog_reserve(other,[line])
    module.db.session.rollback()
    charge={"id":"ORDER1","amount":30,"currency":"USD","status":"succeeded"}
    module._store_apply_charge(order,charge)
    module._store_apply_charge(order,charge)
    assert stock.on_hand==2 and stock.reserved==0
    assert len(sent)==1 and sent[0][0]=="stock@example.invalid"
    assert module.CatalogStockMovement.query.count()==1
    assert module.CatalogStockAlert.query.one().state=="sent"
    assert module.FinanceEntry.query.count()==1
    stock.on_hand=10
    module._catalog_stock_notice(stock)
    stock.on_hand=1
    module._catalog_stock_notice(stock)
    module.db.session.commit()
    module._catalog_send_alerts([item])
    assert len(sent)==2


def test_failure_releases_without_sale(item,monkeypatch):
    monkeypatch.setenv("MALIPO_API_KEY","sk_live_example")
    order=order_for(item,"FAIL")
    module._catalog_reserve(order,[{"id":item,"qty":3,"price":"10.00","currency":"USD"}])
    module.db.session.commit()
    module._store_apply_charge(order,{"id":"FAIL","amount":30,"currency":"USD","status":"expired"})
    stock=module.db.session.get(module.CatalogStock,item)
    assert stock.on_hand==5 and stock.reserved==0
    assert module.FinanceEntry.query.count()==0
    assert module.CatalogReservation.query.one().state=="released"


def test_photo_upload_and_hidden_access(item):
    client=module.app.test_client()
    with client.session_transaction() as sess:
        sess["admin_authenticated"]=True
        sess["admin_role"]="super_admin"
        sess["auth_started_at"]=sess["auth_last_activity_at"]=int(time.time())
    page=client.get("/parametres/catalogue")
    csrf=re.search(rb'name="csrf_token" value="([^"]+)"',page.data).group(1).decode()
    data=BytesIO()
    Image.new("RGB",(20,20),"red").save(data,"PNG")
    data.seek(0)
    response=client.post("/parametres/catalogue",data={"csrf_token":csrf,"item_id":item,"action":"save",
        "name":"Polo","category":"Vêtements","amount":"10","currency":"USD","available":"1","published":"1",
        "stock_quantity":"5","stock_threshold":"2","stock_email":"stock@example.invalid",
        "photos":(data,"photo.png")},content_type="multipart/form-data")
    assert response.status_code==302
    photo=module.CatalogPhoto.query.one()
    public=module.app.test_client()
    assert public.get("/boutique/photo/"+str(photo.id)).mimetype=="image/jpeg"
    product=module.db.session.get(module.PublicCatalogItem,item)
    product.published=False
    module.db.session.commit()
    assert public.get("/boutique/photo/"+str(photo.id)).status_code==404
