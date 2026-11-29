"""Фото профиля: загрузка, проверка формата и размера, GIF только для Premium, отдача с кэшем, удаление."""
import io

import premium
from db import get_db

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 2000 + b"\xff\xd9"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 500
GIF = b"GIF89a" + b"\x00" * 800


def upload(client, data, name="a.jpg"):
    return client.post("/profile/avatar", data={"avatar": (io.BytesIO(data), name)},
                       content_type="multipart/form-data", headers={"Accept": "application/json"})


def me(app):
    with app.app_context():
        return get_db().execute("SELECT id, avatar_v FROM users WHERE email = 'client@kbtu.kz'").fetchone()


def test_upload_and_serve(app, as_client):
    r = upload(as_client, JPEG)
    assert r.status_code == 200 and r.get_json()["ok"]
    user = me(app)
    assert user["avatar_v"]
    img = as_client.get(f"/avatar/{user['id']}?v={user['avatar_v']}")
    assert img.status_code == 200 and img.data == JPEG and img.mimetype == "image/jpeg"
    assert "immutable" in img.headers["Cache-Control"] and img.headers["X-Content-Type-Options"] == "nosniff"
    # фото показывается вместо инициалов: в шапке, в рейтинге
    html = as_client.get("/leaderboard").get_data(as_text=True)
    assert f"/avatar/{user['id']}?v={user['avatar_v']}" in html


def test_new_photo_changes_link(app, as_client):
    upload(as_client, JPEG)
    v1 = me(app)["avatar_v"]
    upload(as_client, PNG, "b.png")
    v2 = me(app)["avatar_v"]
    assert v1 != v2  # старая картинка не залипает в кэше браузера


def test_rejects_non_images_and_big_files(app, as_client):
    assert upload(as_client, b"<svg onload=alert(1)>", "x.svg").status_code == 400
    assert upload(as_client, b"hello", "x.jpg").status_code == 400
    big = b"\xff\xd8\xff\xe0" + b"\x00" * (301 * 1024)
    assert upload(as_client, big).status_code == 400
    assert me(app)["avatar_v"] is None


def test_gif_only_for_premium(app, as_client):
    r = upload(as_client, GIF, "a.gif")
    assert r.status_code == 400 and "Premium" in r.get_json()["message"]
    with app.app_context():
        premium.activate(get_db(), me(app)["id"], "month", "4242")
    assert upload(as_client, GIF, "a.gif").status_code == 200
    user = me(app)
    assert as_client.get(f"/avatar/{user['id']}?v=x").mimetype == "image/gif"


def test_delete_photo(app, as_client):
    upload(as_client, JPEG)
    uid = me(app)["id"]
    as_client.post("/profile/avatar/delete")
    assert me(app)["avatar_v"] is None
    assert as_client.get(f"/avatar/{uid}").status_code == 404


def test_avatar_needs_login(app, client):
    assert client.get("/avatar/1").status_code == 302


def test_avatar_roundtrip_over_turso(tmp_path, monkeypatch):
    """В продакшене фото лежат в Turso: проверяем двоичные данные по тому же протоколу."""
    import seed
    import turso
    from app import create_app
    from test_features import FakeTurso
    monkeypatch.setattr(turso, "_session", FakeTurso(str(tmp_path / "r.db")))
    app = create_app({"TESTING": True, "WTF_CSRF_ENABLED": False, "RATELIMIT_ENABLED": False,
                      "TURSO_DATABASE_URL": "libsql://fake.turso.io", "TURSO_AUTH_TOKEN": "t"})
    with app.app_context():
        seed.seed_if_empty(get_db())
    c = app.test_client()
    c.post("/login", data={"email": "client@kbtu.kz", "password": "Client12345"})
    assert upload(c, JPEG).status_code == 200
    with app.app_context():
        u = get_db().execute("SELECT id, avatar_v FROM users WHERE email = 'client@kbtu.kz'").fetchone()
    assert c.get(f"/avatar/{u['id']}?v={u['avatar_v']}").data == JPEG
