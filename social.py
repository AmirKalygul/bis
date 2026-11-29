"""Друзья, публичные профили, личные сообщения и дуэли недели.

Друзей добавляют прямо на сайте: поиск по имени или нику (@handle), кнопка в рейтинге и на профиле.
Сообщения — только между друзьями. Чат обновляется опросом раз в несколько секунд
(на бесплатном PythonAnywhere нет WebSocket), запрос лёгкий: без статистики игрока.
Дуэль недели: кто из двух друзей сходит на большее число занятий с понедельника по воскресенье.
"""
import sqlite3
from datetime import date, datetime, timedelta

from flask import (Blueprint, abort, flash, g, jsonify, redirect, render_template, request,
                   url_for)

import booking
import game
import userpage
from auth import login_required
from db import batch, get_db
from extensions import limiter
from i18n import _, safe_back

bp = Blueprint("social", __name__)

TS = "%Y-%m-%d %H:%M:%S"
MAX_MSG = 1000
CHAT_HISTORY = 80
DUEL_WIN_XP, DUEL_DRAW_XP = 40, 15
SUGGEST = 6
CARD = userpage.USER_CARD_COLS

# id всех, с кем у :me есть связь (друзья и заявки в обе стороны)
LINKED = ("(SELECT CASE WHEN requester_id = :me THEN addressee_id ELSE requester_id END "
          "FROM friendships WHERE requester_id = :me OR addressee_id = :me)")
FRIENDS = ("(SELECT CASE WHEN requester_id = :me THEN addressee_id ELSE requester_id END "
           "FROM friendships WHERE status = 'accepted' AND (requester_id = :me OR addressee_id = :me))")
OTHER = "(SELECT id FROM users WHERE handle = :h OR (handle IS NULL AND 'id' || id = :h))"
PAIR = ("((sender_id = :me AND recipient_id = {o}) OR (sender_id = {o} AND recipient_id = :me))"
        .format(o=OTHER))


def _monday(d=None):
    d = d or date.today()
    return d - timedelta(days=d.weekday())


def _now_s():
    return datetime.now().strftime(TS)


def _require_verified_json():
    if g.user is None:
        abort(401)
    if not g.user["email_verified"]:
        abort(403)


def _relation(link, me):
    """none / friend / incoming (мне прислали заявку) / outgoing (я отправил)."""
    if link is None:
        return "none"
    if link["status"] == "accepted":
        return "friend"
    return "outgoing" if link["requester_id"] == me else "incoming"


def are_friends(conn, a, b):
    return conn.execute(
        "SELECT 1 FROM friendships WHERE status = 'accepted' AND "
        "((requester_id = ? AND addressee_id = ?) OR (requester_id = ? AND addressee_id = ?))",
        (a, b, b, a)).fetchone() is not None


def _week_count(done_rows, week):
    lo, hi = week.isoformat(), (week + timedelta(days=7)).isoformat()
    return sum(1 for r in done_rows if lo <= r["starts_at"] < hi)


def _matches(row, q):
    q = q.casefold().lstrip("@")
    return q in (row["name"] or "").casefold() or q in (row["handle"] or "")


