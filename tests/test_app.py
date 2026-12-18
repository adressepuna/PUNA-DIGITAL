from app import app, translate_ui

def _login_admin(client, username, password):
    import re
    page = client.get("/connexion")
    token = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
    response = client.post("/connexion", data={
        "username": username, "password": password, "csrf_token": token
    })

    # The login endpoint may first redirect to the requested dashboard.
    # Visiting a protected page lets admin_required enforce the mandatory
    # first-login password change before the test continues.
    if response.status_code == 302:
        gate = client.get("/gestion")
        if gate.status_code == 302 and "/administration/mot-de-passe" in gate.headers.get("Location", ""):
            change_page = client.get(gate.headers["Location"])
            change_token = re.search(rb'name="csrf_token" value="([^"]+)"', change_page.data).group(1).decode()
            response = client.post("/administration/mot-de-passe", data={
                "new_password": "PUNA-Test-Password-2026!Secure",
                "confirm_password": "PUNA-Test-Password-2026!Secure",
                "csrf_token": change_token
            })
    return response


def test_public_homepage_loads():
    client = app.test_client()
    response = client.get("/")
    assert response.status_code == 200
    assert b"PARTI DE L" in response.data
    assert b"RESTONS EN CONTACT" in response.data

def test_membership_form_embeds_complete_geography_without_network_fetch():
    client = app.test_client()
    response = client.get("/adhesion")
    assert response.status_code == 200
    assert b'id="remove-photo"' in response.data
    assert b'id="rdc-geo-data"' in response.data
    assert b"Kinshasa" in response.data
    assert b"Mongala" in response.data
    assert b"Tshuapa" in response.data


def test_kinshasa_matete_is_available_in_mont_amba_district():
    import json
    from pathlib import Path
    geo_path = Path(app.root_path) / "static" / "data" / "rdc-administrative.json"
    geo = json.loads(geo_path.read_text(encoding="utf-8"))
    assert "Matete" in geo["kinshasa"]["districts"]["Mont-Amba"]


def test_dashboard_requires_login():
    client = app.test_client()
    response = client.get("/gestion")
    assert response.status_code == 302
    assert "/connexion" in response.headers["Location"]


def test_admin_login_and_protected_dashboard(monkeypatch):
    import re
    from werkzeug.security import generate_password_hash
    monkeypatch.setenv("ADMIN_USERNAME", "test-admin-login")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", generate_password_hash("Test-Password-123!"))
    client = app.test_client()
    response = _login_admin(client, "test-admin-login", "Test-Password-123!")
    assert response.status_code == 302
    response = client.get("/gestion")
    assert response.status_code == 200
    _assert_shared_interface(response)
    assert b"PUNA DIGITAL" in response.data
    assert response.data.count(b'<footer class="puna-site-footer puna-site-footer--private"') == 1
    assert b"Developed by Ir Virgile NVEDA" in response.data
    drawer = re.search(rb'<nav id="admin-navigation"[^>]*>(.*?)</nav>', response.data, re.S).group(1)
    assert drawer.count(b'class="nav-account-actions"') == 1
    assert drawer.rsplit(b'class="nav-account-actions"', 1)[1].strip().endswith(b'</form></div>')
    account_actions = drawer.rsplit(b'class="nav-account-actions"', 1)[1]
    assert b'method="post"' in account_actions
    assert b'name="csrf_token"' in account_actions
    assert b'class="logout-button"' in account_actions
    assert b'admin-premium.css?v=18' in response.data

def test_mobile_admin_account_actions_are_not_floating():
    import re
    from pathlib import Path
    css = (Path(app.root_path) / "static" / "admin-premium.css").read_text()
    account_rules = re.findall(r'([^{}]*\.nav-account-actions\s*)\{([^{}]+)\}', css)
    assert account_rules
    assert not any(re.search(r'position\s*:\s*(sticky|fixed|absolute)', rule) for _, rule in account_rules)
    assert re.search(r'body>#admin-navigation>\.nav-account-actions\s*\{[^}]*position:static!important', css)
    assert "body.admin-menu-open #punaAssistLaunch" in css

def test_module_pages_load(monkeypatch):
    import re
    from werkzeug.security import generate_password_hash
    monkeypatch.setenv("ADMIN_USERNAME", "test-admin-modules")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", generate_password_hash("Test-Password-123!"))
    client = app.test_client()
    _login_admin(client, "test-admin-modules", "Test-Password-123!")
    for path in ["/structures", "/membres", "/responsables", "/activites",
                 "/actualites", "/documents", "/finances", "/administration"]:
        response = client.get(path)
        assert response.status_code == 200
        _assert_shared_interface(response)


def test_health_checks_database_and_security_headers():
    client = app.test_client()
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json["status"] == "ok"
    assert response.json["database"] in {"sqlite", "postgresql"}
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"


def test_private_pages_are_not_cached():
    client = app.test_client()
    response = client.get("/connexion")
    assert response.headers["Cache-Control"] == "no-store, private"

def test_member_first_login_requires_password_change_and_permissions(monkeypatch):
    import re
    import secrets
    from app import db, MembershipApplication, MemberAccount, MemberPermission
    from werkzeug.security import generate_password_hash
    suffix = secrets.token_hex(5).upper()
    reference = "PUNA-" + suffix
    member_number = "PUNA-M-TEST-" + suffix
    with app.app_context():
        member = MembershipApplication(
            reference=reference, first_name="Test", last_name="Membre",
            email="member-login-test@example.org", phone="+243000000000", province="Kinshasa",
            city="Kinshasa", category="effectif", consent=True,
            status="approved", member_number=member_number
        )
        db.session.add(member)
        db.session.flush()
        account = MemberAccount(
            member_reference=reference, username=member_number,
            password_hash=generate_password_hash("PUNA"),
            must_change_password=True, active=True
        )
        db.session.add(account)
        db.session.flush()
        db.session.add(MemberPermission(account_id=account.id))
        db.session.commit()
        account_id = account.id

    client = app.test_client()
    page = client.get("/espace-membre/connexion")
    token = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
    response = client.post("/espace-membre/connexion", data={
        "email": "member-login-test@example.org", "password": "PUNA", "csrf_token": token
    })
    assert response.status_code == 302
    assert "/espace-membre/mot-de-passe" in response.headers["Location"]

    page = client.get("/espace-membre/mot-de-passe")
    assert b'class="puna-site-footer puna-site-footer--auth"' in page.data
    token = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
    response = client.post("/espace-membre/mot-de-passe", data={
        "new_password": "MonNouveauMotDePasse2026!",
        "confirm_password": "MonNouveauMotDePasse2026!",
        "csrf_token": token
    })
    assert response.status_code == 302
    response = client.get("/espace-membre")
    assert response.status_code == 200
    _assert_shared_interface(response)
    assert b"Mon compte" in response.data
    assert b"Test" in response.data
    assert response.data.count(b'<footer class="puna-site-footer puna-site-footer--private"') == 1
    assert b"Developed by Ir Virgile NVEDA" in response.data

    with app.app_context():
        permissions = MemberPermission.query.filter_by(account_id=account_id).first()
        permissions.can_view_profile = False
        db.session.commit()
    response = client.get("/espace-membre")
    assert response.status_code == 200
    assert b"Ma fiche de membre" not in response.data
    assert b"Bonjour, membre" in response.data

