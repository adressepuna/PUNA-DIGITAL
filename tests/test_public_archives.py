from app import app


def test_public_directory_and_gallery():
    client = app.test_client()
    for path in ("/representants", "/galerie", "/galerie?type=video&album=__nonexistent__", "/galerie?page=2"):
        response = client.get(path)
        assert response.status_code == 200
    assert b"Voir tous les repr" in client.get("/").data
    assert b"Voir toute la galerie" in client.get("/").data
    assert b"Aucun m" in client.get("/galerie?type=video&album=__nonexistent__").data
