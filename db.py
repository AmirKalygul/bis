"""Подключение к базе. Локально — файл SQLite, в облаке — Turso (если задан TURSO_DATABASE_URL)."""
import re
import sqlite3
from pathlib import Path

from flask import current_app, g

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    name           TEXT    NOT NULL,
    email          TEXT    NOT NULL UNIQUE,
    password_hash  TEXT    NOT NULL,
    role           TEXT    NOT NULL DEFAULT 'client'
                   CHECK (role IN ('client', 'trainer', 'admin')),
    created_at     TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    email_verified INTEGER NOT NULL DEFAULT 0,
    title          TEXT,
    frame          TEXT,
    lang           TEXT,
    handle         TEXT,
    banner         TEXT,
    effect         TEXT,
    last_seen      TEXT,
    avatar_v       TEXT,
    two_step       INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS class_types (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    name             TEXT    NOT NULL UNIQUE,
    description      TEXT    NOT NULL DEFAULT '',
    duration_min     INTEGER NOT NULL CHECK (duration_min > 0),
    default_capacity INTEGER NOT NULL CHECK (default_capacity > 0)
);

CREATE TABLE IF NOT EXISTS halls (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL UNIQUE,
    description TEXT    NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS slots (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    class_type_id INTEGER NOT NULL REFERENCES class_types(id),
    trainer_id    INTEGER NOT NULL REFERENCES users(id),
    hall_id       INTEGER REFERENCES halls(id),
    starts_at     TEXT    NOT NULL,
    ends_at       TEXT    NOT NULL,
    capacity      INTEGER NOT NULL CHECK (capacity > 0),
    status        TEXT    NOT NULL DEFAULT 'active'
                  CHECK (status IN ('active', 'cancelled')),
    CHECK (ends_at > starts_at)
);
CREATE INDEX IF NOT EXISTS idx_slots_starts ON slots(starts_at);

CREATE TABLE IF NOT EXISTS bookings (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    slot_id    INTEGER NOT NULL REFERENCES slots(id),
    status     TEXT    NOT NULL DEFAULT 'booked'
               CHECK (status IN ('booked', 'cancelled')),
    created_at TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (user_id, slot_id)
);
CREATE INDEX IF NOT EXISTS idx_bookings_slot ON bookings(slot_id, status);
CREATE INDEX IF NOT EXISTS idx_bookings_user ON bookings(user_id, status);

CREATE TABLE IF NOT EXISTS subscriptions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    plan       TEXT    NOT NULL,
    price      INTEGER NOT NULL CHECK (price >= 0),
    starts_at  TEXT    NOT NULL,
    ends_at    TEXT    NOT NULL,
    card_last4 TEXT,
    created_at TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (ends_at > starts_at)
);
CREATE INDEX IF NOT EXISTS idx_subs_user ON subscriptions(user_id, ends_at);

-- регистрация до ввода кода: пароль уже хешем, код — HMAC-хешем
CREATE TABLE IF NOT EXISTS signup_codes (
    email         TEXT    PRIMARY KEY,
    name          TEXT    NOT NULL,
    password_hash TEXT    NOT NULL,
    code_hash     TEXT    NOT NULL,
    expires_at    TEXT    NOT NULL,
    sent_at       TEXT    NOT NULL,
    attempts      INTEGER NOT NULL DEFAULT 0
);

-- включение двухэтапного входа в профиле: код из письма подтверждает, что почта работает
CREATE TABLE IF NOT EXISTS two_step_codes (
    user_id    INTEGER PRIMARY KEY REFERENCES users(id),
    code_hash  TEXT    NOT NULL,
    expires_at TEXT    NOT NULL,
    sent_at    TEXT    NOT NULL,
    attempts   INTEGER NOT NULL DEFAULT 0
);