def test_member_can_update_safe_profile_and_photo_and_presence():
    import io, re, secrets
    from app import db, MembershipApplication, MemberAccount, MemberPermission
    suffix = secrets.token_hex(5).upper()
    reference = "PUNA-" + suffix
    member_number = "PUNA-M-PROFILE-" + suffix
    with app.app_context():
        member = MembershipApplication(
            reference=reference, first_name="Profil", last_name="Membre",
            email="old@example.org", phone="+243000000000", province="Kinshasa",
            city="Kinshasa", category="effectif", consent=True,
            status="approved", member_number=member_number,
            photo_data=None, photo_mimetype=None
        )
        db.session.add(member)
        db.session.flush()
        account = MemberAccount(
            member_reference=reference, username=member_number,
            password_hash="unused", must_change_password=False, active=True
        )
        db.session.add(account)
        db.session.flush()
        db.session.add(MemberPermission(account_id=account.id))
        db.session.commit()
        account_id = account.id

    client = app.test_client()
    with client.session_transaction() as sess:
        sess["member_account_id"] = account_id
        sess["auth_started_at"] = sess["auth_last_activity_at"] = int(__import__("time").time())
    page = client.get("/espace-membre")
    assert page.status_code == 200
    token = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()

    response = client.post("/espace-membre/profil", data={
        "csrf_token": token, "phone": "+243811111111",
        "email": "new@example.org", "city": "Limete",
        "territory": "Kinshasa", "physical_address": "7ème rue",
        "education_levels": "Universitaire"
    })
    assert response.status_code == 302
    with app.app_context():
        member = MembershipApplication.query.filter_by(reference=reference).first()
        assert member.phone == "+243811111111"
        assert member.email == "new@example.org"
        assert member.city == "Limete"
        assert member.last_name == "Membre"

    # A minimal valid PNG signature is sufficient for the server-side format check.
    png = b"\x89PNG\r\n\x1a\n" + b"test-image"
    response = client.post("/espace-membre/photo", data={
        "csrf_token": token,
        "photo": (io.BytesIO(png), "profile.png", "image/png")
    }, content_type="multipart/form-data")
    assert response.status_code == 302
    response = client.get("/espace-membre/photo")
    assert response.status_code == 200
    assert response.mimetype == "image/png"

    response = client.get("/espace-membre/presence")
    assert response.status_code == 200
    assert response.json["status"] == "online"
    with app.app_context():
        member = MembershipApplication.query.filter_by(reference=reference).first()
        assert member.photo_data == png
        account = db.session.get(MemberAccount, account_id)
        assert account.last_seen_at is not None


def test_dashboard_has_live_kpis_and_chart(monkeypatch):
    import re
    from werkzeug.security import generate_password_hash
    monkeypatch.setenv("ADMIN_USERNAME", "test-admin-dashboard")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", generate_password_hash("Test-Password-123!"))
    client = app.test_client()
    _login_admin(client, "test-admin-dashboard", "Test-Password-123!")
    response = client.get("/gestion")
    assert response.status_code == 200
    assert b"punaMembershipBars" in response.data
    assert b"Centre de pilotage" in response.data
    assert b"admin-top-navigation" in response.data
    assert b"Organisation" in response.data


def test_management_modules_are_operational_and_role_limited():
    import re, secrets
    from app import db, OrganizationalUnit
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["admin_authenticated"] = True
        sess["auth_started_at"] = sess["auth_last_activity_at"] = int(__import__("time").time())
        sess["admin_username"] = "test-admin"
        sess["admin_role"] = "super_admin"
    page = client.get("/structures")
    assert page.status_code == 200
    token = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
    label = "Structure test " + secrets.token_hex(4)
    response = client.post("/structures", data={
        "csrf_token": token, "name": label, "level": "province",
        "province": "Kinshasa", "location": "Kinshasa"
    })
    assert response.status_code == 302
    with app.app_context():
        assert OrganizationalUnit.query.filter_by(name=label).first() is not None
    for path in ["/responsables", "/activites", "/actualites", "/documents", "/finances", "/administration"]:
        assert client.get(path).status_code == 200

    with client.session_transaction() as sess:
        sess["admin_role"] = "finances"
    assert client.get("/finances").status_code == 200
    assert client.get("/structures").status_code == 403


def test_membership_categories_and_effective_member_eligibility():
    import io, re
    client = app.test_client()
    page = client.get("/adhesion")
    assert page.status_code == 200
    assert b'Membre effectif' in page.data and b'Membre sympathisant' in page.data
    assert b'member founder' not in page.data.lower()


def test_member_card_qr_verification_requires_valid_signature():
    client = app.test_client()
    from app import _member_qr_serializer
    token = _member_qr_serializer().dumps({"reference": "NOT-A-REAL-REFERENCE", "number": "PUNA-M-2099-000001"})
    response = client.get(f"/verification-carte/{token}")
    assert response.status_code == 404
    invalid = client.get("/verification-carte/not-a-valid-token")
    assert invalid.status_code == 400


def test_private_document_download_requires_document_module_permission():
    import secrets
    from app import db, PartyDocument
    document_id = None
    with app.app_context():
        item = PartyDocument(
            title="Document confidentiel " + secrets.token_hex(4),
            category="Test", filename="confidentiel.pdf",
            mimetype="application/pdf", file_data=b"%PDF-test",
            is_public=False
        )
        db.session.add(item)
        db.session.commit()
        document_id = item.id

    client = app.test_client()
    with client.session_transaction() as sess:
        sess["admin_authenticated"] = True
        sess["auth_started_at"] = sess["auth_last_activity_at"] = int(__import__("time").time())
        sess["admin_username"] = "test-finances"
        sess["admin_role"] = "finances"
    assert client.get(f"/documents/{document_id}/telecharger").status_code == 403

    with client.session_transaction() as sess:
        sess["admin_role"] = "communication"
    assert client.get(f"/documents/{document_id}/telecharger").status_code == 200

def test_dashboard_shows_rejected_and_pending_contribution_kpis(monkeypatch):
    import re
    from werkzeug.security import generate_password_hash
    monkeypatch.setenv("ADMIN_USERNAME", "test-admin-kpis")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", generate_password_hash("Test-Password-123!"))
    client = app.test_client()
    _login_admin(client, "test-admin-kpis", "Test-Password-123!")
    response = client.get("/gestion")
    assert response.status_code == 200
    assert "Demandes rejetées".encode() in response.data
    assert "Cotisations à vérifier".encode() in response.data


def test_finance_role_can_confirm_contribution_once_with_transaction_reference():
    import re, secrets
    from app import db, MembershipApplication, ContributionRequest, FinanceEntry
    suffix = secrets.token_hex(5).upper()
    member_ref = "PUNA-" + suffix
    payment_ref = "PAY-" + suffix
    with app.app_context():
        member = MembershipApplication(
            reference=member_ref, first_name="Test", last_name="Cotisation",
            email="", phone="+243000000001", province="Kinshasa",
            city="Kinshasa", category="effectif", consent=True,
            status="approved", member_number="PUNA-M-" + suffix
        )
        db.session.add(member)
        contribution = ContributionRequest(
            reference=payment_ref, member_reference=member_ref,
            amount=12500, currency="CDF", method="mpesa",
            payer_phone="+243000000001", status="pending"
        )
        db.session.add(contribution)
        db.session.commit()
        contribution_id = contribution.id

    client = app.test_client()
    with client.session_transaction() as sess:
        sess["admin_authenticated"] = True
        sess["auth_started_at"] = sess["auth_last_activity_at"] = int(__import__("time").time())
        sess["admin_username"] = "test-finances"
        sess["admin_role"] = "finances"
    page = client.get("/finances/cotisations")
    assert page.status_code == 200
    token = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
    response = client.post("/finances/cotisations", data={
        "csrf_token": token, "contribution_id": contribution_id,
        "status": "confirmed", "provider_transaction": "TX-" + suffix
    })
    assert response.status_code == 302
    with app.app_context():
        contribution = ContributionRequest.query.filter_by(reference=payment_ref).first()
        assert contribution.status == "confirmed"
        assert contribution.provider_transaction == "TX-" + suffix
        assert FinanceEntry.query.filter_by(reference="COTISATION-" + payment_ref).count() == 1

    response = client.post("/finances/cotisations", data={
        "csrf_token": token, "contribution_id": contribution_id,
        "status": "confirmed", "provider_transaction": "TX-" + suffix
    })
    assert response.status_code == 302
    with app.app_context():
        assert FinanceEntry.query.filter_by(reference="COTISATION-" + payment_ref).count() == 1