# ---------- друзья ----------
@bp.route("/friends")
@login_required
def friends():
    conn = get_db()
    me = g.user["id"]
    q = request.args.get("q", "").strip()[:40]
    week = _monday()
    now = datetime.now()
    P = {"me": me, "prev": (week - timedelta(days=7)).isoformat()}
    stmts = [
        ("SELECT id, requester_id, addressee_id, status FROM friendships "
         "WHERE requester_id = :me OR addressee_id = :me", P),
        (f"SELECT {CARD} FROM users WHERE id IN {LINKED}", P),
        (userpage.BOOKING_ROWS_SQL.format(extra="AND b.user_id IN " + LINKED), P),
        ("SELECT user_id, starts_at, ends_at FROM subscriptions WHERE user_id IN " + LINKED, P),
        ("SELECT user_id, SUM(amount) AS xp FROM bonus_xp WHERE user_id IN " + LINKED + " GROUP BY user_id", P),
        ("SELECT * FROM duels WHERE (challenger_id = :me OR opponent_id = :me) AND week >= :prev "
         "AND status <> 'declined' ORDER BY id DESC", P),
        ("SELECT user_id, kind FROM bonus_xp WHERE kind LIKE 'duel%' AND (user_id = :me OR user_id IN "
         + LINKED + ")", P),
        (f"SELECT {CARD} FROM users WHERE role = 'client' AND email_verified = 1 AND id <> :me "
         f"AND id NOT IN {LINKED} ORDER BY last_seen DESC LIMIT {SUGGEST}", P),
    ]
    if q:
        stmts.append((f"SELECT {CARD} FROM users WHERE email_verified = 1 AND id <> :me", P))
    res = batch(conn, stmts)
    links = res[0].fetchall()
    users = {r["id"]: r for r in res[1].fetchall()}
    people = userpage.build_entries(users, res[2].fetchall(), res[3].fetchall(), res[4].fetchall(), now)
    duel_rows = res[5].fetchall()
    awarded = {(r["user_id"], r["kind"]) for r in res[6].fetchall()}
    suggest = [dict(r, online=userpage.is_online(r["last_seen"], now)) for r in res[7].fetchall()]

    friends_list, incoming, outgoing = [], [], []
    for l in links:
        other = l["addressee_id"] if l["requester_id"] == me else l["requester_id"]
        e = people.get(other)
        if e is None:
            continue
        if l["status"] == "accepted":
            friends_list.append(e)
        elif l["addressee_id"] == me:
            incoming.append(e)
        else:
            outgoing.append(e)
    friends_list.sort(key=lambda e: (not e["online"], -e["xp"]))
    rel = {e["id"]: "friend" for e in friends_list}
    rel.update({e["id"]: "incoming" for e in incoming})
    rel.update({e["id"]: "outgoing" for e in outgoing})

    # мои занятия (для счёта в дуэлях)
    h = game.hud()
    my_done = h["data"]["stats"]["done"] if h else []
    duels, awards = [], []
    for d in duel_rows:
        other_id = d["opponent_id"] if d["challenger_id"] == me else d["challenger_id"]
        other = people.get(other_id)
        if other is None:
            continue
        wk = datetime.strptime(d["week"], "%Y-%m-%d").date()
        mine, theirs = _week_count(my_done, wk), _week_count(other["stats"]["done"], wk)
        finished = wk < week
        if d["status"] == "pending" and (finished or wk != week):
            continue  # непринятый вызов прошлой недели просто сгорает
        item = {"id": d["id"], "other": other, "mine": mine, "theirs": theirs, "week": wk,
                "status": d["status"], "incoming": d["opponent_id"] == me, "finished": finished,
                "days_left": (week + timedelta(days=7) - date.today()).days}
        if d["status"] == "accepted" and finished:
            item["result"] = "win" if mine > theirs else "lose" if mine < theirs else "draw"
            # награда победителю (при ничьей — обоим); начисляется один раз
            ch = d["challenger_id"]
            ch_score, op_score = (mine, theirs) if ch == me else (theirs, mine)
            prizes = ([(ch, DUEL_WIN_XP)] if ch_score > op_score else
                      [(d["opponent_id"], DUEL_WIN_XP)] if op_score > ch_score else
                      [(ch, DUEL_DRAW_XP), (d["opponent_id"], DUEL_DRAW_XP)])
            for uid, xp in prizes:
                if (uid, f"duel{d['id']}") not in awarded:
                    awards.append(("INSERT OR IGNORE INTO bonus_xp (user_id, day, kind, amount) VALUES (?, ?, ?, ?)",
                                   (uid, (wk + timedelta(days=6)).isoformat(), f"duel{d['id']}", xp)))
        duels.append(item)
    if awards:
        batch(conn, awards)
    dueling = {d["other"]["id"] for d in duels if d["week"] == week}

    # лента: что друзья делали за последнюю неделю
    since = (now - timedelta(days=7)).strftime(booking.FMT)
    feed = []
    for e in friends_list:
        for r in e["stats"]["done"]:
            if r["starts_at"] >= since:
                feed.append({"who": e, "class_name": r["class_name"], "starts_at": r["starts_at"],
                             "hall_name": r["hall_name"]})
    feed.sort(key=lambda x: x["starts_at"], reverse=True)

    results = None
    if q:
        results = [dict(r, online=userpage.is_online(r["last_seen"], now), rel=rel.get(r["id"], "none"))
                   for r in res[8].fetchall() if _matches(r, q)][:20]

    return render_template("friends.html", friends=friends_list, incoming=incoming, outgoing=outgoing,
                           duels=duels, dueling=dueling, feed=feed[:12], q=q, results=results,
                           suggest=suggest, can_duel=g.user["role"] == "client")


