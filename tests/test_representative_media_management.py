"""Regression checks for persistent representative order and media lifecycle."""
import io
import re
import uuid
from PIL import Image
from app import app, db, PartyOfficial, PartyMedia


def _admin():
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["admin_authenticated"] = True
        sess["admin_role"] = "super_admin"
        sess["admin_username"] = "representative-test"
        sess["auth_started_at"] = sess["auth_last_activity_at"] = int(__import__("time").time())
    return client


def _token(client, path):
    page = client.get(path)
    assert page.status_code == 200
    return re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()


def _photo():
    raw = io.BytesIO()
    Image.new("RGB", (240, 300), "#285aa5").save(raw, "JPEG")
    raw.seek(0)
    return raw


def test_all_representatives_and_stable_positions():
    client = _admin()
    client.get("/")
    suffix = uuid.uuid4().hex[:8]
    names = ["Z Test " + suffix, "A Test " + suffix, "B Test " + suffix]
    token = _token(client, "/responsables")
    ids = []
    try:
        for name in names:
            response = client.post("/responsables", data={
                "csrf_token": token, "full_name": name, "title": "Test",
                "portrait": (_photo(), "portrait.jpg")
            })
            assert response.status_code == 302
            with app.app_context():
                ids.append(PartyOfficial.query.filter_by(full_name=name).one().id)
        with app.app_context():
            ranks = [db.session.get(PartyOfficial, i).sort_order for i in ids]
        assert ranks == sorted(ranks) and len(set(ranks)) == 3
        html = client.get("/").get_data(as_text=True)
        grid = html.split('id="representants"', 1)[1].split('</section>', 1)[0]
        assert all(name in grid for name in names)
        assert [grid.index(name) for name in names] == sorted(grid.index(name) for name in names)
        assert "data-image-editor" in client.get("/responsables").get_data(as_text=True)
        assert client.post(f"/gestion/responsables/{ids[2]}/ordre", data={
            "csrf_token": token, "direction": "up"
        }).status_code == 302
        with app.app_context():
            assert db.session.get(PartyOfficial, ids[2]).sort_order == ranks[1]
            assert db.session.get(PartyOfficial, ids[1]).sort_order == ranks[2]
        old_id = ids[0]
        assert client.get(f"/responsables/{old_id}/portrait").status_code == 200
        assert client.post(f"/gestion/responsables/{old_id}/portrait/supprimer", data={
            "csrf_token": token
        }).status_code == 400
        assert client.post(f"/gestion/responsables/{old_id}/portrait/supprimer", data={
            "csrf_token": token, "confirm_delete": "yes"
        }).status_code == 302
        assert client.get(f"/responsables/{old_id}/portrait").status_code == 404
        with app.app_context():
            item = db.session.get(PartyOfficial, old_id)
            assert item.portrait_data is None and not item.portrait_url
            assert item.active and item.sort_order == ranks[0]
        assert names[0] in client.get("/").get_data(as_text=True)
        assert app.test_client().post(f"/gestion/responsables/{old_id}/portrait/supprimer").status_code != 200
    finally:
        with app.app_context():
            for id in ids:
                item = db.session.get(PartyOfficial, id)
                if item: db.session.delete(item)
            db.session.commit()


def test_gallery_archives_restore_replace_then_purge():
    client = _admin()
    token = _token(client, "/gestion/medias")
    title = "Gallery test " + uuid.uuid4().hex
    id = None
    try:
        response = client.post("/gestion/medias", data={
            "csrf_token": token, "title": title, "files": (_photo(), "photo.jpg")
        })
        assert response.status_code == 302
        with app.app_context():
            id = PartyMedia.query.filter_by(title=title).one().id
        for action in ("publication", "archiver", "restaurer"):
            assert client.post(f"/gestion/medias/{id}/{action}", data={"csrf_token":token}).status_code == 302
        assert client.get(f"/medias/{id}/fichier").status_code == 404
        assert client.post(f"/gestion/medias/{id}/modifier", data={
            "csrf_token": token, "title": title, "replacement": (_photo(), "recadre.jpg")
        }).status_code == 302
        with app.app_context():
            item = db.session.get(PartyMedia,id)
            assert item.filename == "recadre.jpg" and not item.is_public and not item.is_archived
        assert client.post(f"/gestion/medias/{id}/supprimer", data={"csrf_token": token}).status_code == 400
        assert client.post(f"/gestion/medias/{id}/supprimer", data={"csrf_token": token,"confirm_delete":"yes"}).status_code == 302
        with app.app_context():
            assert db.session.get(PartyMedia,id) is None
    finally:
        if id:
            with app.app_context():
                item = db.session.get(PartyMedia,id)
                if item: db.session.delete(item); db.session.commit()