def test_confirmed_contribution_receipts_render_in_both_formats():
    import secrets
    from app import db, MembershipApplication, ContributionRequest
    suffix = secrets.token_hex(5).upper()
    member_ref = "PUNA-" + suffix
    payment_ref = "PAY-" + suffix
    with app.app_context():
        member = MembershipApplication(
            reference=member_ref, first_name="Test", last_name="Recu",
            email="", phone="+243000000002", province="Kinshasa",
            city="Kinshasa", category="effectif", consent=True,
            status="approved", member_number="PUNA-M-" + suffix
        )
        db.session.add(member)
        contribution = ContributionRequest(
            reference=payment_ref, member_reference=member_ref,
            amount=12500, currency="CDF", method="mpesa",
            payer_phone="+243000000002", status="pending"
        )
        db.session.add(contribution)
        db.session.commit()
        contribution_id = contribution.id

    client = app.test_client()
    with client.session_transaction() as sess:
        sess["admin_authenticated"] = True
        sess["auth_started_at"] = sess["auth_last_activity_at"] = int(__import__("time").time())
        sess["admin_username"] = "test-finances-receipts"
        sess["admin_role"] = "finances"

    # Un paiement en attente ne doit jamais produire un reçu confirmé.
    assert client.get(f"/finances/cotisations/{contribution_id}/recu?format=a4").status_code == 404
    with app.app_context():
        contribution = db.session.get(ContributionRequest, contribution_id)
        contribution.status = "confirmed"
        contribution.provider_transaction = "TX-" + suffix
        db.session.commit()

    a4 = client.get(f"/finances/cotisations/{contribution_id}/recu?format=a4")
    thermal = client.get(f"/finances/cotisations/{contribution_id}/recu?format=thermal")
    assert a4.status_code == 200
    assert thermal.status_code == 200
    assert b"COPIE SERVICE FINANCIER" in a4.data
    assert b"COPIE DU MEMBRE" in a4.data
    assert b"TX-" + suffix.encode() in a4.data
    assert b"Imprimer" in thermal.data
    assert b"12500" in thermal.data and b"CDF" in thermal.data


def test_approved_member_card_and_qr_are_available_to_secretariat():
    import secrets
    from app import db, MembershipApplication
    suffix = secrets.token_hex(5).upper()
    reference = "PUNA-" + suffix
    with app.app_context():
        member = MembershipApplication(
            reference=reference, first_name="Test", last_name="Carte",
            email="", phone="+243000000003", province="Kinshasa",
            city="Kinshasa", category="effectif", consent=True,
            status="approved", member_number="PUNA-M-" + suffix
        )
        db.session.add(member)
        db.session.commit()

    client = app.test_client()
    with client.session_transaction() as sess:
        sess["admin_authenticated"] = True
        sess["auth_started_at"] = sess["auth_last_activity_at"] = int(__import__("time").time())
        sess["admin_username"] = "test-secretariat-card"
        sess["admin_role"] = "secretariat"
    card = client.get(f"/membres/{reference}/carte")
    qr = client.get(f"/membres/{reference}/qr.png")
    assert card.status_code == 200
    assert b"Carte officielle de membre" in card.data
    assert qr.status_code == 200
    assert qr.mimetype == "image/png"


def test_non_finance_admin_cannot_confirm_contributions():
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["admin_authenticated"] = True
        sess["auth_started_at"] = sess["auth_last_activity_at"] = int(__import__("time").time())
        sess["admin_username"] = "test-secretariat"
        sess["admin_role"] = "secretariat"
    assert client.get("/finances/cotisations").status_code == 403

def test_read_only_and_finance_roles_cannot_access_other_admin_actions():
    import re
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["admin_authenticated"] = True
        sess["auth_started_at"] = sess["auth_last_activity_at"] = int(__import__("time").time())
        sess["admin_username"] = "test-lecture"
        sess["admin_role"] = "lecture"

    page = client.get("/structures")
    assert page.status_code == 200
    token = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
    response = client.post("/structures", data={
        "csrf_token": token, "name": "Structure interdite",
        "level": "province", "province": "Kinshasa"
    })
    assert response.status_code == 403

    with client.session_transaction() as sess:
        sess["admin_role"] = "finances"
    assert client.get("/administration").status_code == 403
    assert client.get("/actualites").status_code == 403
    assert client.get("/finances/cotisations").status_code == 200


def test_state_changing_admin_forms_require_csrf_token():
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["admin_authenticated"] = True
        sess["auth_started_at"] = sess["auth_last_activity_at"] = int(__import__("time").time())
        sess["admin_username"] = "test-admin"
        sess["admin_role"] = "super_admin"
    response = client.post("/structures", data={
        "name": "Sans jeton CSRF", "level": "province"
    })
    assert response.status_code == 400

def test_admin_role_is_refreshed_from_database_on_each_request():
    import secrets
    from werkzeug.security import generate_password_hash
    from app import db, AdminUser
    username = "role-refresh-" + secrets.token_hex(4)
    with app.app_context():
        user = AdminUser(
            username=username,
            password_hash=generate_password_hash("Strong-Test-Password-2026!"),
            role="finances", active=True
        )
        db.session.add(user)
        db.session.commit()
        user_id = user.id

    client = app.test_client()
    with client.session_transaction() as sess:
        sess["admin_authenticated"] = True
        sess["auth_started_at"] = sess["auth_last_activity_at"] = int(__import__("time").time())
        sess["admin_user_id"] = user_id
        sess["admin_username"] = username
        sess["admin_role"] = "super_admin"

    # The session's stale super-admin role must not grant access.
    assert client.get("/administration").status_code == 403
    assert client.get("/finances").status_code == 200

    with app.app_context():
        user = db.session.get(AdminUser, user_id)
        user.active = False
        db.session.commit()

    # Deactivation in the database revokes the already-open session.
    response = client.get("/finances")
    assert response.status_code == 302
    assert "/connexion" in response.headers["Location"]


def test_read_only_and_finance_roles_cannot_edit_or_archive_records():
    import re, secrets
    from app import db, OrganizationalUnit
    name = "Audit permissions " + secrets.token_hex(4)
    with app.app_context():
        item = OrganizationalUnit(name=name, level="province", province="Kinshasa")
        db.session.add(item)
        db.session.commit()
        item_id = item.id

    client = app.test_client()
    with client.session_transaction() as sess:
        sess["admin_authenticated"] = True
        sess["auth_started_at"] = sess["auth_last_activity_at"] = int(__import__("time").time())
        sess["admin_username"] = "test-lecture"
        sess["admin_role"] = "lecture"

    page = client.get("/structures")
    token = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
    edit = client.post(f"/gestion/structures/{item_id}/modifier", data={
        "csrf_token": token, "name": "Modification interdite",
        "level": "province", "province": "Kinshasa"
    })
    assert edit.status_code == 403
    archive = client.post(f"/gestion/structures/{item_id}/archiver", data={
        "csrf_token": token
    })
    assert archive.status_code == 403

    with client.session_transaction() as sess:
        sess["admin_role"] = "finances"
    page = client.get("/finances")
    token = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
    edit = client.post(f"/gestion/structures/{item_id}/modifier", data={
        "csrf_token": token, "name": "Modification interdite",
        "level": "province", "province": "Kinshasa"
    })
    assert edit.status_code == 403
    archive = client.post(f"/gestion/structures/{item_id}/archiver", data={
        "csrf_token": token
    })
    assert archive.status_code == 403

    with app.app_context():
        item = db.session.get(OrganizationalUnit, item_id)
        assert item.name == name
        assert item.active is True


