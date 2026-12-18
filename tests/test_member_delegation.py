import re
import time
import pytest
from sqlalchemy import create_engine
import app as module


@pytest.fixture
def member_data(monkeypatch):
    engine=create_engine("sqlite://")
    with module.app.app_context():
        monkeypatch.setitem(module.db.engines,None,engine)
        module.db.create_all()
        member=module.MembershipApplication(reference="REF-TEST",first_name="Test",last_name="Membre",
            email="test@example.invalid",phone="+243000000001",province="Kinshasa",city="Kinshasa",
            consent=True,status="approved",member_number="NUM-TEST")
        role=module.AdminRole(slug="gestion_test",name="Gestionnaire test",active=True)
        perm=module.AdminPermission(code="finances.read",module="finances",action="read",label="Consulter")
        manage=module.AdminPermission(code="finances.manage",module="finances",action="manage",label="Gérer")
        module.db.session.add_all([member,role,perm,manage])
        module.db.session.flush()
        module.db.session.add(module.AdminRolePermission(role_id=role.id,permission_id=manage.id))
        account=module.MemberAccount(member_reference=member.reference,username="NUM-TEST",password_hash="test",
            active=True,must_change_password=False)
        module.db.session.add(account)
        module.db.session.flush()
        module.db.session.add(module.MemberPermission(account_id=account.id))
        module.db.session.commit()
        yield member.reference, account.id, role.id
        module.db.session.remove()
    engine.dispose()


def login(client,**values):
    with client.session_transaction() as sess:
        sess.update(values)
        sess["auth_started_at"]=sess["auth_last_activity_at"]=int(time.time())


def csrf(client,path):
    # The isolated DB fixture keeps an app context alive across both clients.
    # Clear Flask-WTF's per-context cache so each client receives its own token.
    from flask import g
    g.pop('csrf_token',None)
    response=client.get(path)
    assert response.status_code==200
    return re.search(rb'name="csrf_token" value="([^"]+)"',response.data).group(1).decode()


def test_delegation_and_revocation(member_data):
    ref,account_id,role_id=member_data
    admin=module.app.test_client()
    login(admin,admin_authenticated=True,admin_role="super_admin")
    member=module.app.test_client()
    login(member,member_account_id=account_id)
    admin_path="/membres/"+ref+"/autorisations"
    action="/membres/"+ref+"/delegation"
    token=csrf(admin,admin_path)
    member_token=csrf(member,"/espace-membre")
    assert member.post("/espace-membre/gestion",data={"csrf_token":member_token}).status_code==403
    assert admin.post(action,data={"csrf_token":token,"role_ids":role_id,"scope_type":"national",
        "permission_finances.read":"deny"}).status_code==302
    assert "Gestionnaire test" in member.get("/espace-membre").get_data(as_text=True)
    assert member.post("/espace-membre/gestion",data={"csrf_token":member_token}).status_code==302
    assert member.get("/administration").status_code==403
    assert member.get("/finances").status_code==403
    assert admin.post(action,data={"csrf_token":token,"action":"revoke"}).status_code==302
    member.get("/espace-membre")
    with member.session_transaction() as sess:
        assert not sess.get("admin_authenticated")
    # Historical notifications retain the old function; the current function must not.
    page=member.get("/espace-membre").get_data(as_text=True)
    assert "Fonction : Membre du Parti" in page
    assert "Accéder à mon espace de gestion" not in page
    assert member.post("/espace-membre/gestion",data={"csrf_token":member_token}).status_code==403
