from app import app

def test_public_homepage_loads():
    client = app.test_client()
    response = client.get("/")
    assert response.status_code == 200
    assert b"PARTI DE L" in response.data
    assert b"Nous contacter" in response.data

def test_dashboard_loads():
    client = app.test_client()
    response = client.get("/gestion")
    assert response.status_code == 200
    assert b"PUNA DIGITAL" in response.data

def test_module_pages_load():
    client = app.test_client()
    for path in ["/structures", "/membres", "/responsables", "/activites",
                 "/actualites", "/documents", "/finances", "/administration"]:
        assert client.get(path).status_code == 200