def test_audit_center_is_searchable_and_super_admin_only(monkeypatch):
    import re, secrets
    from werkzeug.security import generate_password_hash
    from app import db, AuditLog, AdminUser
    marker = "audit-" + secrets.token_hex(5)
    finance_username = "finance-" + secrets.token_hex(4)
    with app.app_context():
        db.session.add(AuditLog(actor=marker, action="test audit", entity="test", entity_id="42",
                                detail="Recherche vérifiable dans le journal"))
        db.session.add(AdminUser(username=finance_username,
            password_hash=generate_password_hash("Finance-Role-Test-2026!"),
            role="finances", active=True))
        db.session.commit()

    monkeypatch.setenv("ADMIN_USERNAME", "audit-super-admin")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", generate_password_hash("Audit-Admin-Test-2026!"))
    admin = app.test_client()
    _login_admin(admin, "audit-super-admin", "Audit-Admin-Test-2026!")
    response = admin.get("/audit?q=" + marker)
    assert response.status_code == 200
    assert marker.encode() in response.data
    assert "Journal d’audit".encode("utf-8") in admin.get("/gestion").data

    finance = app.test_client()
    page = finance.get("/connexion")
    token = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
    login = finance.post("/connexion", data={"username":finance_username,
        "password":"Finance-Role-Test-2026!","csrf_token":token})
    assert login.status_code == 302
    assert finance.get("/audit").status_code == 403


