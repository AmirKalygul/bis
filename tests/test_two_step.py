"""Двухэтапный вход — по желанию: выключен у всех, пока человек сам не включит его в профиле.
Если включил: верный пароль ещё не вход, нужен код из письма."""
import re

import pytest

import mailer
import seed
from app import create_app
from db import get_db

CLIENT = ("client@kbtu.kz", "Client12345")
ADMIN = ("admin@kbtu.kz", "Admin12345")
TRAINER = ("trainer@kbtu.kz", "Trainer12345")


def make_app(tmp_path, enabled=()):
    app = create_app({
        "DATABASE": str(tmp_path / "test.db"),
        "TESTING": True,
        "WTF_CSRF_ENABLED": False,
        "RATELIMIT_ENABLED": False,
        "TURSO_DATABASE_URL": "",
    })
    with app.app_context():
        seed.seed_if_empty(get_db())
        for email in enabled:
            get_db().execute("UPDATE users SET two_step = 1 WHERE email = ?", (email,))
    return app


@pytest.fixture()
def app(tmp_path):
    """Клиент и админ включили двухэтапный вход, тренер — нет."""
    return make_app(tmp_path, enabled=(CLIENT[0], ADMIN[0]))


@pytest.fixture()
def plain_app(tmp_path):
    """Никто ничего не включал: так выглядит база по умолчанию."""
    return make_app(tmp_path)


@pytest.fixture()
def plain_client(plain_app):
    return plain_app.test_client()


@pytest.fixture(autouse=True)
def clean_outbox():
    mailer.outbox.clear()


def password_step(client, creds=CLIENT):
    return client.post("/login", data={"email": creds[0], "password": creds[1]})


def last_code():
    return re.search(r"\b(\d{6})\b", mailer.outbox[-1]["text"]).group(1)


def wrong(code):
    return "000000" if code != "000000" else "111111"


def logged_in(client):
    return client.get("/").status_code == 200


def full_login(client, creds=CLIENT):
    password_step(client, creds)
    client.post("/login/verify", data={"code": last_code()})
    assert logged_in(client)
    mailer.outbox.clear()


def flag(app, email=CLIENT[0]):
    with app.app_context():
        return get_db().execute("SELECT two_step FROM users WHERE email = ?", (email,)).fetchone()[0]


# ---------- по умолчанию выключено ----------
def test_off_by_default_password_is_enough(plain_app, plain_client):
    r = password_step(plain_client)
    assert r.headers["Location"].endswith("/") and not mailer.outbox
    assert logged_in(plain_client) and flag(plain_app) == 0


def test_user_who_did_not_enable_is_not_asked_for_code(client):
    r = password_step(client, TRAINER)  # в этой базе включили только клиент и админ
    assert r.headers["Location"].endswith("/") and not mailer.outbox
    assert logged_in(client)


def test_new_accounts_start_with_it_off(plain_app):
    with plain_app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM users WHERE two_step <> 0").fetchone()[0] == 0


def test_old_database_gets_the_column(plain_app):
    import db
    with plain_app.app_context():
        conn = get_db()
        conn.execute("ALTER TABLE users DROP COLUMN two_step")
        db.migrate(conn)
        assert conn.execute("SELECT COUNT(*) FROM users WHERE two_step = 0").fetchone()[0] > 0


# ---------- включение в профиле ----------
def test_profile_offers_to_enable(plain_client):
    password_step(plain_client)
    html = plain_client.get("/profile").get_data(as_text=True)
    assert "/profile/two-step/start" in html and "data-code-inputs" not in html


def test_enabling_needs_the_emailed_code(plain_app, plain_client):
    password_step(plain_client)
    plain_client.post("/profile/two-step/start")
    assert len(mailer.outbox) == 1 and mailer.outbox[0]["to"] == "client@kbtu.kz"
    code = last_code()
    assert code in mailer.outbox[0]["subject"]
    assert flag(plain_app) == 0  # одно нажатие кнопки не включает
    assert "data-code-inputs" in plain_client.get("/profile").get_data(as_text=True)

    plain_client.post("/profile/two-step/confirm", data={"code": wrong(code)})
    assert flag(plain_app) == 0
    plain_client.post("/profile/two-step/confirm", data={"code": code})
    assert flag(plain_app) == 1


