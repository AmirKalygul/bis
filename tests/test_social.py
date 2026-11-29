"""Друзья, сообщения, дуэли, заморозка серии, премиальная косметика и статистика, автопродление расписания."""
import re
from datetime import date, datetime, timedelta

import pytest

import booking
import game
import premium
import userpage
from conftest import login
from db import get_db


def make_user(app, name, email, role="client"):
    with app.app_context():
        c = get_db()
        c.execute("INSERT INTO users (name, email, password_hash, role, email_verified, handle) "
                  "VALUES (?, ?, ?, ?, 1, ?)",
                  (name, email, "x", role, email.split("@")[0].replace("-", "")))
        return c.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()[0]


def uid(app, email):
    with app.app_context():
        return get_db().execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()[0]


def as_user(app, user_id):
    c = app.test_client()
    with c.session_transaction() as s:
        s["user_id"] = user_id
    return c


def befriend(app, a, b):
    with app.app_context():
        get_db().execute("INSERT INTO friendships (requester_id, addressee_id, status) VALUES (?, ?, 'accepted')", (a, b))


# ---------- Turso: регрессия падения фильтров ----------
def test_turso_drops_unused_named_params():
    import turso
    st = turso._stmt("SELECT :a, :b", {"a": 1, "b": 2, "unused": 3})
    assert [x["name"] for x in st["named_args"]] == [":a", ":b"]


def test_schedule_filters_work_on_strict_turso(tmp_path, monkeypatch):
    """Раньше любой фильтр (зал, тип, день) давал 500: Turso отклонял лишний параметр :today."""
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
    login(c, "client@kbtu.kz", "Client12345")
    day = (date.today() + timedelta(days=1)).isoformat()
    for url in ("/", "/?hall=1", f"/?type=1&day={day}", f"/?hall=2&trainer=2&free=1&day={day}", "/friends",
                "/messages", "/leaderboard?tab=friends", "/profile", "/stats"):
        assert c.get(url).status_code == 200, url


# ---------- расписание продлевается само ----------
def test_schedule_extends_itself_and_respects_cancellations(app, as_client):
    import seed
    with app.app_context():
        c = get_db()
        last = c.execute("SELECT MAX(substr(starts_at, 1, 10)) FROM slots").fetchone()[0]
        assert last == (date.today() + timedelta(days=7)).isoformat()
        far = (date.today() + timedelta(days=9)).isoformat()
    as_client.get("/")  # первое открытие расписания за день продлевает его
    with app.app_context():
        c = get_db()
        assert c.execute("SELECT MAX(substr(starts_at, 1, 10)) FROM slots").fetchone()[0] == \
            (date.today() + timedelta(days=seed.SCHEDULE_DAYS)).isoformat()
        n = c.execute("SELECT COUNT(*) FROM slots").fetchone()[0]
        sid = c.execute("SELECT id FROM slots WHERE substr(starts_at, 1, 10) = ? LIMIT 1", (far,)).fetchone()[0]
        c.execute("UPDATE slots SET status = 'cancelled' WHERE id = ?", (sid,))
        seed._extended.clear()
        assert seed.ensure_schedule(c, key="again") == 0  # ничего не дублирует и не воскрешает
        assert c.execute("SELECT COUNT(*) FROM slots").fetchone()[0] == n


# ---------- друзья ----------
def test_friend_request_accept_and_remove(app, as_client):
    other = make_user(app, "Айгерим Тест", "aigerim.test@kbtu.kz")
    me = uid(app, "client@kbtu.kz")
    # поиск по кириллице без учёта регистра
    html = as_client.get("/friends/search?q=айгер").get_data(as_text=True)
    assert "Айгерим Тест" in html and f"/friends/add/{other}" in html
    as_client.post(f"/friends/add/{other}")
    with app.app_context():
        assert get_db().execute("SELECT status FROM friendships WHERE requester_id = ? AND addressee_id = ?",
                                (me, other)).fetchone()[0] == "pending"
    them = as_user(app, other)
    assert "Клиент Данияр" in them.get("/friends").get_data(as_text=True)  # входящая заявка
    them.post(f"/friends/accept/{me}")
    with app.app_context():
        assert get_db().execute("SELECT status FROM friendships").fetchone()[0] == "accepted"
    html = as_client.get("/leaderboard?tab=friends").get_data(as_text=True)
    assert "Айгерим Тест" in html
    as_client.post(f"/friends/remove/{other}")
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM friendships").fetchone()[0] == 0


