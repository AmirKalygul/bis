"""Профиль и геймификация: уровень, XP, квесты недели, достижения, рейтинг студентов."""
from collections import Counter
from datetime import date, datetime, timedelta

import secrets

from flask import (Blueprint, Response, abort, flash, g, jsonify, redirect, render_template,
                   request, url_for)

import booking
import game
import plans
from auth import login_required, two_step_state
from db import batch, get_db
from extensions import limiter
from i18n import _

bp = Blueprint("profile", __name__)

WEEKS = 8
XP_PER_CLASS, XP_NEW_TYPE, XP_PER_ACH, XP_WEEK3, XP_EARLY_WEEK = 10, 5, 15, 30, 10
FREEZES_PER_MONTH = 2  # Premium: столько пропущенных недель в месяц не обнуляют серию
DAYPARTS = [(12, "Жаворонок", "🌅", "утренние занятия"),
            (17, "Дневной боец", "☀️", "дневные занятия"),
            (24, "Сова", "🌙", "вечерние занятия")]
WD_FULL = ["по понедельникам", "по вторникам", "по средам", "по четвергам", "по пятницам",
           "по субботам", "по воскресеньям"]


def _parse(s):
    return datetime.strptime(s, booking.FMT)


def _monday(d):
    return d - timedelta(days=d.weekday())


def week_streak(weeks, today):
    """Сколько недель подряд (включая текущую, если уже были занятия) есть занятия. weeks — понедельники."""
    if not isinstance(weeks, set):
        weeks = {_monday(d) for d in weeks}
    cur = _monday(today)
    if cur not in weeks:
        cur -= timedelta(days=7)  # текущая неделя ещё может «догнаться»
    streak = 0
    while cur in weeks:
        streak += 1
        cur -= timedelta(days=7)
    return streak


def best_week_streak(weeks):
    """Лучшая серия недель подряд за всё время (полученное не пропадает при перерыве)."""
    if not isinstance(weeks, set):
        weeks = {_monday(d) for d in weeks}
    best = run = 0
    prev = None
    for w in sorted(weeks):
        run = run + 1 if prev is not None and w - prev == timedelta(days=7) else 1
        best = max(best, run)
        prev = w
    return best


def frozen_weeks(weeks, today, premium_periods):
    """Недели без занятий, которые «заморозил» Premium: не больше FREEZES_PER_MONTH в месяц,
    только между первой тренировкой и прошлой неделей, и только если в ту неделю был Premium."""
    if not weeks or not premium_periods:
        return set()
    frozen, used = set(), Counter()
    w, last = min(weeks), _monday(today) - timedelta(days=7)
    while w <= last:
        if w not in weeks and used[(w.year, w.month)] < FREEZES_PER_MONTH \
                and plans.premium_at(premium_periods, f"{w.isoformat()} 12:00"):
            frozen.add(w)
            used[(w.year, w.month)] += 1
        w += timedelta(days=7)
    return frozen


def top(counter):
    if not counter:
        return None
    name, n = counter.most_common(1)[0]
    return {"name": name, "n": n}


BOOKING_ROWS_SQL = """SELECT b.user_id, s.starts_at, s.ends_at, ct.name AS class_name,
                  u.name AS trainer_name, h.name AS hall_name
           FROM bookings b JOIN slots s ON s.id = b.slot_id
           JOIN class_types ct ON ct.id = s.class_type_id
           JOIN users u ON u.id = s.trainer_id
           LEFT JOIN halls h ON h.id = s.hall_id
           WHERE b.status = 'booked' AND s.status = 'active' {extra}
           ORDER BY s.starts_at"""


def client_stats(conn, user_id, now=None):
    return game.client_data(conn, user_id, now)["stats"]