def test_after_enabling_login_asks_for_code(plain_app, plain_client):
    password_step(plain_client)
    plain_client.post("/profile/two-step/start")
    plain_client.post("/profile/two-step/confirm", data={"code": last_code()})
    mailer.outbox.clear()
    other = plain_app.test_client()
    r = password_step(other)
    assert r.headers["Location"].endswith("/login/verify") and not logged_in(other)
    other.post("/login/verify", data={"code": last_code()})
    assert logged_in(other)


def test_enable_attempts_are_limited(plain_app, plain_client):
    password_step(plain_client)
    plain_client.post("/profile/two-step/start")
    code = last_code()
    for _ in range(5):
        plain_client.post("/profile/two-step/confirm", data={"code": wrong(code)})
    plain_client.post("/profile/two-step/confirm", data={"code": code})
    assert flag(plain_app) == 0


def test_enable_code_expires(plain_app, plain_client):
    password_step(plain_client)
    plain_client.post("/profile/two-step/start")
    with plain_app.app_context():
        get_db().execute("UPDATE two_step_codes SET expires_at = '2000-01-01 00:00:00'")
    plain_client.post("/profile/two-step/confirm", data={"code": last_code()})
    assert flag(plain_app) == 0


def test_confirm_without_request_does_nothing(plain_app, plain_client):
    password_step(plain_client)
    plain_client.post("/profile/two-step/confirm", data={"code": "123456"})
    assert flag(plain_app) == 0


def test_start_is_throttled(plain_client):
    password_step(plain_client)
    plain_client.post("/profile/two-step/start")
    plain_client.post("/profile/two-step/start")
    assert len(mailer.outbox) == 1


def test_setup_endpoints_need_login(plain_client):
    for path in ("start", "confirm", "disable"):
        r = plain_client.post(f"/profile/two-step/{path}")
        assert r.status_code == 302 and r.headers["Location"].endswith("/login")


# ---------- выключение ----------
def test_disabling_needs_the_password(app, client):
    full_login(client)
    html = client.get("/profile").get_data(as_text=True)
    assert "/profile/two-step/disable" in html
    client.post("/profile/two-step/disable", data={"password": "wrong-password"})
    assert flag(app) == 1
    client.post("/profile/two-step/disable", data={"password": CLIENT[1]})
    assert flag(app) == 0
    other = app.test_client()
    assert password_step(other).headers["Location"].endswith("/") and logged_in(other)


# ---------- сам второй шаг входа ----------
def test_password_alone_does_not_log_in(client):
    r = password_step(client)
    assert r.status_code == 302 and r.headers["Location"].endswith("/login/verify")
    assert not logged_in(client)
    assert client.get("/").headers["Location"].endswith("/login")


def test_code_is_emailed_to_the_user(client):
    password_step(client)
    assert len(mailer.outbox) == 1
    mail = mailer.outbox[0]
    assert mail["to"] == "client@kbtu.kz" and last_code() in mail["subject"]
    assert last_code() in mail["html"]


def test_correct_code_logs_in(client):
    password_step(client)
    r = client.post("/login/verify", data={"code": last_code()})
    assert r.status_code == 302 and r.headers["Location"].endswith("/")
    assert logged_in(client)


def test_code_with_spaces_is_accepted(client):
    password_step(client)
    code = last_code()
    client.post("/login/verify", data={"code": f"{code[:3]} {code[3:]}"})
    assert logged_in(client)


def test_wrong_password_sends_no_email(client):
    r = password_step(client, (CLIENT[0], "nope-nope-nope"))
    assert r.status_code == 200 and not mailer.outbox
    assert client.get("/login/verify").headers["Location"].endswith("/login")