def test_mutual_request_becomes_friendship(app, as_client):
    other = make_user(app, "Бекзат", "bekzat@kbtu.kz")
    me = uid(app, "client@kbtu.kz")
    as_user(app, other).post(f"/friends/add/{me}")
    as_client.post(f"/friends/add/{other}")  # встречная заявка = принять
    with app.app_context():
        rows = get_db().execute("SELECT status FROM friendships").fetchall()
        assert [r[0] for r in rows] == ["accepted"]


def test_public_profile(app, as_client):
    make_user(app, "Дана Тест", "dana.test@kbtu.kz")
    r = as_client.get("/u/dana.test")
    assert r.status_code == 200 and "Дана Тест" in r.get_data(as_text=True)
    assert as_client.get("/u/nobody-here").status_code == 404
    assert as_client.get("/u/client").status_code == 302  # свой профиль -> /profile


# ---------- сообщения ----------
def test_messages_only_between_friends(app, as_client):
    other = make_user(app, "Тимур Тест", "timur.test@kbtu.kz")
    r = as_client.post("/api/chat/timur.test", json={"body": "привет"})
    assert r.status_code == 400 and not r.get_json()["ok"]
    befriend(app, uid(app, "client@kbtu.kz"), other)
    r = as_client.post("/api/chat/timur.test", json={"body": "привет 👋"})
    assert r.status_code == 200 and r.get_json()["message"]["mine"]
    # собеседник получает сообщение опросом, оно отмечается прочитанным
    them = as_user(app, other)
    assert them.get("/api/pulse").get_json()["messages"] == 1
    got = them.get("/api/chat/client?after=0").get_json()
    assert [m["body"] for m in got["messages"]] == ["привет 👋"] and not got["messages"][0]["mine"]
    assert them.get("/api/pulse").get_json()["messages"] == 0
    seen = as_client.get("/api/chat/timur.test?after=0").get_json()["seen"]
    assert seen == got["messages"][0]["id"]  # у отправителя — «прочитано»


def test_message_validation_and_escaping(app, as_client):
    other = make_user(app, "Ерлан Тест", "erlan.test@kbtu.kz")
    befriend(app, uid(app, "client@kbtu.kz"), other)
    assert as_client.post("/api/chat/erlan.test", json={"body": "   "}).status_code == 400
    assert as_client.post("/api/chat/erlan.test", json={"body": "x" * 1001}).status_code == 400
    as_client.post("/api/chat/erlan.test", json={"body": "<script>alert(1)</script>"})
    html = as_client.get("/messages").get_data(as_text=True)
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html


def test_chat_page_renders(app, as_client):
    other = make_user(app, "Мадина Тест", "madina.test@kbtu.kz")
    befriend(app, uid(app, "client@kbtu.kz"), other)
    as_client.post("/api/chat/madina.test", json={"body": "салем"})
    html = as_client.get("/messages/madina.test").get_data(as_text=True)
    assert 'id="chat"' in html and "салем" in html


# ---------- дуэли ----------
def _attend(app, user_id, when):
    with app.app_context():
        c = get_db()
        sid = c.execute("INSERT INTO slots (class_type_id, trainer_id, starts_at, ends_at, capacity) VALUES "
                        "(1, (SELECT id FROM users WHERE role='trainer' LIMIT 1), ?, ?, 10)",
                        (when.strftime(booking.FMT), (when + timedelta(hours=1)).strftime(booking.FMT))).lastrowid
        c.execute("INSERT INTO bookings (user_id, slot_id) VALUES (?, ?)", (user_id, sid))