def test_malipo_webhook_signature_is_fresh_and_csrf_exempt(monkeypatch):
    import hashlib, hmac
    from datetime import datetime, timezone
    from app import _malipo_webhook_valid
    secret = "test-malipo-webhook-secret"
    monkeypatch.setenv("MALIPO_WEBHOOK_SECRET", secret)
    raw = b'{"id":"evt_test","type":"charge.succeeded"}'
    timestamp = datetime.now(timezone.utc).isoformat()
    signature = hmac.new(secret.encode(), timestamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
    assert _malipo_webhook_valid(raw, timestamp, signature)
    assert not _malipo_webhook_valid(raw, timestamp, "sha256=invalid")
    stale = "2000-01-01T00:00:00+00:00"
    stale_signature = hmac.new(secret.encode(), stale.encode() + b"." + raw, hashlib.sha256).hexdigest()
    assert not _malipo_webhook_valid(raw, stale, stale_signature)
    # The provider cannot send a browser CSRF token; invalid signatures must be rejected by
    # the webhook verifier itself, rather than by the ordinary form-token middleware.
    response = app.test_client().post("/webhooks/malipo", data=raw, content_type="application/json")
    assert response.status_code == 400
    assert response.json["error"] == "invalid_signature"


def test_cotisation_keeps_gateway_disabled_without_provider_secrets(monkeypatch):
    import re, secrets
    from app import db, MembershipApplication, ContributionRequest, GatewayTransaction
    monkeypatch.delenv("MALIPO_API_KEY", raising=False)
    monkeypatch.delenv("MALIPO_WEBHOOK_SECRET", raising=False)
    reference = "PUNA-" + secrets.token_hex(5).upper()
    with app.app_context():
        member = MembershipApplication(reference=reference, first_name="Essai", last_name="Membre",
            email="essai@example.org", phone="+243900000000", province="Kinshasa",
            city="Kinshasa", category="effectif", consent=True, status="approved")
        db.session.add(member)
        db.session.commit()
    client = app.test_client()
    page = client.get("/cotisation")
    assert page.status_code == 200
    token = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
    response = client.post("/cotisation", data={
        "csrf_token":token, "member_reference":reference, "amount":"10.00",
        "currency":"USD", "method":"mpesa", "payer_phone":"+243900000000"
    })
    assert response.status_code == 200
    assert "Aucun débit n’a été effectué".encode("utf-8") in response.data
    with app.app_context():
        contribution = ContributionRequest.query.filter_by(member_reference=reference).first()
        assert contribution is not None
        assert contribution.status == "pending"
        assert GatewayTransaction.query.filter_by(contribution_id=contribution.id).first() is None


def test_malipo_amount_units_follow_documented_currency_contract(monkeypatch):
    from decimal import Decimal
    from app import _malipo_amount_minor, _malipo_is_sandbox
    assert _malipo_amount_minor(Decimal("10.00"), "USD") == 10
    assert _malipo_amount_minor(Decimal("10.00"), "CDF") == 1000
    try:
        _malipo_amount_minor(Decimal("10.50"), "USD")
        assert False, "Fractional USD must be rejected"
    except ValueError:
        pass
    try:
        _malipo_amount_minor(Decimal("10.00"), "EUR")
        assert False, "Unsupported currency must be rejected"
    except ValueError:
        pass
    monkeypatch.setenv("MALIPO_API_KEY", "sk_test_example")
    assert _malipo_is_sandbox()
    monkeypatch.setenv("MALIPO_API_KEY", "sk_live_example")
    assert not _malipo_is_sandbox()


def test_local_membership_uses_full_electronic_form_and_persists_photo_signature_and_geo():
    import base64, io, re, secrets
    from PIL import Image
    from app import db, MembershipApplication
    client=app.test_client()
    with client.session_transaction() as sess:
        sess["admin_authenticated"]=True
        sess["auth_started_at"] = sess["auth_last_activity_at"] = int(__import__("time").time())
        sess["admin_username"]="test-secretariat"
        sess["admin_role"]="secretariat"
    page=client.get("/membres/adhesion-locale")
    assert page.status_code==200
    for field in (b"birth_place",b"civil_status",b"physical_address",b"federation",b"education_levels",b"signature-pad",b"member-photo"):
        assert field in page.data
    token=re.search(rb'name="csrf_token" value="([^"]+)"',page.data).group(1).decode()
    image=Image.new("RGB",(8,8),"white")
    photo=io.BytesIO()
    image.save(photo,format="PNG")
    photo.seek(0)
    from PIL import ImageDraw
    sign_image=Image.new("RGBA",(100,40),(255,255,255,0))
    ImageDraw.Draw(sign_image).line((5,30,45,5,90,28),fill=(10,30,90,255),width=3)
    sign_buffer=io.BytesIO()
    sign_image.save(sign_buffer,format="PNG")
    signature="data:image/png;base64,"+base64.b64encode(sign_buffer.getvalue()).decode()
    phone="+24381"+secrets.token_hex(4)[:7]
    response=client.post("/membres/adhesion-locale",data={
        "csrf_token":token,"last_name":"TestLocal","post_nom":"PUNA",
        "first_name":"Adhesion","birth_place":"Kinshasa","birth_date":"1998-04-12",
        "nationality":"Congolaise","civil_status":"Célibataire","residence_country":"République démocratique du Congo","province":"Kinshasa",
        "capital":"Kinshasa","district":"Mont-Amba","commune":"Limete",
        "physical_address":"7ème rue","phone":phone,"email":"",
        "federation":"Fédération Kinshasa","origin_province":"Kinshasa","origin_district":"Mont-Amba","origin_commune":"Limete","category":"effectif",
        "education_levels":["Secondaire","1er cycle"],"consent":"yes",
        "signature_data":signature,"website_url":"",
        "photo":(photo,"portrait.png","image/png")
    },content_type="multipart/form-data")
    assert response.status_code==302
    assert "/membres" in response.headers["Location"]
    with app.app_context():
        member=MembershipApplication.query.filter_by(phone=phone).first()
        assert member is not None
        assert member.status=="pending"
        assert member.birth_place=="Kinshasa"
        assert member.civil_status=="Célibataire"
        assert member.territory=="District Mont-Amba · Commune Limete"
        assert member.physical_address=="7ème rue"
        assert member.federation=="Fédération Kinshasa"
        assert member.education_levels=="Secondaire, 1er cycle"
        assert member.signature_data==signature
        assert member.photo_data and member.photo_mimetype=="image/jpeg"


def test_local_cash_register_accepts_nonmembers_member_dues_and_expenses():
    import re, secrets
    from app import db, FinanceEntry, MembershipApplication, ContributionRequest
    client=app.test_client()
    with app.app_context():
        suffix=secrets.token_hex(4).upper()
        member=MembershipApplication(reference="PUNA-"+suffix,first_name="Membre",
            last_name="Test",email="",phone="+243811111111",province="Kinshasa",
            city="Limete",category="effectif",consent=True,status="approved",
            member_number="PUNA-M-"+suffix)
        db.session.add(member); db.session.commit()
        member_ref=member.reference
    with client.session_transaction() as sess:
        sess["admin_authenticated"]=True
        sess["auth_started_at"] = sess["auth_last_activity_at"] = int(__import__("time").time())
        sess["admin_username"]="test-finances"
        sess["admin_role"]="finances"
    page=client.get("/finances/cotisations")
    assert page.status_code==200
    assert b"Non membre / tiers" in page.data and "Honoraires d’avocat".encode("utf-8") in page.data
    token=re.search(rb'name="csrf_token" value="([^"]+)"',page.data).group(1).decode()
    response=client.post("/finances/cotisations/locale",data={
        "csrf_token":token,"entry_type":"income","member_reference":"",
        "counterparty_name":"Donateur externe","payment_nature":"don","custom_nature":"",
        "amount":"25.00","currency":"USD","payment_method":"cash",
        "payment_reference":"CAISSE-DON-001","description":"Contribution volontaire"
    })
    assert response.status_code==302
    with app.app_context():
        donation=FinanceEntry.query.filter_by(reference="CAISSE-DON-001").first()
        assert donation is not None and donation.entry_type=="income"
        assert donation.category=="Don / contribution volontaire"
        assert donation.counterparty_name=="Donateur externe"
        assert donation.member_reference is None

    response=client.post("/finances/cotisations/locale",data={
        "csrf_token":token,"entry_type":"expense","member_reference":"",
        "counterparty_name":"Maître Kabeya","payment_nature":"honoraires_avocat","custom_nature":"",
        "amount":"100.00","currency":"USD","payment_method":"bank",
        "payment_reference":"BANQUE-AVOCAT-001","description":"Honoraires pour consultation juridique"
    })
    assert response.status_code==302
    with app.app_context():
        expense=FinanceEntry.query.filter_by(reference="BANQUE-AVOCAT-001").first()
        assert expense is not None and expense.entry_type=="expense"
        assert expense.category=="Honoraires d’avocat"
        assert expense.counterparty_name=="Maître Kabeya"
        assert expense.payment_method=="bank"

    response=client.post("/finances/cotisations/locale",data={
        "csrf_token":token,"entry_type":"income","member_reference":member_ref,
        "counterparty_name":"","payment_nature":"cotisation","custom_nature":"",
        "amount":"10.00","currency":"USD","payment_method":"cash",
        "payment_reference":"CAISSE-COT-001","description":"Cotisation annuelle"
    })
    assert response.status_code==302
    assert "/finances/cotisations/" in response.headers["Location"]
    with app.app_context():
        contribution=ContributionRequest.query.filter_by(member_reference=member_ref).first()
        assert contribution is not None and contribution.status=="confirmed"
        entry=FinanceEntry.query.filter_by(reference="COTISATION-"+contribution.reference).first()
        assert entry is not None and entry.member_reference==member_ref
        assert entry.payment_method=="cash"




def test_language_switch_persists_and_translates_public_navigation():
    client = app.test_client()
    response = client.get("/lang/en?next=/")
    assert response.status_code == 302
    page = client.get("/")
    assert page.status_code == 200
    assert b'<html lang="en">' in page.data
    assert b">The party</summary>" in page.data
    assert b">Membership</a>" in page.data


def test_language_switch_supports_lingala_and_rejects_external_redirect():
    client = app.test_client()
    response = client.get("/lang/ln?next=https://example.com")
    assert response.status_code == 302
    assert response.headers["Location"] == "/"
    page = client.get("/")
    assert page.status_code == 200
    assert b'<html lang="ln">' in page.data
    assert "Kokota na parti".encode("utf-8") in page.data


def test_member_forms_render_in_english_and_lingala():
    client = app.test_client()
    client.get("/lang/en?next=/")
    english = client.get("/adhesion")
    assert english.status_code == 200
    assert b"Personal identification" in english.data
    assert b"Place of birth" in english.data
    client.get("/lang/ln?next=/")
    lingala = client.get("/adhesion")
    assert lingala.status_code == 200
    assert "Komimanyisa".encode("utf-8") in lingala.data
    assert "Kombo ya libota".encode("utf-8") in lingala.data


def test_contribution_page_uses_selected_language():
    client = app.test_client()
    client.get("/lang/en?next=/")
    page = client.get("/cotisation")
    assert page.status_code == 200
    assert b"Member identification" in page.data
    assert b"Contribution amount" in page.data



def test_organization_module_translates_statutory_structure_controls(monkeypatch):
    from werkzeug.security import generate_password_hash
    monkeypatch.setenv("ADMIN_USERNAME", "translation-test-admin")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", generate_password_hash("Translation-Test-123!"))
    client = app.test_client()
    _login_admin(client, "translation-test-admin", "Translation-Test-123!")
    client.get("/lang/en?next=/gestion")
    page = client.get("/structures")
    assert page.status_code == 200
    assert b"Party territorial organization" in page.data
    assert b"Add an organizational unit" in page.data
    assert b"Provincial Executive Committee" in page.data


def test_public_homepage_translates_all_primary_sections():
    client = app.test_client()
    client.get("/lang/en?next=/")
    english = client.get("/")
    assert english.status_code == 200
    assert b"WHO ARE WE?" in english.data
    with app.test_request_context("/"):
        from flask import session
        session["language"] = "en"
        assert translate_ui("ESPACE VIDÉO OFFICIEL") == "OFFICIAL VIDEO AREA"
    assert b"INSTITUTIONAL CALENDAR" in english.data
    client.get("/lang/ln?next=/")
    lingala = client.get("/")
    assert lingala.status_code == 200
    assert "TOZALI BANANI?".encode("utf-8") in lingala.data
    assert "MANAKA YA PUNA".encode("utf-8") in lingala.data


def test_member_login_and_password_security_pages_expose_language_selector():
    client = app.test_client()
    client.get("/lang/en?next=/")
    member_login = client.get("/espace-membre/connexion")
    assert member_login.status_code == 200
    assert b"Access my account" in member_login.data
    assert b"Language" in member_login.data


def test_membership_form_submit_button_renders_translated_label():
    client = app.test_client()
    response = client.get("/adhesion")
    assert response.status_code == 200
    assert b"Transmettre ma demande" in response.data
    assert b"{{ tr('Transmettre ma demande') }}" not in response.data


def test_admin_login_has_forgot_password_and_full_width_institutional_footer():
    client = app.test_client()
    response = client.get("/connexion")
    assert response.status_code == 200
    assert b"Mot de passe oubli" in response.data
    assert b'class="login-topbar"' in response.data
    assert b'class="puna-site-footer puna-site-footer--auth"' in response.data
    assert response.data.index(b"</main>") < response.data.index(b'<footer class="puna-site-footer')
    assert b"Developed by Ir Virgile NVEDA" in response.data
    assert b'mailto:nvedamangbauvirgile@gmail.com' in response.data
    assert b'class="puna-auth-language"' in response.data


def test_admin_password_recovery_uses_email_and_invalidates_reset_token(monkeypatch):
    import re
    import secrets
    from urllib.parse import urlparse
    from app import db, AdminUser
    from werkzeug.security import check_password_hash, generate_password_hash

    suffix = secrets.token_hex(5)
    email = f"recovery-{suffix}@example.org"
    with app.app_context():
        account = AdminUser(
            username=f"recovery-admin-{suffix}",
            password_hash=generate_password_hash("Old-PUNA-Password-2026!"),
            role="super_admin",
            active=True,
            email=email
        )
        db.session.add(account)
        db.session.commit()
        account_id = account.id

    sent = {}
    def capture_email(recipient, subject, message, attachment_name, attachment_bytes):
        sent.update(recipient=recipient, subject=subject, message=message)
        return True
    monkeypatch.setattr("app._send_member_email", capture_email)

    client = app.test_client()
    request_page = client.get("/mot-de-passe-oublie")
    assert request_page.status_code == 200
    assert request_page.headers["Cache-Control"] == "no-store, private"
    csrf_token = re.search(rb'name="csrf_token" value="([^"]+)"', request_page.data).group(1).decode()
    response = client.post("/mot-de-passe-oublie", data={"email": email, "csrf_token": csrf_token})
    assert response.status_code == 302
    assert sent["recipient"] == email
    reset_url = re.search(r"http://\S+|https://\S+", sent["message"]).group(0)
    reset_path = urlparse(reset_url).path

    reset_page = client.get(reset_path)
    assert reset_page.status_code == 200
    reset_csrf = re.search(rb'name="csrf_token" value="([^"]+)"', reset_page.data).group(1).decode()
    new_password = "New-PUNA-Password-2026!Secure"
    response = client.post(reset_path, data={
        "new_password": new_password,
        "confirm_password": new_password,
        "csrf_token": reset_csrf
    })
    assert response.status_code == 302
    with app.app_context():
        updated = db.session.get(AdminUser, account_id)
        assert check_password_hash(updated.password_hash, new_password)
        assert updated.must_change_password is False

    # The credential fingerprint in the signed token makes it unusable after reset.
    stale = client.get(reset_path)
    assert stale.status_code == 302
    assert "/mot-de-passe-oublie" in stale.headers["Location"]


def test_admin_password_recovery_does_not_disclose_unknown_email(monkeypatch):
    import re
    sent = []
    monkeypatch.setattr("app._send_member_email", lambda *args, **kwargs: sent.append(args) or True)
    client = app.test_client()
    page = client.get("/mot-de-passe-oublie")
    token = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
    response = client.post("/mot-de-passe-oublie", data={
        "email": "not-registered@example.org",
        "csrf_token": token
    }, follow_redirects=True)
    assert response.status_code == 200
    assert b"Si un compte actif est associ" in response.data
    assert sent == []


def test_membership_form_separates_origin_from_current_residence():
    client = app.test_client()
    response = client.get("/adhesion")
    assert response.status_code == 200
    assert b'name="origin_province"' in response.data
    assert b'name="origin_territory"' in response.data
    assert b'name="origin_commune"' in response.data
    assert b'name="current_locality"' in response.data
    assert b'membership-geography.js' in response.data


def test_members_admin_geographic_pockets_and_filters(monkeypatch):
    import re
    from werkzeug.security import generate_password_hash
    monkeypatch.setenv("ADMIN_USERNAME", "test-admin-geography")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", generate_password_hash("Test-Password-123!"))
    client = app.test_client()
    _login_admin(client, "test-admin-geography", "Test-Password-123!")
    response = client.get("/membres?origin_province=Mongala&residence_province=Kinshasa")
    assert response.status_code == 200
    assert "CLASSEMENT GÉOGRAPHIQUE DES MEMBRES".encode("utf-8") in response.data
    assert b"Province d'origine" in response.data or "Province d’origine".encode("utf-8") in response.data


def test_public_membership_form_does_not_require_captcha_before_domain_setup():
    client = app.test_client()
    response = client.get("/adhesion")
    assert response.status_code == 200
    assert b'g-recaptcha' not in response.data
    assert b'google.com/recaptcha/api.js' not in response.data
    assert b'cf-turnstile' not in response.data


def test_member_card_template_contains_duplex_and_issue_controls():
    from pathlib import Path
    template=Path(app.root_path,"templates","member_card.html").read_text(encoding="utf-8")
    assert "Imprimer recto-verso" in template
    assert "Confirmer la délivrance de la carte" in template
    assert "member-card-qr" in template


def test_custom_admin_permissions_are_granular_and_intendance_has_no_finance_access():
    import secrets
    from app import (db, AdminUser, AdminRole, AdminPermission,
                     AdminRolePermission, AdminUserRole, AdminUserPermission)
    from werkzeug.security import generate_password_hash
    suffix=secrets.token_hex(5)
    role=AdminRole(slug="test_finance_read_"+suffix,name="Test finance read",description="Test")
    user=AdminUser(username="rbac_"+suffix,password_hash=generate_password_hash("Test-Password-123!"),
                   role=role.slug,active=True)
    with app.app_context():
        db.session.add(role)
        db.session.flush()
        permission=AdminPermission.query.filter_by(code="finances.read").first()
        assert permission is not None
        db.session.add(AdminRolePermission(role_id=role.id,permission_id=permission.id))
        db.session.add(user)
        db.session.flush()
        db.session.add(AdminUserRole(user_id=user.id,role_id=role.id,assigned_by="test"))
        db.session.commit()
        user_id=user.id
        intendance=AdminRole.query.filter_by(slug="intendance").first()
        finance_codes={row[0] for row in db.session.query(AdminPermission.code)
            .join(AdminRolePermission,AdminRolePermission.permission_id==AdminPermission.id)
            .filter(AdminRolePermission.role_id==intendance.id,AdminPermission.module=="finances").all()}
        assert not finance_codes
        intendant_user=AdminUser(username="intendant_"+suffix,password_hash=generate_password_hash("Test-Password-123!"),
            role="intendance",active=True)
        db.session.add(intendant_user); db.session.flush()
        db.session.add(AdminUserRole(user_id=intendant_user.id,role_id=intendance.id,assigned_by="test"))
        finance_read=AdminPermission.query.filter_by(code="finances.read").first()
        db.session.add(AdminUserPermission(user_id=intendant_user.id,permission_id=finance_read.id,
            allowed=True,assigned_by="test"))
        db.session.commit()
        intendant_user_id=intendant_user.id

    client=app.test_client()
    with client.session_transaction() as sess:
        sess["admin_authenticated"]=True
        sess["auth_started_at"] = sess["auth_last_activity_at"] = int(__import__("time").time())
        sess["admin_user_id"]=user_id
        sess["admin_username"]="rbac-test"
    page=client.get("/finances")
    assert page.status_code==200
    import re
    token=re.search(rb'name="csrf_token" value="([^"]+)"',page.data).group(1).decode()
    assert client.post("/finances",data={"csrf_token":token}).status_code==403

    with app.app_context():
        permission=AdminPermission.query.filter_by(code="finances.read").first()
        db.session.add(AdminUserPermission(user_id=user_id,permission_id=permission.id,
            allowed=False,assigned_by="test"))
        db.session.commit()
    assert client.get("/finances").status_code==403
    with client.session_transaction() as sess:
        sess["admin_authenticated"]=True
        sess["auth_started_at"] = sess["auth_last_activity_at"] = int(__import__("time").time())
        sess["admin_user_id"]=intendant_user_id
        sess["admin_username"]="intendant-test"
    assert client.get("/finances").status_code==403


def test_media_gallery_upload_publish_and_public_access():
    import io, re, secrets
    from PIL import Image
    from app import db, PartyMedia
    client=app.test_client()
    with client.session_transaction() as sess:
        sess["admin_authenticated"]=True
        sess["auth_started_at"] = sess["auth_last_activity_at"] = int(__import__("time").time())
        sess["admin_username"]="media-test"
        sess["admin_role"]="communication"
    page=client.get("/gestion/medias")
    assert page.status_code==200
    token=re.search(rb'name="csrf_token" value="([^"]+)"',page.data).group(1).decode()
    image_buffer=io.BytesIO()
    Image.new("RGB",(180,120)).save(image_buffer,format="PNG")
    image_buffer.seek(0)
    title="Photo galerie "+secrets.token_hex(4)
    response=client.post("/gestion/medias",data={
        "csrf_token":token,"title":title,"album":"Activités nationales",
        "description":"Photo de test",
        "file":(image_buffer,"photo-test.png","image/png")
    },content_type="multipart/form-data")
    assert response.status_code==302
    with app.app_context():
        item=PartyMedia.query.filter_by(title=title).first()
        assert item is not None and item.media_type=="image"
        assert item.is_public is False and item.thumbnail_data
        media_id=item.id
    assert client.get(f"/medias/{media_id}/fichier").status_code==404
    response=client.post(f"/gestion/medias/{media_id}/publication",data={"csrf_token":token})
    assert response.status_code==302
    assert client.get(f"/medias/{media_id}/fichier").status_code==200
    assert client.get(f"/medias/{media_id}/miniature").status_code==200
    homepage=client.get("/")
    assert homepage.status_code==200
    assert title.encode() in homepage.data

    video_title="Vidéo galerie "+secrets.token_hex(4)
    cover_buffer=io.BytesIO()
    Image.new("RGB",(160,90)).save(cover_buffer,format="PNG")
    cover_buffer.seek(0)
    video_bytes=b"\x00\x00\x00\x18ftypisom"+b"sample-video-content"
    response=client.post("/gestion/medias",data={
        "csrf_token":token,"title":video_title,"album":"Reportages",
        "file":(io.BytesIO(video_bytes),"reportage.mp4","video/mp4"),
        "thumbnail":(cover_buffer,"cover.png","image/png")
    },content_type="multipart/form-data")
    assert response.status_code==302
    with app.app_context():
        video=PartyMedia.query.filter_by(title=video_title).first()
        assert video is not None and video.media_type=="video"
        assert video.thumbnail_data
        video_id=video.id
    response=client.post(f"/gestion/medias/{video_id}/publication",data={"csrf_token":token})
    assert response.status_code==302
    video_response=client.get(f"/medias/{video_id}/fichier")
    assert video_response.status_code==200 and video_response.mimetype=="video/mp4"
    assert client.get(f"/medias/{video_id}/miniature").status_code==200


def test_intendance_can_manage_inventory_but_not_finances():
    import re, secrets
    from app import db, InventoryItem, InventoryMovement
    client=app.test_client()
    with client.session_transaction() as sess:
        sess["admin_authenticated"]=True
        sess["auth_started_at"] = sess["auth_last_activity_at"] = int(__import__("time").time())
        sess["admin_username"]="intendance-test"
        sess["admin_role"]="intendance"
    page=client.get("/gestion/inventaire")
    assert page.status_code==200
    token=re.search(rb'name="csrf_token" value="([^"]+)"',page.data).group(1).decode()
    asset_code="PUNA-INV-TEST-"+secrets.token_hex(4).upper()
    response=client.post("/gestion/inventaire",data={
        "csrf_token":token,"asset_code":asset_code,"name":"Ordinateur de test",
        "category":"Matériel informatique","quantity":"2","condition":"bon",
        "province":"Kinshasa","location":"Siège national","custodian":"Service Intendance"
    })
    assert response.status_code==302
    with app.app_context():
        item=InventoryItem.query.filter_by(asset_code=asset_code).first()
        assert item is not None and item.quantity==2
        item_id=item.id
    response=client.post(f"/gestion/inventaire/{item_id}/mouvement",data={
        "csrf_token":token,"movement_type":"affectation","quantity":"2",
        "to_location":"Bureau administratif","responsible":"Agent de garde","note":"Affectation initiale"
    })
    assert response.status_code==302
    with app.app_context():
        item=db.session.get(InventoryItem,item_id)
        movement=InventoryMovement.query.filter_by(item_id=item_id,movement_type="affectation").first()
        assert item.location=="Bureau administratif"
        assert movement is not None
    assert client.get("/finances").status_code==403


def test_admin_territorial_scopes_limit_member_records_and_unit_descendants():
    import secrets
    from app import (db, AdminUser, AdminUserScope, OrganizationalUnit,
                     MembershipApplication, _admin_scope_allows_member,
                     _admin_scope_allows_unit, _admin_scope_member_query)
    suffix = secrets.token_hex(4)
    with app.app_context():
        account = AdminUser(username="scope-"+suffix, password_hash="unused", role="secretariat", active=True)
        province_unit = OrganizationalUnit(name="Fédération test "+suffix, level="federation", province="Kinshasa", active=True)
        db.session.add_all([account, province_unit]); db.session.flush()
        child = OrganizationalUnit(name="Section test "+suffix, level="section", province="Kinshasa", parent_id=province_unit.id, active=True)
        db.session.add(child); db.session.flush()
        allowed = MembershipApplication(reference="PUNA-SCOPE-A-"+suffix, first_name="A", last_name="Autorisé", email="a"+suffix+"@example.org", phone="+243000000001", province="Kinshasa", city="Kinshasa", federation=province_unit.name, category="effectif", consent=True, status="approved")
        denied = MembershipApplication(reference="PUNA-SCOPE-B-"+suffix, first_name="B", last_name="Refusé", email="b"+suffix+"@example.org", phone="+243000000002", province="Kinshasa", city="Kinshasa", federation="Autre fédération", category="effectif", consent=True, status="approved")
        db.session.add_all([allowed, denied])
        db.session.add(AdminUserScope(user_id=account.id, scope_type="unit", unit_id=province_unit.id, assigned_by="test"))
        db.session.commit()
        with app.test_request_context("/"):
            from flask import session
            session["admin_user_id"] = account.id
            session["admin_authenticated"] = True
            session["auth_started_at"] = session["auth_last_activity_at"] = int(__import__("time").time())
            assert _admin_scope_allows_unit(child.id)
            assert _admin_scope_allows_member(allowed)
            assert not _admin_scope_allows_member(denied)
            visible = _admin_scope_member_query(MembershipApplication.query.filter(MembershipApplication.reference.in_([allowed.reference, denied.reference]))).all()
            assert [m.reference for m in visible] == [allowed.reference]
        AdminUserScope.query.filter_by(user_id=account.id).delete(synchronize_session=False)
        db.session.delete(allowed); db.session.delete(denied); db.session.delete(child)
        db.session.delete(province_unit); db.session.delete(account); db.session.commit()


def test_inactive_official_portrait_is_not_public():
    import secrets
    from app import db, PartyOfficial
    suffix=secrets.token_hex(4)
    with app.app_context():
        official=PartyOfficial(full_name="Responsable test "+suffix,title="Test",
            active=False,portrait_data=b"\xff\xd8\xfftest",portrait_mimetype="image/jpeg")
        db.session.add(official); db.session.commit()
        official_id=official.id
    response=app.test_client().get(f"/responsables/{official_id}/portrait")
    assert response.status_code==404
    with app.app_context():
        official=db.session.get(PartyOfficial,official_id)
        db.session.delete(official); db.session.commit()


def test_member_password_recovery_uses_individual_email_link_and_invalidates_token(monkeypatch):
    import re, secrets
    from urllib.parse import urlparse
    from app import db, MembershipApplication, MemberAccount, MemberPermission
    from werkzeug.security import check_password_hash, generate_password_hash

    suffix = secrets.token_hex(5)
    email = f"member-recovery-{suffix}@example.org"
    reference = "PUNA-REC-" + suffix.upper()
    member_number = "PUNA-M-REC-" + suffix.upper()
    with app.app_context():
        member = MembershipApplication(
            reference=reference, first_name="Membre", last_name="Récupération",
            email=email, phone="+243000000001", province="Kinshasa", city="Kinshasa",
            category="effectif", consent=True, status="approved", member_number=member_number
        )
        db.session.add(member)
        db.session.flush()
        account = MemberAccount(
            member_reference=reference, username=member_number,
            password_hash=generate_password_hash("AncienMotDePasseTest!"),
            must_change_password=False, active=True
        )
        db.session.add(account)
        db.session.flush()
        db.session.add(MemberPermission(account_id=account.id))
        db.session.commit()
        account_id = account.id

    sent = {}
    def capture_email(recipient, subject, message, attachment_name, attachment_bytes):
        sent.update(recipient=recipient, subject=subject, message=message)
        return True
    monkeypatch.setattr("app._send_member_email", capture_email)

    client = app.test_client()
    page = client.get("/espace-membre/mot-de-passe-oublie")
    assert page.status_code == 200
    csrf_token = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
    response = client.post("/espace-membre/mot-de-passe-oublie", data={
        "email": email, "csrf_token": csrf_token
    })
    assert response.status_code == 302
    assert sent["recipient"] == email
    reset_url = re.search(r"http://\S+|https://\S+", sent["message"]).group(0)
    reset_path = urlparse(reset_url).path

    reset_page = client.get(reset_path)
    assert reset_page.status_code == 200
    reset_csrf = re.search(rb'name="csrf_token" value="([^"]+)"', reset_page.data).group(1).decode()
    new_password = "NouveauMotDePasseMembre2026!"
    response = client.post(reset_path, data={
        "new_password": new_password, "confirm_password": new_password,
        "csrf_token": reset_csrf
    })
    assert response.status_code == 302
    with app.app_context():
        updated = db.session.get(MemberAccount, account_id)
        assert check_password_hash(updated.password_hash, new_password)
        assert updated.must_change_password is False

    stale = client.get(reset_path)
    assert stale.status_code == 302
    assert "/espace-membre/mot-de-passe-oublie" in stale.headers["Location"]



def test_member_login_is_throttled_after_five_failed_attempts():
    import re, secrets, hashlib
    from app import db, AuditLog

    email = "throttle-" + secrets.token_hex(5) + "@example.org"
    with app.test_request_context("/espace-membre/connexion", environ_base={"REMOTE_ADDR": "127.0.0.1"}):
        throttle_key = hashlib.sha256((email + "|127.0.0.1").encode("utf-8")).hexdigest()

    client = app.test_client()
    page = client.get("/espace-membre/connexion")
    token_match = re.search(rb'name="csrf_token" value="([^"]+)"', page.data)
    assert token_match
    csrf_token = token_match.group(1).decode()

    for _ in range(5):
        response = client.post("/espace-membre/connexion", data={
            "email": email, "password": "mot-de-passe-incorrect", "csrf_token": csrf_token
        })
        assert response.status_code == 200

    blocked = client.post("/espace-membre/connexion", data={
        "email": email, "password": "mot-de-passe-incorrect", "csrf_token": csrf_token
    })
    assert blocked.status_code == 429
    assert b"15 minutes" in blocked.data

    with app.app_context():
        AuditLog.query.filter_by(actor=throttle_key, action="échec connexion membre",
                                 entity="auth_membre").delete(synchronize_session=False)
        db.session.commit()


def _assert_shared_interface(response):
    """All main layouts use the same screen-only UI rules and non-blocking loader."""
    assert response.data.count(b'puna-ui-accessible.css') == 1
    assert response.data.count(b'id="puna-loading-screen"') == 1
    assert b'id="puna-loading-screen" hidden' in response.data
    assert b'puna-emblem-leopard.svg' in response.data
    assert b'role="progressbar"' in response.data
    assert b'puna-leopard-run.svg' not in response.data


def test_shared_ui_on_public_and_auth_pages():
    client = app.test_client()
    for path in ("/", "/adhesion", "/connexion", "/espace-membre/connexion"):
        response = client.get(path)
        assert response.status_code == 200, path
        _assert_shared_interface(response)


def test_loader_uses_exact_official_logo_pixels_and_screen_only_rules():
    from pathlib import Path
    from xml.etree import ElementTree as ET
    import base64
    static = Path(app.root_path) / "static"
    asset = ET.parse(static / "puna-emblem-leopard.svg")
    node = asset.find(".//{http://www.w3.org/2000/svg}image")
    assert node is not None
    embedded = node.attrib["{http://www.w3.org/1999/xlink}href"]
    assert base64.b64decode(embedded.split(",", 1)[1]) == (static / "puna-logo.jpg").read_bytes()
    assert node.attrib["clip-path"] == "url(#emblem-animal)"
    css = (static / "puna-ui-accessible.css").read_text()
    assert "@media screen" in css
    loader = (static / "puna-loader.css").read_text()
    assert "#puna-loading-screen[hidden]{display:none!important}" in loader
    assert "@media(prefers-reduced-motion:reduce)" in loader


def test_interface_color_pairs_have_accessible_text_contrast():
    def luminance(color):
        channels = [int(color[i:i+2], 16) / 255 for i in (1, 3, 5)]
        linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in channels]
        return sum(a * b for a, b in zip(linear, (.2126, .7152, .0722)))
    for foreground, background in [
        ("#142544", "#ffffff"), ("#455a75", "#ffffff"),
        ("#ffffff", "#123b9b"), ("#142544", "#f5ce44"),
        ("#145b39", "#e9f7ee"), ("#971f37", "#fff0f2"),
        ("#795000", "#fff5d9"), ("#785000", "#ffffff"),
        ("#ffe393", "#102b67"), ("#495b73", "#e3e9f1"),
    ]:
        a, b = sorted((luminance(foreground), luminance(background)))
        assert (b + .05) / (a + .05) >= 4.5, (foreground, background)

def test_public_footer_installation_assets():
    import json
    from io import BytesIO
    from PIL import Image
    client = app.test_client()
    home = client.get("/")
    assert home.data.count(b'id="puna-install"') == 1
    assert b'/static/puna.webmanifest' in home.data
    assert b'/static/puna-install.js' in home.data
    manifest = json.loads(client.get("/static/puna.webmanifest").data)
    assert manifest["start_url"] == "/" and manifest["display"] == "standalone"
    for icon in manifest["icons"]:
        response = client.get(icon["src"])
        assert response.mimetype == "image/png"
        assert Image.open(BytesIO(response.data)).size == tuple(map(int, icon["sizes"].split("x")))
    assert client.get("/puna-icon/999.png").status_code == 404
    assert b"respondWith" in client.get("/puna-sw.js").data
    shortcut = client.get("/raccourci-puna.url")
    assert "attachment" in shortcut.headers["Content-Disposition"]
    assert b"URL=https://punardc.org/" in shortcut.data
