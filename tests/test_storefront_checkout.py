import re
import time
import json
from decimal import Decimal
from sqlalchemy import create_engine
import pytest
import app as module


@pytest.fixture
def store(monkeypatch):
    engine=create_engine("sqlite://")
    with module.app.app_context():
        monkeypatch.setitem(module.db.engines,None,engine)
        module.db.create_all()
        item=module.PublicCatalogItem(name="Article test",category="Accessoires",amount=Decimal("10"),
            currency="USD",published=True,available=True)
        module.db.session.add(item)
        module.db.session.commit()
        yield item.id
        module.db.session.remove()
    engine.dispose()


def token(client,path):
    return re.search(rb'name="csrf_token" value="([^"]+)"',client.get(path).data).group(1).decode()


def test_cart_server_totals_and_availability(store):
    client=module.app.test_client()
    csrf=token(client,"/tarifs")
    assert client.post("/boutique/panier",data={"csrf_token":csrf,"item_id":store,"qty":2,"action":"add","price":"0.01"}).status_code==302
    assert b"20.00 USD" in client.get("/panier").data
    item=module.db.session.get(module.PublicCatalogItem,store)
    item.amount=Decimal("15")
    module.db.session.commit()
    assert b"30.00 USD" in client.get("/panier").data
    item.available=False
    module.db.session.commit()
    assert b"Votre panier est vide" in client.get("/panier").data


def test_checkout_simulated_and_duplicate(monkeypatch,store):
    client=module.app.test_client()
    monkeypatch.setenv("MALIPO_API_KEY","sk_test_example")
    monkeypatch.setenv("MALIPO_WEBHOOK_SECRET","a"*64)
    monkeypatch.setattr(module,"_module_access",lambda x: True)
    calls=[]
    def charge(method,path,payload,key):
        calls.append((method,path,payload,key))
        return {"id":"ch_test_store"}
    monkeypatch.setattr(module,"_malipo_api_request",charge)
    with client.session_transaction() as sess:
        sess["admin_authenticated"]=True
        sess["admin_role"]="super_admin"
        sess["auth_started_at"]=sess["auth_last_activity_at"]=int(time.time())
    csrf=token(client,"/tarifs")
    client.post("/boutique/panier",data={"csrf_token":csrf,"item_id":store,"action":"add"})
    page=client.get("/commande/checkout")
    assert page.status_code==200
    def field(name):
        return re.search(('name="'+name+'" value="([^"]+)"').encode(),page.data).group(1).decode()
    data={"csrf_token":field("csrf_token"),"checkout_key":field("checkout_key"),"quote":field("quote"),
        "customer_name":"Test","email":"test@example.invalid","phone":"+243000000001","network":"ORANGE_MONEY","accept":"1"}
    response=client.post("/commande/checkout",data=data)
    assert response.status_code==302
    assert len(calls)==1 and calls[0][2]["amount"]==10
    assert client.post("/commande/checkout",data=data).location==response.location
    assert len(calls)==1
    order=module.StoreOrder.query.one()
    module._store_apply_charge(order,{"id":order.charge_id,"amount":10,"currency":"USD","status":"succeeded"})
    assert order.status=="paid"
    assert module.FinanceEntry.query.count()==0
    assert client.get(response.location+"/recu").status_code==404


def test_live_is_explicitly_disabled(monkeypatch,store):
    monkeypatch.setenv("MALIPO_API_KEY","sk_live_example")
    monkeypatch.setenv("MALIPO_WEBHOOK_SECRET","a"*64)
    monkeypatch.delenv("MALIPO_STORE_LIVE_ENABLED",raising=False)
    with module.app.test_request_context():
        assert module._store_mode()=="off"


def test_live_confirmation_exact_amount_and_only_one_entry(monkeypatch,store):
    monkeypatch.setenv("MALIPO_API_KEY","sk_live_example")
    order=module.StoreOrder(reference="CMD-TEST",token="token-test",checkout_key="key-test",
        lines_json=json.dumps([]),amount=Decimal("10"),currency="USD",customer_name="Test",
        email="test@example.invalid",phone="+243000000001",network="ORANGE_MONEY",mode="live",
        charge_id="ch_live_mock",status="pending")
    module.db.session.add(order)
    module.db.session.commit()
    with pytest.raises(ValueError):
        module._store_apply_charge(order,{"id":order.charge_id,"amount":9,"currency":"USD","status":"succeeded"})
    assert module.FinanceEntry.query.count()==0
    charge={"id":order.charge_id,"amount":10,"currency":"USD","status":"succeeded"}
    module._store_apply_charge(order,charge)
    module._store_apply_charge(order,charge)
    assert module.FinanceEntry.query.count()==1
    assert order.status=="paid"