@bp.route("/friends/search")
@login_required
def search():
    """Живой поиск (для app.js): HTML-кусочек со списком людей."""
    conn = get_db()
    me = g.user["id"]
    q = request.args.get("q", "").strip()[:40]
    if len(q.lstrip("@")) < 2:
        return render_template("_people.html", people=[], q=q)
    P = {"me": me}
    users, links = batch(conn, [
        (f"SELECT {CARD} FROM users WHERE email_verified = 1 AND id <> :me", P),
        ("SELECT requester_id, addressee_id, status FROM friendships WHERE requester_id = :me OR addressee_id = :me", P),
    ])
    rel = {}
    for l in links.fetchall():
        other = l["addressee_id"] if l["requester_id"] == me else l["requester_id"]
        rel[other] = _relation(l, me)
    now = datetime.now()
    people = [dict(r, online=userpage.is_online(r["last_seen"], now), rel=rel.get(r["id"], "none"))
              for r in users.fetchall() if _matches(r, q)][:20]
    return render_template("_people.html", people=people, q=q)


@bp.route("/friends/add/<int:uid>", methods=("POST",))
@login_required
def add_friend(uid):
    me = g.user["id"]
    if not g.user["email_verified"]:
        abort(403)
    if uid == me:
        abort(400)
    conn = get_db()
    target, link = batch(conn, [
        ("SELECT id, name FROM users WHERE id = ? AND email_verified = 1", (uid,)),
        ("SELECT id, requester_id, status FROM friendships WHERE (requester_id = ? AND addressee_id = ?) "
         "OR (requester_id = ? AND addressee_id = ?)", (me, uid, uid, me)),
    ])
    target, link = target.fetchone(), link.fetchone()
    if target is None:
        abort(404)
    rel = _relation(link, me)
    if rel == "none":
        try:
            conn.execute("INSERT INTO friendships (requester_id, addressee_id) VALUES (?, ?)", (me, uid))
        except sqlite3.IntegrityError:
            pass  # двойной клик
        flash(_("Заявка отправлена: {name}", name=target["name"]), "success")
    elif rel == "incoming":
        conn.execute("UPDATE friendships SET status = 'accepted' WHERE id = ?", (link["id"],))
        flash(_("Теперь вы друзья с {name} 🤝", name=target["name"]), "success")
    elif rel == "outgoing":
        flash(_("Заявка уже отправлена."), "info")
    else:
        flash(_("Вы уже друзья."), "info")
    return safe_back(url_for("social.friends"))


@bp.route("/friends/accept/<int:uid>", methods=("POST",))
@login_required
def accept_friend(uid):
    cur = get_db().execute(
        "UPDATE friendships SET status = 'accepted' WHERE requester_id = ? AND addressee_id = ? "
        "AND status = 'pending'", (uid, g.user["id"]))
    if cur.rowcount:
        flash(_("Заявка принята 🤝"), "success")
    return safe_back(url_for("social.friends"))


@bp.route("/friends/remove/<int:uid>", methods=("POST",))
@login_required
def remove_friend(uid):
    """Удалить из друзей, отклонить входящую заявку или отменить свою — одно действие."""
    me = g.user["id"]
    get_db().execute(
        "DELETE FROM friendships WHERE (requester_id = ? AND addressee_id = ?) OR (requester_id = ? AND addressee_id = ?)",
        (me, uid, uid, me))
    flash(_("Готово."), "info")
    return safe_back(url_for("social.friends"))


# ---------- дуэли ----------
@bp.route("/duels/new/<int:uid>", methods=("POST",))
@login_required
def new_duel(uid):
    me = g.user["id"]
    conn = get_db()
    week = _monday().isoformat()
    other, exists = batch(conn, [
        ("SELECT id, name, role FROM users WHERE id = ?", (uid,)),
        ("SELECT 1 FROM duels WHERE week = ? AND ((challenger_id = ? AND opponent_id = ?) "
         "OR (challenger_id = ? AND opponent_id = ?))", (week, me, uid, uid, me)),
    ])
    other, exists = other.fetchone(), exists.fetchone()
    if g.user["role"] != "client" or other is None or other["role"] != "client" \
            or not are_friends(conn, me, uid):
        flash(_("Вызвать на дуэль можно только друга-студента."), "error")
    elif exists:
        flash(_("На этой неделе дуэль с {name} уже есть.", name=other["name"]), "info")
    else:
        conn.execute("INSERT INTO duels (challenger_id, opponent_id, week) VALUES (?, ?, ?)", (me, uid, week))
        flash(_("Вызов отправлен! Кто больше тренировок до воскресенья ⚔️"), "success")
    return safe_back(url_for("social.friends"))