-- второй шаг входа: код из письма. Одна строка на пользователя; код хранится HMAC-хешем
CREATE TABLE IF NOT EXISTS login_codes (
    user_id    INTEGER PRIMARY KEY REFERENCES users(id),
    code_hash  TEXT    NOT NULL,
    expires_at TEXT    NOT NULL,
    sent_at    TEXT    NOT NULL,
    attempts   INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS bonus_xp (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    day        TEXT    NOT NULL,
    kind       TEXT    NOT NULL,
    amount     INTEGER NOT NULL CHECK (amount > 0),
    created_at TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (user_id, day, kind)
);

-- друзья: заявка requester -> addressee; после принятия status = 'accepted'
CREATE TABLE IF NOT EXISTS friendships (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    requester_id INTEGER NOT NULL REFERENCES users(id),
    addressee_id INTEGER NOT NULL REFERENCES users(id),
    status       TEXT    NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'accepted')),
    created_at   TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (requester_id <> addressee_id),
    UNIQUE (requester_id, addressee_id)
);
CREATE INDEX IF NOT EXISTS idx_friends_addr ON friendships(addressee_id, status);

-- личные сообщения (только между друзьями)
CREATE TABLE IF NOT EXISTS messages (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    sender_id    INTEGER NOT NULL REFERENCES users(id),
    recipient_id INTEGER NOT NULL REFERENCES users(id),
    body         TEXT    NOT NULL CHECK (length(body) BETWEEN 1 AND 1000),
    created_at   TEXT    NOT NULL,
    read_at      TEXT,
    CHECK (sender_id <> recipient_id)
);
CREATE INDEX IF NOT EXISTS idx_msg_pair ON messages(sender_id, recipient_id, id);
CREATE INDEX IF NOT EXISTS idx_msg_unread ON messages(recipient_id, read_at);

-- дуэль недели: кто из двух друзей сходит на большее число занятий с понедельника по воскресенье
CREATE TABLE IF NOT EXISTS duels (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    challenger_id INTEGER NOT NULL REFERENCES users(id),
    opponent_id   INTEGER NOT NULL REFERENCES users(id),
    week          TEXT    NOT NULL,
    status        TEXT    NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending', 'accepted', 'declined')),
    created_at    TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (challenger_id <> opponent_id),
    UNIQUE (challenger_id, opponent_id, week)
);
CREATE INDEX IF NOT EXISTS idx_duels_opp ON duels(opponent_id, week);