def test_duel_flow_and_reward_once(app, as_client):
    me = uid(app, "client@kbtu.kz")
    other = make_user(app, "Арман Тест", "arman.test@kbtu.kz")
    befriend(app, me, other)
    as_client.post(f"/duels/new/{other}")
    as_client.post(f"/duels/new/{other}")  # второй вызов на той же неделе не создаётся
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM duels").fetchone()[0] == 1
        did = get_db().execute("SELECT id FROM duels").fetchone()[0]
    as_user(app, other).post(f"/duels/{did}/accept")
    with app.app_context():
        assert get_db().execute("SELECT status FROM duels").fetchone()[0] == "accepted"

    # прошлонедельная дуэль: я сходил дважды, соперник — один раз
    last_mon = date.today() - timedelta(days=date.today().weekday() + 7)
    with app.app_context():
        old = get_db().execute("INSERT INTO duels (challenger_id, opponent_id, week, status) VALUES (?, ?, ?, 'accepted')",
                               (other, me, last_mon.isoformat())).lastrowid
    base = datetime.combine(last_mon, datetime.min.time())
    _attend(app, me, base + timedelta(days=1, hours=9))
    _attend(app, me, base + timedelta(days=2, hours=9))
    _attend(app, other, base + timedelta(days=3, hours=9))
    assert "+40 XP" in as_client.get("/friends").get_data(as_text=True)
    as_client.get("/friends")  # повторный заход не начисляет второй раз
    with app.app_context():
        rows = get_db().execute("SELECT user_id, amount FROM bonus_xp WHERE kind = ?", (f"duel{old}",)).fetchall()
        assert [(r[0], r[1]) for r in rows] == [(me, 40)]


def test_duel_only_with_student_friend(app, as_client):
    trainer = uid(app, "trainer@kbtu.kz")
    befriend(app, uid(app, "client@kbtu.kz"), trainer)
    as_client.post(f"/duels/new/{trainer}")
    stranger = make_user(app, "Чужой", "stranger@kbtu.kz")
    as_client.post(f"/duels/new/{stranger}")
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) FROM duels").fetchone()[0] == 0


# ---------- Premium: заморозка серии, косметика, статистика ----------
def test_streak_freeze_only_with_premium():
    today = date.today()
    mon = today - timedelta(days=today.weekday())

    def row(d):
        s = datetime.combine(d, datetime.min.time()).replace(hour=12)
        return {"starts_at": s.strftime(booking.FMT), "ends_at": (s + timedelta(hours=1)).strftime(booking.FMT),
                "class_name": "Йога", "trainer_name": "T", "hall_name": "H"}
    # занятия 3 и 1 неделю назад, пропуск 2 недели назад
    rows = [row(mon - timedelta(weeks=3)), row(mon - timedelta(weeks=1))]
    free = userpage.stats_from_rows(rows, datetime.now(), (), 0)
    start = (datetime.now() - timedelta(weeks=6)).strftime(booking.FMT)
    end = (datetime.now() + timedelta(weeks=6)).strftime(booking.FMT)
    prem = userpage.stats_from_rows(rows, datetime.now(), [(start, end)], 0)
    assert free["streak"] == 1 and free["frozen"] == 0
    assert prem["streak"] == 3 and prem["frozen"] == 1
    assert prem["xp"] > free["xp"]  # x1.5 XP за занятия в Premium; заморозка XP не даёт
    assert sum(1 for b in prem["bars"] if b["frozen"]) == 1