def stats_from_rows(rows, now=None, premium_periods=(), bonus=0):
    """Статистика из истории записей. premium_periods — периоды Premium (x1.5 XP за занятия,
    заморозка серии), bonus — бонусный XP (сундуки, подтверждение почты, покупка Premium, дуэли)."""
    now = now or datetime.now()
    now_s = booking.now_str(now)
    done = [r for r in rows if r["starts_at"] <= now_s]
    upcoming = [r for r in rows if r["starts_at"] > now_s]

    minutes = sum(int((_parse(r["ends_at"]) - _parse(r["starts_at"])).total_seconds() // 60) for r in done)
    dates = [_parse(r["starts_at"]).date() for r in done]

    classes = Counter(r["class_name"] for r in done)
    trainers = Counter(r["trainer_name"] for r in done)
    halls = Counter(r["hall_name"] for r in done if r["hall_name"])
    weekdays = Counter(d.weekday() for d in dates)
    fav_wd = weekdays.most_common(1)[0][0] if weekdays else None

    part = None
    if done:
        hours = Counter()
        for r in done:
            h = _parse(r["starts_at"]).hour
            hours[next(p for p in DAYPARTS if h < p[0])] += 1
        p = hours.most_common(1)[0][0]
        part = {"name": p[1], "icon": p[2], "text": p[3]}

    # серия недель; Premium «замораживает» до двух пропущенных недель в месяц
    weeks = {_monday(d) for d in dates}
    frozen = frozen_weeks(weeks, now.date(), premium_periods)
    streak = week_streak(weeks | frozen, now.date())
    best = best_week_streak(weeks | frozen)
    cur_mon = _monday(now.date())
    freezes_month = sum(1 for w in frozen if (w.year, w.month) == (now.year, now.month))

    # активность по неделям (последние WEEKS недель, текущая — последняя)
    per_week = Counter(_monday(d) for d in dates)
    bars = []
    for i in range(WEEKS - 1, -1, -1):
        m = cur_mon - timedelta(days=7 * i)
        bars.append({"label": m.strftime("%d.%m"), "n": per_week.get(m, 0), "now": i == 0,
                     "frozen": m in frozen})
    peak = max([b["n"] for b in bars] + [1])
    for b in bars:
        b["h"] = int(b["n"] / peak * 100)

    count = len(done)
    variety = len(classes)
    hours_of = [_parse(r["starts_at"]).hour for r in done]
    early_cnt = sum(1 for h in hours_of if h < 10)
    evening_cnt = sum(1 for h in hours_of if h >= 18)
    weeks3 = sum(1 for n in per_week.values() if n >= 3)
    early_weeks = len({_monday(_parse(r["starts_at"]).date()) for r in done
                       if _parse(r["starts_at"]).hour < 10})
    ach = [
        ("🎯", "Первый шаг", "Сходить на первое занятие", count >= 1),
        ("🔥", "Серия 3 недели", "Тренироваться 3 недели подряд", best >= 3),
        ("🧭", "Исследователь", "Попробовать 3 разных типа занятий", variety >= 3),
        ("🏋️", "Десяточка", "Посетить 10 занятий", count >= 10),
        ("⏱️", "Марафонец", "Набрать 10 часов тренировок", minutes >= 600),
        ("🤝", "Командный игрок", "Позаниматься у 3 разных тренеров", len(trainers) >= 3),
        ("🌅", "Ранняя пташка", "3 занятия, начавшихся до 10:00", early_cnt >= 3),
        ("🌙", "Сова", "3 занятия, начавшихся после 18:00", evening_cnt >= 3),
        ("🚀", "Серия 5 недель", "Тренироваться 5 недель подряд", best >= 5),
        ("💎", "Четвертак", "Посетить 25 занятий", count >= 25),
        ("🗺️", "Хозяин кампуса", "Позаниматься в 4 разных залах", len(halls) >= 4),
        ("🧱", "Недельный челлендж", "3 занятия за одну неделю", weeks3 >= 1),
    ]
    ach_got = sum(1 for a in ach if a[3])

    # XP: всё считается из истории, поэтому очки только растут
    class_xp = sum(XP_PER_CLASS * (plans.PREMIUM_XP_MULT if plans.premium_at(premium_periods, r["starts_at"]) else 1)
                   for r in done)
    xp = (int(round(class_xp)) + XP_NEW_TYPE * variety + XP_PER_ACH * ach_got
          + XP_WEEK3 * weeks3 + XP_EARLY_WEEK * early_weeks + bonus)

    # квесты текущей недели (прогресс считаем и по записям на будущее)
    wk_end = cur_mon + timedelta(days=7)
    this_week = [r for r in rows if cur_mon <= _parse(r["starts_at"]).date() < wk_end]
    seen_before = {r["class_name"] for r in done if _parse(r["starts_at"]).date() < cur_mon}
    new_types = {r["class_name"] for r in this_week} - seen_before
    early_week = sum(1 for r in this_week if _parse(r["starts_at"]).hour < 10)
    quests = []
    for icon, title, text, have, need, reward in [
        ("💪", "Три захода", "3 занятия на этой неделе", len(this_week), 3, XP_WEEK3),
        ("🧪", "Новая дисциплина", "Занятие, которого ты ещё не пробовал", len(new_types), 1, XP_NEW_TYPE),
        ("⏰", "До 10 утра", "Занятие, начинающееся до 10:00", early_week, 1, XP_EARLY_WEEK),
    ]:
        quests.append({"icon": icon, "title": title, "text": text, "have": min(have, need),
                       "need": need, "pct": int(min(have, need) / need * 100),
                       "done": have >= need, "reward": reward})

    return {
        "count": count, "minutes": minutes, "hours": round(minutes / 60, 1),
        "streak": streak, "level": game.level_for(xp), "league": game.league_for(xp),
        "fav_class": top(classes), "fav_trainer": top(trainers), "fav_hall": top(halls),
        "fav_wd": WD_FULL[fav_wd] if fav_wd is not None else None,
        "daypart": part, "bars": bars, "variety": variety,
        "ach": [dict(icon=a, title=b, text=c, got=d) for a, b, c, d in ach],
        "ach_got": ach_got, "best_streak": best, "xp": xp,
        "frozen": len(frozen), "freezes_month": freezes_month,
        "quests": quests, "quests_done": sum(1 for q in quests if q["done"]),
        "week_n": len(this_week),
        "week_done": sum(1 for r in done if cur_mon <= _parse(r["starts_at"]).date() < wk_end),
        "next": upcoming[0] if upcoming else None, "upcoming": len(upcoming),
        "recent": list(reversed(done[-3:])),
        "rows": rows, "done": done,
    }


def trainer_stats(conn, user_id):
    now_s = booking.now_str()
    rows = conn.execute(
        """SELECT s.starts_at, s.capacity, ct.name AS class_name,
                  (SELECT COUNT(*) FROM bookings b WHERE b.slot_id = s.id AND b.status='booked') AS taken
           FROM slots s JOIN class_types ct ON ct.id = s.class_type_id
           WHERE s.trainer_id = ? AND s.status = 'active'""", (user_id,)).fetchall()
    past = [r for r in rows if r["starts_at"] <= now_s]
    classes = Counter(r["class_name"] for r in rows)
    cap = sum(r["capacity"] for r in rows)
    return {"slots": len(rows), "past": len(past), "upcoming": len(rows) - len(past),
            "people": sum(r["taken"] for r in past),
            "fill": int(sum(r["taken"] for r in rows) / cap * 100) if cap else 0,
            "fav_class": top(classes)}


def admin_stats(conn):
    now_s = booking.now_str()
    keys = ["clients", "trainers", "slots", "bookings", "premium", "revenue"]
    res = batch(conn, [
        ("SELECT COUNT(*) FROM users WHERE role='client'", ()),
        ("SELECT COUNT(*) FROM users WHERE role='trainer'", ()),
        ("SELECT COUNT(*) FROM slots WHERE status='active'", ()),
        ("SELECT COUNT(*) FROM bookings WHERE status='booked'", ()),
        ("SELECT COUNT(DISTINCT user_id) FROM subscriptions WHERE starts_at <= ? AND ends_at > ?", (now_s, now_s)),
        ("SELECT COALESCE(SUM(price), 0) FROM subscriptions", ()),
    ])
    return {k: r.fetchone()[0] for k, r in zip(keys, res)}


# у старых записей без ника вместо него id<номер> — ссылки на профиль всё равно работают
USER_CARD_COLS = ("id, name, COALESCE(handle, 'id' || id) AS handle, role, title, frame, banner, effect, "
                  "last_seen, avatar_v")


def build_entries(users, bookings, subs, bonus, now=None):
    """Карточки игроков (уровень, XP, лига, стиль) из сырых строк. users — {id: row}."""
    now = now or datetime.now()
    by_user = {uid: [] for uid in users}
    for r in bookings:
        if r["user_id"] in by_user:
            by_user[r["user_id"]].append(r)
    pers = {}
    for r in subs:
        pers.setdefault(r["user_id"], []).append((r["starts_at"], r["ends_at"]))
    bonus = {r["user_id"]: r["xp"] for r in bonus}
    now_s = now.strftime(plans.FMT)
    out = {}
    for uid, rows in by_user.items():
        p = pers.get(uid, [])
        premium = any(s <= now_s < e for s, e in p)
        st = stats_from_rows(rows, now, p, bonus.get(uid, 0))
        u = users[uid]
        out[uid] = {"id": uid, "name": u["name"], "handle": u["handle"], "avatar_v": u["avatar_v"], "xp": st["xp"],
                    "count": st["count"], "level": st["level"], "week": st["week_n"],
                    "week_done": st["week_done"], "streak": st["streak"], "league": st["league"],
                    "premium": premium, "online": is_online(u["last_seen"], now), "stats": st,
                    **game.user_style(u, st, premium)}
    return out


def is_online(last_seen, now=None):
    if not last_seen:
        return False
    now = now or datetime.now()
    return now - datetime.strptime(last_seen[:16], booking.FMT) < timedelta(minutes=5)


def leaderboard(conn, now=None, friends_of=None):
    """Рейтинг студентов: по XP за всё время и по занятиям на этой неделе.
    friends_of=id: в ответе ещё и рейтинг среди друзей этого пользователя."""
    now = now or datetime.now()
    stmts = [
        (f"SELECT {USER_CARD_COLS} FROM users WHERE role = 'client'", ()),
        (BOOKING_ROWS_SQL.format(extra=""), ()),
        ("SELECT user_id, starts_at, ends_at FROM subscriptions", ()),
        ("SELECT user_id, SUM(amount) AS xp FROM bonus_xp GROUP BY user_id", ()),
    ]
    if friends_of is not None:
        stmts.append(("SELECT CASE WHEN requester_id = ? THEN addressee_id ELSE requester_id END "
                      "FROM friendships WHERE status = 'accepted' AND (requester_id = ? OR addressee_id = ?)",
                      (friends_of, friends_of, friends_of)))
    res = batch(conn, stmts)
    users = {r["id"]: r for r in res[0].fetchall()}
    entries = list(build_entries(users, res[1].fetchall(), res[2].fetchall(), res[3].fetchall(), now).values())

    def rank(key, pool):
        ordered = sorted(pool, key=lambda e: (-e[key], e["name"].lower()))
        out = []
        for e in ordered:
            better = sum(1 for o in pool if o[key] > e[key])
            tie = sum(1 for o in pool if o[key] == e[key]) > 1
            out.append(dict(e, rank=better + 1, tie=tie))
        return out
    boards = {"xp": rank("xp", entries), "week": rank("week", entries)}
    if friends_of is not None:
        ids = {r[0] for r in res[4].fetchall()} | {friends_of}
        boards["friends"] = rank("xp", [e for e in entries if e["id"] in ids])
    return boards


@bp.route("/leaderboard")
@login_required
def leaderboard_page():
    me = g.user["id"]
    boards = leaderboard(get_db(), friends_of=me)
    tab = request.args.get("tab", "xp")
    if tab not in boards:
        tab = "xp"
    view = {}
    for key in boards:
        score = "week" if key == "week" else "xp"
        rows = [e for e in boards[key] if e[score] > 0 or key == "friends"]
        mine = next((e for e in boards[key] if e["id"] == me), None)
        view[key] = {"top": rows[:20], "score": score,
                     "mine": mine if mine and mine not in rows[:20] else None}
    podium = [e for e in boards["xp"] if e["xp"] > 0][:3]
    return render_template("leaderboard.html", board=view, tab=tab, me=me, podium=podium)


@bp.route("/profile")
@login_required
def profile():
    conn = get_db()
    role = g.user["role"]
    created = g.user["created_at"]
    since = datetime.strptime(created[:10], "%Y-%m-%d").date()
    ctx = {"since": since, "days_with_us": (date.today() - since).days,
           "two_step": two_step_state(conn, g.user)}
    if role == "client":
        h = game.hud()
        d = h["data"]
        ctx["s"] = d["stats"]
        ctx["looks"] = game.cosmetics(d["stats"], d["premium"])
        ctx["sub"] = {"active": d["premium"], "until": plans.fmt_ru(d["premium_until"]),
                      "had": bool(d["periods"])}
        ctx["cur"] = {"title": g.user["title"] or "", "frame": g.user["frame"] or "none",
                      "banner": g.user["banner"] or "violet", "effect": g.user["effect"] or "none"}
        board = leaderboard(conn)["xp"]
        mine = next((e for e in board if e["id"] == g.user["id"]), None)
        ctx["rank"] = mine["rank"] if mine and mine["xp"] > 0 else None
        ctx["rank_total"] = sum(1 for e in board if e["xp"] > 0)
    elif role == "trainer":
        ctx["t"] = trainer_stats(conn, g.user["id"])
    else:
        ctx["a"] = admin_stats(conn)
    return render_template("profile.html", **ctx)


# ---------- фото профиля ----------
AVATAR_MAX = 300 * 1024      # обычное фото (браузер сам сжимает до ~30 КБ, это запас для загрузки без JS)
AVATAR_GIF_MAX = 400 * 1024  # анимированный GIF — только Premium


def image_type(data):
    """Тип картинки по первым байтам (а не по расширению или заголовку от браузера)."""
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return None


def avatar_url(obj):
    """Ссылка на фото пользователя или None (тогда рисуются инициалы). obj — строка users / карточка игрока."""
    try:
        v, uid = obj["avatar_v"], obj["id"]
    except (KeyError, IndexError, TypeError):
        return None
    return url_for("profile.avatar_img", uid=uid, v=v) if v else None


def _avatar_reply(ok, message, status=200):
    if request.accept_mimetypes.best == "application/json" or request.headers.get("X-Requested-With"):
        return jsonify(ok=ok, message=message), status
    flash(message, "success" if ok else "error")
    return redirect(url_for("profile.profile") + "#style")


@bp.route("/avatar/<int:uid>")
@login_required
def avatar_img(uid):
    row = get_db().execute("SELECT mime, data FROM avatars WHERE user_id = ?", (uid,)).fetchone()
    if row is None:
        abort(404)
    resp = Response(bytes(row["data"]), mimetype=row["mime"])
    # ссылка содержит версию (?v=...), поэтому картинку можно кэшировать надолго
    resp.headers["Cache-Control"] = "private, max-age=31536000, immutable"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Content-Security-Policy"] = "default-src 'none'"
    return resp


@bp.route("/profile/avatar", methods=("POST",))
@login_required
@limiter.limit("20 per hour")
def upload_avatar():
    if not g.user["email_verified"]:
        abort(403)
    f = request.files.get("avatar")
    data = f.read(AVATAR_GIF_MAX + 1) if f else b""
    mime = image_type(data)
    if not data or mime is None:
        return _avatar_reply(False, _("Это не картинка. Подойдёт JPG, PNG, WebP или GIF."), 400)
    if mime == "image/gif":
        h = game.hud()
        if not (h and h["premium"]):
            return _avatar_reply(False, _("Анимированные аватарки — в Premium 👑"), 400)
        limit = AVATAR_GIF_MAX
    else:
        limit = AVATAR_MAX
    if len(data) > limit:
        return _avatar_reply(False, _("Файл слишком большой: до {n} КБ.", n=limit // 1024), 400)
    version = secrets.token_hex(4)
    batch(get_db(), [
        ("INSERT OR REPLACE INTO avatars (user_id, mime, data, updated_at) VALUES (?, ?, ?, ?)",
         (g.user["id"], mime, data, datetime.now().strftime("%Y-%m-%d %H:%M:%S"))),
        ("UPDATE users SET avatar_v = ? WHERE id = ?", (version, g.user["id"])),
    ])
    return _avatar_reply(True, _("Фото профиля обновлено ✨"))


@bp.route("/profile/avatar/delete", methods=("POST",))
@login_required
def delete_avatar():
    batch(get_db(), [
        ("DELETE FROM avatars WHERE user_id = ?", (g.user["id"],)),
        ("UPDATE users SET avatar_v = NULL WHERE id = ?", (g.user["id"],)),
    ])
    return _avatar_reply(True, _("Фото удалено — снова показываем инициалы."))