@bp.route("/duels/<int:did>/accept", methods=("POST",))
@login_required
def accept_duel(did):
    cur = get_db().execute(
        "UPDATE duels SET status = 'accepted' WHERE id = ? AND opponent_id = ? AND status = 'pending' AND week = ?",
        (did, g.user["id"], _monday().isoformat()))
    if cur.rowcount:
        flash(_("Дуэль принята! Победителю +{xp} XP ⚔️", xp=DUEL_WIN_XP), "xp")
    return safe_back(url_for("social.friends"))


@bp.route("/duels/<int:did>/decline", methods=("POST",))
@login_required
def decline_duel(did):
    me = g.user["id"]
    get_db().execute(
        "UPDATE duels SET status = 'declined' WHERE id = ? AND status = 'pending' "
        "AND (opponent_id = ? OR challenger_id = ?)", (did, me, me))
    return safe_back(url_for("social.friends"))


# ---------- публичный профиль ----------
@bp.route("/u/<handle>")
@login_required
def user_profile(handle):
    handle = handle.lower()
    if handle == g.user["handle"]:
        return redirect(url_for("profile.profile"))
    conn = get_db()
    P = {"h": handle, "me": g.user["id"]}
    user, rows, subs, bonus, link, nfriends = batch(conn, [
        (f"SELECT {CARD}, created_at FROM users WHERE id = {OTHER}", P),
        (userpage.BOOKING_ROWS_SQL.format(extra="AND b.user_id = " + OTHER), P),
        ("SELECT user_id, starts_at, ends_at FROM subscriptions WHERE user_id = " + OTHER, P),
        ("SELECT user_id, SUM(amount) AS xp FROM bonus_xp WHERE user_id = " + OTHER + " GROUP BY user_id", P),
        ("SELECT id, requester_id, status FROM friendships WHERE (requester_id = :me AND addressee_id = "
         + OTHER + ") OR (requester_id = " + OTHER + " AND addressee_id = :me)", P),
        ("SELECT COUNT(*) FROM friendships WHERE status = 'accepted' AND (requester_id = " + OTHER
         + " OR addressee_id = " + OTHER + ")", P),
    ])
    user = user.fetchone()
    if user is None:
        abort(404)
    entry = userpage.build_entries({user["id"]: user}, rows.fetchall(), subs.fetchall(), bonus.fetchall())[user["id"]]
    rel = _relation(link.fetchone(), g.user["id"])
    since = datetime.strptime(user["created_at"][:10], "%Y-%m-%d").date()
    return render_template("user.html", u=user, e=entry, s=entry["stats"], rel=rel, since=since,
                           friends_count=nfriends.fetchone()[0],
                           can_duel=g.user["role"] == "client" and user["role"] == "client")


# ---------- сообщения ----------
def _msg_json(r, me):
    return {"id": r["id"], "mine": r["sender_id"] == me, "body": r["body"],
            "time": r["created_at"][11:16], "date": r["created_at"][:10]}


@bp.route("/messages")
@bp.route("/messages/<handle>")
@login_required
def messages(handle=None):
    conn = get_db()
    me = g.user["id"]
    now = datetime.now()
    P = {"me": me, "h": (handle or "").lower(), "now": now.strftime(TS), "nowm": now.strftime(booking.FMT)}
    stmts = [
        (f"SELECT {CARD} FROM users WHERE id IN {FRIENDS}", P),
        ("SELECT id, sender_id, recipient_id, body, created_at FROM messages WHERE id IN "
         "(SELECT MAX(id) FROM messages WHERE sender_id = :me OR recipient_id = :me "
         "GROUP BY CASE WHEN sender_id = :me THEN recipient_id ELSE sender_id END)", P),
        ("SELECT sender_id, COUNT(*) AS n FROM messages WHERE recipient_id = :me AND read_at IS NULL "
         "GROUP BY sender_id", P),
        ("SELECT DISTINCT user_id FROM subscriptions WHERE starts_at <= :nowm AND ends_at > :nowm "
         "AND (user_id = :me OR user_id IN " + FRIENDS + ")", P),
    ]
    if handle:
        stmts += [
            (f"SELECT {CARD} FROM users WHERE id = {OTHER}", P),
            ("SELECT * FROM (SELECT id, sender_id, body, created_at, read_at FROM messages WHERE " + PAIR
             + f" ORDER BY id DESC LIMIT {CHAT_HISTORY}) ORDER BY id", P),
            ("UPDATE messages SET read_at = :now WHERE sender_id = " + OTHER
             + " AND recipient_id = :me AND read_at IS NULL", P),
        ]
    res = batch(conn, stmts)
    friends_rows = {r["id"]: r for r in res[0].fetchall()}
    last = {}
    for m in res[1].fetchall():
        other = m["recipient_id"] if m["sender_id"] == me else m["sender_id"]
        last[other] = m
    unread = {r["sender_id"]: r["n"] for r in res[2].fetchall()}
    premium = {r[0] for r in res[3].fetchall()}

    convs = []
    for uid, u in friends_rows.items():
        m = last.get(uid)
        convs.append({"u": u, "online": userpage.is_online(u["last_seen"], now), "premium": uid in premium,
                      "last": m, "mine": m is not None and m["sender_id"] == me, "unread": unread.get(uid, 0),
                      "style": game.user_style(u, premium=uid in premium)})
    convs.sort(key=lambda c: (c["last"]["id"] if c["last"] else 0, c["u"]["name"]), reverse=True)

    chat = None
    if handle:
        other = res[4].fetchone()
        if other is None:
            abort(404)
        history = res[5].fetchall()
        g.badges["messages"] = max(0, g.badges.get("messages", 0) - unread.get(other["id"], 0))
        for c in convs:
            if c["u"]["id"] == other["id"]:
                c["unread"] = 0
        seen = max((m["id"] for m in history if m["sender_id"] == me and m["read_at"]), default=0)
        chat = {"u": other, "friend": other["id"] in friends_rows, "premium": other["id"] in premium,
                "online": userpage.is_online(other["last_seen"], now),
                "style": game.user_style(other, premium=other["id"] in premium),
                "messages": [_msg_json(m, me) for m in history], "seen": seen,
                "me_premium": me in premium}
    return render_template("messages.html", convs=convs, chat=chat, me_premium=me in premium)


