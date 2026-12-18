import re
import time
from decimal import Decimal
from sqlalchemy import create_engine
import pytest
import app as module


@pytest.fixture
def stock_database(monkeypatch):
    engine=create_engine("sqlite://")
    with module.app.app_context():
        monkeypatch.setitem(module.db.engines,None,engine)
        module.db.create_all()
        items=[]
        for idx,depot,color,on_hand,reserved in [(1,"Kinshasa","Bleu",10,3),(2,"Matadi","Bleu",2,0),(3,"Boma","Rouge",2,0)]:
            item=module.PublicCatalogItem(name="Polo",category="Vêtements",amount=Decimal("5.00"),currency="USD",
                published=True,available=True)
            module.db.session.add(item)
            module.db.session.flush()
            module.db.session.add(module.CatalogVariant(item_id=item.id,sku=f"P-{idx}",size="L",color=color,depot=depot))
            module.db.session.add(module.CatalogStock(item_id=item.id,on_hand=on_hand,reserved=reserved,threshold=6 if idx==1 else 0,
                alert_email="stock@example.invalid" if idx==1 else "",low_alerted=False))
            items.append(item.id)
        module.db.session.commit()
        yield items
        module.db.session.remove()
    engine.dispose()


def admin_client():
    client=module.app.test_client()
    with client.session_transaction() as sess:
        sess.update(admin_authenticated=True,admin_role="super_admin",admin_username="test-admin")
        sess["auth_started_at"]=sess["auth_last_activity_at"]=int(time.time())
    return client


def test_transfer_atomic_history_idempotence_and_alert(stock_database,monkeypatch):
    source,destination,mismatch=stock_database
    emails=[]
    monkeypatch.setattr(module,"_send_member_email",lambda *args: emails.append(args) or True)
    path="/parametres/catalogue"
    client=admin_client()
    page=client.get(path)
    assert page.status_code==200
    text=page.get_data(as_text=True)
    assert "Historique des transferts" in text
    assert "<title>Catalogue public" in text
    assert "Alertes de réapprovisionnement" not in text.split("</title>")[0]
    data={"csrf_token":re.search(r'name="csrf_token" value="([^"]+)"',text).group(1),
          "transfer_reference":re.search(r'name="transfer_reference" value="([^"]+)"',text).group(1),
          "source_id":source,"destination_id":destination,"quantity":4,"note":"Test","action":"transfer"}
    assert client.post(path,data=data).status_code==302
    assert client.post(path,data=data).status_code==302
    assert len(emails)==1
    assert "P-1" in emails[0][2] and "Kinshasa" in emails[0][2]
    assert module.db.session.get(module.CatalogStock,source).on_hand==6
    assert module.db.session.get(module.CatalogStock,source).reserved==3
    assert module.db.session.get(module.CatalogStock,destination).on_hand==6
    assert module.CatalogTransfer.query.count()==1
    assert sorted(m.delta for m in module.CatalogStockMovement.query.all())==[-4,4]
    assert module.CatalogStockAlert.query.one().state=="sent"
    assert client.post(path,data={**data,"transfer_reference":"a"*32,"quantity":4}).status_code==400
    assert client.post(path,data={**data,"transfer_reference":"b"*32,"destination_id":mismatch,"quantity":1}).status_code==400
    assert client.post(path,data={**data,"transfer_reference":"c"*32,"destination_id":source,"quantity":1}).status_code==400
    assert module.CatalogTransfer.query.count()==1
    assert module.db.session.get(module.CatalogStock,source).on_hand==6
    assert module.db.session.get(module.CatalogStock,destination).on_hand==6
    assert module.CatalogStockMovement.query.count()==2


def test_failed_alert_retry(stock_database,monkeypatch):
    source,destination,_=stock_database
    with module.app.test_request_context():
        ids=module._catalog_transfer(source,destination,4,"d"*32)
        module.db.session.commit()
        monkeypatch.setattr(module,"_send_member_email",lambda *args: False)
        module._catalog_send_alerts(ids)
        alert=module.CatalogStockAlert.query.one()
        assert alert.state=="failed"
        alert.state="pending"
        module.db.session.commit()
        monkeypatch.setattr(module,"_send_member_email",lambda *args: True)
        module._catalog_send_alerts(ids)
        assert module.CatalogStockAlert.query.one().state=="sent"