def test_premium_cosmetics(app, as_client):
    me = uid(app, "client@kbtu.kz")
    as_client.post("/profile/style", data={"frame": "aurora", "banner": "cosmos", "effect": "gold", "title": ""})
    with app.app_context():
        assert get_db().execute("SELECT frame FROM users WHERE id = ?", (me,)).fetchone()[0] is None
        premium.activate(get_db(), me, "month", "4242")
    as_client.post("/profile/style", data={"frame": "aurora", "banner": "cosmos", "effect": "gold", "title": "icon"})
    with app.app_context():
        row = get_db().execute("SELECT frame, banner, effect, title FROM users WHERE id = ?", (me,)).fetchone()
        assert tuple(row) == ("aurora", "cosmos", "gold", "icon")
        # Premium закончился -> премиальная косметика снимается сама
        get_db().execute("UPDATE subscriptions SET ends_at = '2000-01-02 00:00', starts_at = '2000-01-01 00:00'")
        u = get_db().execute("SELECT * FROM users WHERE id = ?", (me,)).fetchone()
        style = game.user_style(u, userpage.client_stats(get_db(), me), False)
        assert style["frame"] == "none" and style["banner"] == "violet" and style["effect"] == "none"


def test_stats_page_locked_for_free(app, as_client):
    assert "locked-overlay" in as_client.get("/stats").get_data(as_text=True)
    with app.app_context():
        premium.activate(get_db(), uid(app, "client@kbtu.kz"), "month", "4242")
    html = as_client.get("/stats").get_data(as_text=True)
    assert "locked-overlay" not in html and 'class="heat"' in html


def test_premium_chest_better_odds():
    class R:
        def __init__(self, x):
            self.x = x

        def random(self):
            return self.x

        def choice(self, seq):
            return seq[0]

        def randint(self, a, b):
            return a
    assert game.roll_chest(R(0.08))[1] == "rare"
    assert game.roll_chest(R(0.08), premium=True)[1] == "legendary"


# ---------- безопасность и удобство ----------
def test_book_redirect_never_leaves_site(app, as_client):
    with app.app_context():
        sid = get_db().execute("SELECT id FROM slots ORDER BY starts_at LIMIT 1").fetchone()[0]
    r = as_client.post(f"/book/{sid}", headers={"Referer": "https://evil.example/x"})
    assert r.status_code == 302 and "evil.example" not in r.headers["Location"]


def test_login_session_is_remembered(client):
    r = client.post("/login", data={"email": "client@kbtu.kz", "password": "Client12345"})
    cookie = r.headers.get("Set-Cookie", "")
    assert "session=" in cookie and "Expires=" in cookie


def test_unverified_login_does_not_spam_codes(app, client):
    import mailer
    from werkzeug.security import generate_password_hash
    with app.app_context():
        get_db().execute("INSERT INTO users (name, email, password_hash, email_verified) VALUES ('Old', 'old@kbtu.kz', ?, 0)",
                         (generate_password_hash("12345678"),))
    mailer.outbox.clear()
    for _ in range(3):
        client.post("/login", data={"email": "old@kbtu.kz", "password": "12345678"})
    assert len(mailer.outbox) == 1


def test_handles_assigned_to_everyone(app):
    with app.app_context():
        rows = get_db().execute("SELECT handle FROM users").fetchall()
        handles = [r[0] for r in rows]
        assert all(handles) and len(set(handles)) == len(handles)
        assert all(re.fullmatch(r"[a-z0-9_.]{3,24}", h) for h in handles)


def test_admin_cancel_unknown_slot(client):
    login(client, "admin@kbtu.kz", "Admin12345")
    r = client.post("/admin/slots/999999/cancel", follow_redirects=True)
    assert "не найдено" in r.get_data(as_text=True)


@pytest.mark.parametrize("url", ["/friends", "/messages", "/stats", "/leaderboard?tab=week", "/my", "/premium"])
def test_new_pages_render(as_client, url):
    assert as_client.get(url).status_code == 200


def test_spent_chest_button_keeps_hud_size(as_client):
    """Регрессия: класс «empty» у кнопки сундука совпадал с компонентом пустого состояния и раздувал её."""
    assert as_client.post("/chest").status_code == 200
    html = as_client.get("/").get_data(as_text=True)
    assert "chest-btn spent" in html and "chest-btn empty" not in html