def test_wrong_code_rejected(client):
    password_step(client)
    client.post("/login/verify", data={"code": wrong(last_code())})
    assert not logged_in(client)


def test_attempts_are_limited_even_for_the_right_code(client):
    password_step(client)
    code = last_code()
    for _ in range(5):
        client.post("/login/verify", data={"code": wrong(code)})
    client.post("/login/verify", data={"code": code})
    assert not logged_in(client)


def test_expired_code_rejected(app, client):
    password_step(client)
    with app.app_context():
        get_db().execute("UPDATE login_codes SET expires_at = '2000-01-01 00:00:00'")
    client.post("/login/verify", data={"code": last_code()})
    assert not logged_in(client)


def test_verify_without_password_step_redirects_to_login(client):
    for method in (client.get, client.post):
        assert method("/login/verify").headers["Location"].endswith("/login")
    assert client.post("/login/resend").headers["Location"].endswith("/login")


def test_code_is_single_use(app, client):
    password_step(client)
    code = last_code()
    client.post("/login/verify", data={"code": code})
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM login_codes").fetchone()[0] == 0
    other = app.test_client()  # тот же код в другом браузере без шага с паролем
    r = other.post("/login/verify", data={"code": code})
    assert r.headers["Location"].endswith("/login") and not logged_in(other)


def test_code_of_one_user_does_not_work_for_another(app, client):
    password_step(client)
    victim_code = last_code()
    other = app.test_client()
    password_step(other, ADMIN)
    other.post("/login/verify", data={"code": victim_code})
    assert not logged_in(other)
    other.post("/login/verify", data={"code": last_code()})
    assert logged_in(other)


def test_code_is_stored_hashed(app, client):
    password_step(client)
    with app.app_context():
        stored = get_db().execute("SELECT code_hash FROM login_codes").fetchone()[0]
    assert last_code() not in stored and len(stored) == 64


def test_repeated_password_entry_does_not_spam_emails(client):
    for _ in range(3):
        password_step(client)
    assert len(mailer.outbox) == 1


def test_resend_is_throttled_then_replaces_old_code(app, client):
    password_step(client)
    old = last_code()
    client.post("/login/resend")
    assert len(mailer.outbox) == 1  # раньше чем через 2 минуты нового письма нет
    with app.app_context():
        get_db().execute("UPDATE login_codes SET sent_at = '2000-01-01 00:00:00'")
    client.post("/login/resend")
    assert len(mailer.outbox) == 2
    new = last_code()
    if new != old:  # шанс совпадения 1 из миллиона
        client.post("/login/verify", data={"code": old})
        assert not logged_in(client)
    client.post("/login/verify", data={"code": new})
    assert logged_in(client)


def test_verify_page_renders(client):
    password_step(client)
    html = client.get("/login/verify").get_data(as_text=True)
    assert "client@kbtu.kz" in html and "data-code-inputs" in html


# ---------- общий рубильник и прочее ----------
def test_master_switch_turns_it_off_for_everyone(app, client):
    app.config["TWO_STEP_LOGIN"] = False
    r = password_step(client)  # у клиента включено, но рубильник выше
    assert r.headers["Location"].endswith("/") and not mailer.outbox
    assert logged_in(client)
    assert "/profile/two-step/start" not in client.get("/profile").get_data(as_text=True)
    assert client.post("/profile/two-step/start").status_code == 404


def test_unverified_account_still_confirms_email_first(app, client):
    from werkzeug.security import generate_password_hash
    with app.app_context():
        get_db().execute("INSERT INTO users (name, email, password_hash, email_verified) "
                         "VALUES ('Old', 'old@kbtu.kz', ?, 0)", (generate_password_hash("12345678"),))
    r = client.post("/login", data={"email": "old@kbtu.kz", "password": "12345678"})
    assert r.headers["Location"].endswith("/register/confirm")