-- фото профиля: отдельной таблицей, чтобы частые запросы к users оставались лёгкими
CREATE TABLE IF NOT EXISTS avatars (
    user_id    INTEGER PRIMARY KEY REFERENCES users(id),
    mime       TEXT    NOT NULL,
    data       BLOB    NOT NULL,
    updated_at TEXT    NOT NULL
);
"""

# новые колонки users (добавляются в старые базы через migrate)
USER_COLUMNS = {
    "email_verified": "INTEGER NOT NULL DEFAULT 0",
    "title": "TEXT",
    "frame": "TEXT",
    "lang": "TEXT",        # язык интерфейса: ru / kk / en
    "handle": "TEXT",      # ник для поиска друзей и ссылки на профиль (/u/<handle>)
    "banner": "TEXT",      # фон карточки профиля
    "effect": "TEXT",      # эффект имени
    "last_seen": "TEXT",   # для статуса «в сети»
    "avatar_v": "TEXT",    # версия фото профиля (меняется при загрузке; NULL — фото нет)
    "two_step": "INTEGER NOT NULL DEFAULT 0",  # 1 — человек сам включил двухэтапный вход
}

HANDLE_RE = r"^[a-z0-9_.]{3,24}$"


def use_turso():
    return bool(current_app.config.get("TURSO_DATABASE_URL"))


def connect():
    """Новое подключение по настройкам текущего приложения."""
    cfg = current_app.config
    if use_turso():
        import turso
        return turso.Connection(cfg["TURSO_DATABASE_URL"], cfg.get("TURSO_AUTH_TOKEN") or "")
    # isolation_level=None: транзакциями управляем явно (см. booking.py)
    conn = sqlite3.connect(cfg["DATABASE"], isolation_level=None, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    # WAL: чтение не ждёт записи (локальный сервер отдаёт страницу и десяток аватарок параллельно)
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def get_db():
    if "db" not in g:
        g.db = connect()
    return g.db


def batch(conn, statements):
    """Несколько запросов разом. У Turso это один HTTP-запрос вместо нескольких."""
    if hasattr(conn, "batch"):
        return conn.batch(statements)
    return [conn.execute(sql, params) for sql, params in statements]


class transaction:
    """with transaction(conn): ... — много вставок одной транзакцией.
    Для SQLite это одна запись на диск вместо сотни, для Turso — атомарность."""

    def __init__(self, conn):
        self.conn = conn

    def __enter__(self):
        self.conn.execute("BEGIN")
        return self.conn

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self.conn.execute("COMMIT")
        else:
            try:
                self.conn.execute("ROLLBACK")
            except Exception:
                pass
        return False


def batch_chunks(conn, statements, size=100):
    """Много однотипных запросов (вставка расписания и т. п.) пачками по size."""
    out = []
    for i in range(0, len(statements), size):
        out += batch(conn, statements[i:i + size])
    return out


# ---------- ники ----------
def _handle_base(email):
    base = re.sub(r"[^a-z0-9_.]", "", email.split("@")[0].lower()).strip(".")[:20]
    return base if len(base) >= 3 else (base + "fit")[:20]


def _free_handle(base, taken):
    handle, n = base, 1
    while handle in taken:
        n += 1
        handle = f"{base[:20]}{n}"
    return handle


def unique_handle(conn, email):
    """Свободный ник по email: aigerim.seitova@kbtu.kz -> aigerim.seitova (или aigerim.seitova2)."""
    base = _handle_base(email)
    taken = {r[0] for r in conn.execute(
        "SELECT handle FROM users WHERE handle = ? OR handle LIKE ?", (base, base + "%"))}
    return _free_handle(base, taken)


def assign_handles(conn):
    """Раздаёт ники тем, у кого их ещё нет (старые аккаунты, тестовые данные). Один запрос, если всё готово."""
    rows = conn.execute("SELECT id, email, handle FROM users").fetchall()
    taken = {r["handle"] for r in rows if r["handle"]}
    todo = []
    for r in rows:
        if not r["handle"]:
            h = _free_handle(_handle_base(r["email"]), taken)
            taken.add(h)
            todo.append(("UPDATE users SET handle = ? WHERE id = ?", (h, r["id"])))
    if todo:
        batch_chunks(conn, todo)
    return len(todo)


def close_db(_exc=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def migrate(conn):
    """Донастройка старых баз: новые колонки появились позже."""
    scur, ucur = batch(conn, [("PRAGMA table_info(slots)", ()), ("PRAGMA table_info(users)", ())])
    cols = [r["name"] for r in scur.fetchall()]
    ucols = [r["name"] for r in ucur.fetchall()]
    stmts = []
    if "hall_id" not in cols:
        stmts.append(("ALTER TABLE slots ADD COLUMN hall_id INTEGER REFERENCES halls(id)", ()))
    # индекс по hall_id — только здесь, после ALTER: в старой базе колонки ещё нет
    stmts.append(("CREATE INDEX IF NOT EXISTS idx_slots_hall ON slots(hall_id, starts_at)", ()))
    stmts += [(f"ALTER TABLE users ADD COLUMN {c} {USER_COLUMNS[c]}", ())
              for c in USER_COLUMNS if c not in ucols]
    if "email_verified" not in ucols:
        # аккаунты, созданные до появления подтверждения (демо, тренеры), считаем подтверждёнными
        stmts.append(("UPDATE users SET email_verified = 1", ()))
    # уникальный индекс отдельно: SQLite не умеет ADD COLUMN ... UNIQUE
    stmts.append(("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_handle ON users(handle)", ()))
    batch(conn, stmts)
    assign_handles(conn)


def init_db():
    if not use_turso():
        Path(current_app.config["DATABASE"]).parent.mkdir(parents=True, exist_ok=True)
    conn = get_db()
    conn.executescript(SCHEMA)
    migrate(conn)


def init_app(app):
    app.teardown_appcontext(close_db)
    with app.app_context():
        init_db()
