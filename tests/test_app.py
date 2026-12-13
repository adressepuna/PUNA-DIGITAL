from app import app

def test_public_homepage_loads():
    client = app.test_client()
    response = client.get("/")
    assert response.status_code == 200
    assert b"PARTI DE L" in response.data
    assert b"Nous contacter" in response.data

def test_dashboard_requires_login():
    client = app.test_client()
    response = client.get("/gestion")
    assert response.status_code == 302
    assert "/connexion" in response.headers["Location"]


def test_admin_login_and_protected_dashboard(monkeypatch):
    import re
    from werkzeug.security import generate_password_hash
    monkeypatch.setenv("ADMIN_USERNAME", "test-admin")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", generate_password_hash("Test-Password-123!"))
    client = app.test_client()
    page = client.get("/connexion")
    token = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
    response = client.post("/connexion", data={
        "username": "test-admin", "password": "Test-Password-123!", "csrf_token": token
    })
    assert response.status_code == 302
    response = client.get("/gestion")
    assert response.status_code == 200
    assert b"PUNA DIGITAL" in response.data

def test_module_pages_load(monkeypatch):
    import re
    from werkzeug.security import generate_password_hash
    monkeypatch.setenv("ADMIN_USERNAME", "test-admin")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", generate_password_hash("Test-Password-123!"))
    client = app.test_client()
    page = client.get("/connexion")
    token = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
    client.post("/connexion", data={
        "username": "test-admin", "password": "Test-Password-123!", "csrf_token": token
    })
    for path in ["/structures", "/membres", "/responsables", "/activites",
                 "/actualites", "/documents", "/finances", "/administration"]:
        assert client.get(path).status_code == 200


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
