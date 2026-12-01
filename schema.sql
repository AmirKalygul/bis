CREATE TABLE users (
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

CREATE TABLE sqlite_sequence(name,seq);

CREATE TABLE class_types (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    name             TEXT    NOT NULL UNIQUE,
    description      TEXT    NOT NULL DEFAULT '',
    duration_min     INTEGER NOT NULL CHECK (duration_min > 0),
    default_capacity INTEGER NOT NULL CHECK (default_capacity > 0)
);

CREATE TABLE halls (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL UNIQUE,
    description TEXT    NOT NULL DEFAULT ''
);

CREATE TABLE slots (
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

CREATE INDEX idx_slots_starts ON slots(starts_at);

CREATE TABLE bookings (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    slot_id    INTEGER NOT NULL REFERENCES slots(id),
    status     TEXT    NOT NULL DEFAULT 'booked'
               CHECK (status IN ('booked', 'cancelled')),
    created_at TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (user_id, slot_id)
);

CREATE INDEX idx_bookings_slot ON bookings(slot_id, status);

CREATE INDEX idx_bookings_user ON bookings(user_id, status);

CREATE TABLE subscriptions (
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

CREATE INDEX idx_subs_user ON subscriptions(user_id, ends_at);

CREATE TABLE signup_codes (
    email         TEXT    PRIMARY KEY,
    name          TEXT    NOT NULL,
    password_hash TEXT    NOT NULL,
    code_hash     TEXT    NOT NULL,
    expires_at    TEXT    NOT NULL,
    sent_at       TEXT    NOT NULL,
    attempts      INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE two_step_codes (
    user_id    INTEGER PRIMARY KEY REFERENCES users(id),
    code_hash  TEXT    NOT NULL,
    expires_at TEXT    NOT NULL,
    sent_at    TEXT    NOT NULL,
    attempts   INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE avatars (
    user_id    INTEGER PRIMARY KEY REFERENCES users(id),
    mime       TEXT    NOT NULL,
    data       BLOB    NOT NULL,
    updated_at TEXT    NOT NULL
);

CREATE TABLE login_codes (
    user_id    INTEGER PRIMARY KEY REFERENCES users(id),
    code_hash  TEXT    NOT NULL,
    expires_at TEXT    NOT NULL,
    sent_at    TEXT    NOT NULL,
    attempts   INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE bonus_xp (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    day        TEXT    NOT NULL,
    kind       TEXT    NOT NULL,
    amount     INTEGER NOT NULL CHECK (amount > 0),
    created_at TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (user_id, day, kind)
);

CREATE TABLE friendships (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    requester_id INTEGER NOT NULL REFERENCES users(id),
    addressee_id INTEGER NOT NULL REFERENCES users(id),
    status       TEXT    NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'accepted')),
    created_at   TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (requester_id <> addressee_id),
    UNIQUE (requester_id, addressee_id)
);

CREATE INDEX idx_friends_addr ON friendships(addressee_id, status);

CREATE TABLE messages (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    sender_id    INTEGER NOT NULL REFERENCES users(id),
    recipient_id INTEGER NOT NULL REFERENCES users(id),
    body         TEXT    NOT NULL CHECK (length(body) BETWEEN 1 AND 1000),
    created_at   TEXT    NOT NULL,
    read_at      TEXT,
    CHECK (sender_id <> recipient_id)
);

CREATE INDEX idx_msg_pair ON messages(sender_id, recipient_id, id);

CREATE INDEX idx_msg_unread ON messages(recipient_id, read_at);

CREATE TABLE duels (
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

CREATE INDEX idx_duels_opp ON duels(opponent_id, week);

CREATE INDEX idx_slots_hall ON slots(hall_id, starts_at);

CREATE UNIQUE INDEX idx_users_handle ON users(handle);