def _send(conn, me, handle, body):
    """Проверки и вставка сообщения. Возвращает (сообщение, ошибка)."""
    body = (body or "").strip()
    if not body:
        return None, _("Пустое сообщение.")
    if len(body) > MAX_MSG:
        return None, _("Слишком длинное сообщение (максимум {n} символов).", n=MAX_MSG)
    other = conn.execute("SELECT id FROM users WHERE handle = :h OR (handle IS NULL AND 'id' || id = :h)",
                         {"h": handle.lower()}).fetchone()
    if other is None:
        return None, _("Пользователь не найден.")
    if not are_friends(conn, me, other["id"]):
        return None, _("Писать можно только друзьям.")
    now = _now_s()
    cur = conn.execute("INSERT INTO messages (sender_id, recipient_id, body, created_at) VALUES (?, ?, ?, ?)",
                       (me, other["id"], body, now))
    return {"id": cur.lastrowid, "mine": True, "body": body, "time": now[11:16], "date": now[:10]}, None


@bp.route("/messages/<handle>", methods=("POST",))
@login_required
@limiter.limit("30 per minute")
def send_form(handle):
    """Отправка без JavaScript (обычная форма)."""
    _require_verified_json()
    _msg, err = _send(get_db(), g.user["id"], handle, request.form.get("body"))
    if err:
        flash(err, "error")
    return redirect(url_for("social.messages", handle=handle))


@bp.route("/api/chat/<handle>")
@login_required
def api_chat(handle):
    """Новые сообщения после id=after; входящие отмечаются прочитанными."""
    me = g.user["id"]
    after = request.args.get("after", 0, type=int)
    P = {"me": me, "h": handle.lower(), "after": after, "now": _now_s()}
    rows, _upd, seen = batch(get_db(), [
        ("SELECT id, sender_id, body, created_at FROM messages WHERE " + PAIR
         + " AND id > :after ORDER BY id LIMIT 100", P),
        ("UPDATE messages SET read_at = :now WHERE sender_id = " + OTHER
         + " AND recipient_id = :me AND read_at IS NULL", P),
        ("SELECT COALESCE(MAX(id), 0) FROM messages WHERE sender_id = :me AND recipient_id = " + OTHER
         + " AND read_at IS NOT NULL", P),
    ])
    return jsonify(messages=[_msg_json(r, me) for r in rows.fetchall()], seen=seen.fetchone()[0])


@bp.route("/api/chat/<handle>", methods=("POST",))
@login_required
@limiter.limit("30 per minute")
def api_send(handle):
    _require_verified_json()
    data = request.get_json(silent=True) or {}
    msg, err = _send(get_db(), g.user["id"], handle, data.get("body"))
    if err:
        return jsonify(ok=False, error=err), 400
    return jsonify(ok=True, message=msg)


@bp.route("/api/pulse")
@login_required
def api_pulse():
    """Счётчики для шапки: непрочитанные сообщения, заявки в друзья, вызовы на дуэль."""
    return jsonify(g.badges)
