"""Регистрация с кодом из письма, вход, выход.

Аккаунт НЕ создаётся, пока человек не введёт 6-значный код, отправленный на @kbtu.kz:
данные формы лежат в таблице signup_codes (пароль — уже хешем, код — HMAC-хешем),
пользователь появляется в users только после верного кода.
"""
import hashlib
import hmac
import re
import secrets
import sqlite3
from datetime import datetime, timedelta
from functools import wraps

from flask import (Blueprint, abort, current_app, flash, g, redirect, render_template,
                   request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

import mailer
from db import batch, get_db, unique_handle
from extensions import limiter
from i18n import _

bp = Blueprint("auth", __name__)

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_NAME, MAX_EMAIL, MAX_PASSWORD = 60, 120, 128
MIN_PASSWORD = 8
EMAIL_DOMAIN = "@kbtu.kz"

CODE_TTL = timedelta(minutes=15)      # сколько живёт код
# не чаще одного письма в 2 минуты: частые одинаковые письма почта (Outlook у KBTU) считает спамом
RESEND_AFTER = timedelta(minutes=2)
MAX_ATTEMPTS = 5                      # неверных вводов на один код
TS = "%Y-%m-%d %H:%M:%S"


# ---------- пользователь в запросе ----------
USER_COLS = ("id, name, email, role, email_verified, title, frame, banner, effect, "
             "COALESCE(handle, 'id' || id) AS handle, lang, "
             "created_at, last_seen, avatar_v, two_step")
# частые фоновые запросы (чат, счётчики): им не нужна статистика игрока — меньше работы базе
LIGHT_ENDPOINTS = {"social.api_pulse", "social.api_chat", "social.api_send"}
# картинки (фото профиля): на странице их десятки — нужен только сам пользователь, без счётчиков и записи
MINIMAL_ENDPOINTS = {"profile.avatar_img"}
SEEN_EVERY = timedelta(minutes=2)  # как часто обновлять «был в сети»


@bp.before_app_request
def load_user():
    user_id = session.get("user_id")
    g.user = None
    g.badges = {}
    if request.endpoint == "static":
        return  # CSS/JS/картинкам пользователь не нужен — не ходим в базу
    if user_id is None:
        return
    if request.endpoint in MINIMAL_ENDPOINTS:
        g.user = get_db().execute(f"SELECT {USER_COLS} FROM users WHERE id = ?", (user_id,)).fetchone()
        return
    import game
    now = _now()
    monday = (now.date() - timedelta(days=now.weekday())).isoformat()
    light = request.endpoint in LIGHT_ENDPOINTS
    # пользователь, счётчики для шапки и статистика — одним обращением к базе (только чтение)
    res = batch(get_db(), [
        (f"SELECT {USER_COLS} FROM users WHERE id = ?", (user_id,)),
        ("SELECT (SELECT COUNT(*) FROM messages WHERE recipient_id = ? AND read_at IS NULL), "
         "(SELECT COUNT(*) FROM friendships WHERE addressee_id = ? AND status = 'pending'), "
         "(SELECT COUNT(*) FROM duels WHERE opponent_id = ? AND status = 'pending' AND week = ?)",
         (user_id, user_id, user_id, monday)),
        *([] if light else game.client_queries(user_id)),
    ])
    g.user = res[0].fetchone()
    if g.user is None:
        return
    msgs, reqs, duels = res[1].fetchone()
    g.badges = {"messages": msgs, "requests": reqs, "duels": duels, "social": reqs + duels}
    if g.user["role"] == "client" and not light:
        g.prefetch = (g.user["id"], [c.fetchall() for c in res[2:]])
    # «был в сети» пишем не чаще раза в 2 минуты, а не на каждом запросе
    stale = (now - SEEN_EVERY).strftime(TS)
    if not g.user["last_seen"] or g.user["last_seen"] < stale:
        get_db().execute("UPDATE users SET last_seen = ? WHERE id = ?", (now.strftime(TS), user_id))


def start_session(user_id):
    """Новая сессия после входа: всё старое стираем, но выбранный язык оставляем."""
    lang = session.get("lang")
    session.clear()
    session.permanent = True  # не разлогинивать при закрытии браузера (30 дней)
    session["user_id"] = user_id
    if lang:
        session["lang"] = lang
        get_db().execute("UPDATE users SET lang = ? WHERE id = ? AND lang IS NULL", (lang, user_id))


def reset_session():
    lang = session.get("lang")
    session.clear()
    if lang:
        session["lang"] = lang


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            return redirect(url_for("auth.login"))
        return view(*args, **kwargs)
    return wrapped


def verified_required(view):
    """Страховка: действия только для подтверждённых аккаунтов."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            return redirect(url_for("auth.login"))
        if not g.user["email_verified"]:
            reset_session()
            flash(_("Сначала подтверди почту кодом из письма."), "error")
            return redirect(url_for("auth.login"))
        return view(*args, **kwargs)
    return wrapped


# ---------- коды ----------
def _code_hash(email, code):
    key = current_app.config["SECRET_KEY"].encode()
    return hmac.new(key, f"{email}:{code}".encode(), hashlib.sha256).hexdigest()


def _now():
    return datetime.now()


def issue_code(conn, email, name, password_hash):
    """Создаёт (или заменяет) код для email и отправляет письмо. Возвращает True, если ушло."""
    code = f"{secrets.randbelow(10 ** 6):06d}"
    now = _now()
    conn.execute(
        "INSERT OR REPLACE INTO signup_codes (email, name, password_hash, code_hash, expires_at, sent_at, attempts) "
        "VALUES (?, ?, ?, ?, ?, ?, 0)",
        (email, name, password_hash, _code_hash(email, code),
         (now + CODE_TTL).strftime(TS), now.strftime(TS)))
    sent = mailer.send(email, _("{code} — код для FitnessIT KBTU", code=code), "code",
                       name=name, code=code, minutes=int(CODE_TTL.total_seconds() // 60))
    if not sent and not mailer.configured() and current_app.debug:
        flash(_("Почта не настроена. Код для теста: {code}", code=code), "info")
    return sent


def _login_code_hash(user_id, code):
    # отдельный «домен» хеша: код входа нельзя подсунуть вместо кода регистрации и наоборот
    return _code_hash(f"login:{user_id}", code)


def _setup_code_hash(user_id, code):
    return _code_hash(f"setup:{user_id}", code)


def _send_user_code(conn, table, hasher, user_id, email, name, template, subject):
    """Новый одноразовый код для пользователя (старый перестаёт работать) + письмо.
    table — только наши константы (login_codes / two_step_codes), не пользовательский ввод."""
    code = f"{secrets.randbelow(10 ** 6):06d}"
    now = _now()
    conn.execute(
        f"INSERT OR REPLACE INTO {table} (user_id, code_hash, expires_at, sent_at, attempts) "
        "VALUES (?, ?, ?, ?, 0)",
        (user_id, hasher(user_id, code), (now + CODE_TTL).strftime(TS), now.strftime(TS)))
    sent = mailer.send(email, subject(code), template,
                       name=name, code=code, minutes=int(CODE_TTL.total_seconds() // 60))
    if not sent and not mailer.configured() and current_app.debug:
        flash(_("Почта не настроена. Код для теста: {code}", code=code), "info")
    return sent


def issue_login_code(conn, user_id, email, name):
    """Код второго шага входа. True, если письмо ушло."""
    return _send_user_code(conn, "login_codes", _login_code_hash, user_id, email, name, "login_code",
                           lambda code: _("{code} — код для входа в FitnessIT KBTU", code=code))


def issue_setup_code(conn, user_id, email, name):
    """Код для включения двухэтапного входа в профиле. True, если письмо ушло."""
    return _send_user_code(conn, "two_step_codes", _setup_code_hash, user_id, email, name, "setup_code",
                           lambda code: _("{code} — код для включения двухэтапного входа", code=code))


def _pending_login():
    """Строка кода для пользователя, который ввёл верный пароль и ждёт второй шаг (иначе None)."""
    user_id = session.get("login_user_id")
    if not user_id:
        return None
    return get_db().execute(
        "SELECT c.user_id, c.code_hash, c.expires_at, c.sent_at, c.attempts, u.email, u.name "
        "FROM login_codes c JOIN users u ON u.id = c.user_id WHERE c.user_id = ?", (user_id,)).fetchone()


def _pending():
    email = session.get("signup_email")
    if not email:
        return None
    return get_db().execute("SELECT * FROM signup_codes WHERE email = ?", (email,)).fetchone()


def _validate(name, email, password, confirm):
    if not name or not email or not password:
        return _("Заполните все поля.")
    if len(name) > MAX_NAME:
        return _("Имя не длиннее {n} символов.", n=MAX_NAME)
    if len(email) > MAX_EMAIL or not EMAIL_RE.match(email):
        return _("Введите корректный email.")
    if not email.endswith(EMAIL_DOMAIN):
        return _("Нужен университетский email вида you{domain}.", domain=EMAIL_DOMAIN)
    if len(password) < MIN_PASSWORD:
        return _("Пароль — минимум {n} символов.", n=MIN_PASSWORD)
    if len(password) > MAX_PASSWORD:
        return _("Пароль не длиннее {n} символов.", n=MAX_PASSWORD)
    if password != confirm:
        return _("Пароли не совпадают.")
    return None


# ---------- регистрация ----------
@bp.route("/register", methods=("GET", "POST"))
@limiter.limit("10 per hour", methods=["POST"])
def register():
    if g.user:
        return redirect(url_for("home"))

    form = {"name": "", "email": ""}
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        form = {"name": name, "email": email}

        error = _validate(name, email, password, request.form.get("confirm", ""))
        conn = get_db()
        if error is None:
            user = conn.execute("SELECT email_verified FROM users WHERE email = ?", (email,)).fetchone()
            if user is not None and user["email_verified"]:
                error = _("Аккаунт с таким email уже существует. Войдите.")
        if error is None:
            if issue_code(conn, email, name, generate_password_hash(password)):
                flash(_("Мы отправили 6-значный код на {email}. Письмо может идти несколько минут, "
                        "проверь и папку «Нежелательная почта».", email=email), "success")
            else:
                flash(_("Не удалось отправить письмо. Нажми «Отправить код ещё раз»."), "error")
            reset_session()
            session["signup_email"] = email
            return redirect(url_for("auth.confirm"))
        flash(error, "error")

    return render_template("register.html", form=form)


@bp.route("/register/confirm", methods=("GET", "POST"))
@limiter.limit("20 per 10 minutes", methods=["POST"])
def confirm():
    import game
    if g.user:
        return redirect(url_for("home"))
    row = _pending()
    if row is None:
        email = session.get("signup_email")
        done = email and get_db().execute(
            "SELECT 1 FROM users WHERE email = ? AND email_verified = 1", (email,)).fetchone()
        if done:
            # код уже принят (например, форма ушла дважды): сессию не трогаем,
            # чтобы не затереть вход, который выдал первый запрос
            return redirect(url_for("home"))
        flash(_("Начни регистрацию заново."), "error")
        return redirect(url_for("auth.register"))

    if request.method == "POST":
        code = re.sub(r"\D", "", request.form.get("code", ""))
        conn = get_db()
        now = _now().strftime(TS)
        if row["expires_at"] < now:
            flash(_("Код устарел. Нажми «Отправить код ещё раз»."), "error")
        elif row["attempts"] >= MAX_ATTEMPTS:
            flash(_("Слишком много попыток. Запроси новый код."), "error")
        elif len(code) != 6 or not hmac.compare_digest(_code_hash(row["email"], code), row["code_hash"]):
            conn.execute("UPDATE signup_codes SET attempts = attempts + 1 WHERE email = ?", (row["email"],))
            left = MAX_ATTEMPTS - row["attempts"] - 1
            flash(_("Неверный код. Осталось попыток: {n}.", n=left) if left > 0
                  else _("Неверный код. Попытки закончились — запроси новый."), "error")
        else:
            existing = conn.execute("SELECT id, email_verified FROM users WHERE email = ?",
                                    (row["email"],)).fetchone()
            if existing is not None and existing["email_verified"]:
                conn.execute("DELETE FROM signup_codes WHERE email = ?", (row["email"],))
                reset_session()
                flash(_("Аккаунт уже подтверждён. Войдите."), "success")
                return redirect(url_for("auth.login"))
            try:
                if existing is not None:  # старый неподтверждённый аккаунт
                    conn.execute("UPDATE users SET name = ?, password_hash = ?, email_verified = 1 WHERE id = ?",
                                 (row["name"], row["password_hash"], existing["id"]))
                    user_id = existing["id"]
                else:
                    cur = conn.execute(
                        "INSERT INTO users (name, email, password_hash, email_verified, handle) "
                        "VALUES (?, ?, ?, 1, ?)",
                        (row["name"], row["email"], row["password_hash"], unique_handle(conn, row["email"])))
                    user_id = cur.lastrowid
            except sqlite3.IntegrityError:
                # параллельный запрос с тем же кодом уже создал аккаунт — не трогаем сессию
                return redirect(url_for("home"))
            conn.execute("DELETE FROM signup_codes WHERE email = ?", (row["email"],))
            game.give_bonus(conn, user_id, "verify", game.VERIFY_BONUS)
            start_session(user_id)
            flash(_("Добро пожаловать, {name}! Почта подтверждена: +{xp} XP 🎉",
                    name=row["name"], xp=game.VERIFY_BONUS), "levelup")
            return redirect(url_for("home"))

    wait = 0
    sent_at = datetime.strptime(row["sent_at"], TS)
    left = (sent_at + RESEND_AFTER - _now()).total_seconds()
    if left > 0:
        wait = int(left) + 1
    return render_template("confirm.html", email=row["email"], wait=wait,
                           minutes=int(CODE_TTL.total_seconds() // 60))


@bp.route("/register/resend", methods=("POST",))
@limiter.limit("5 per hour")
def resend_code():
    row = _pending()
    if row is None:
        return redirect(url_for("auth.register"))
    left = (datetime.strptime(row["sent_at"], TS) + RESEND_AFTER - _now()).total_seconds()
    if left > 0:
        flash(_("Новый код можно запросить через {n} с. "
                "Прошлое письмо может ещё идти, проверь «Нежелательную почту».", n=int(left) + 1), "error")
    elif issue_code(get_db(), row["email"], row["name"], row["password_hash"]):
        flash(_("Новый код отправлен на {email}.", email=row["email"]), "success")
    else:
        flash(_("Не удалось отправить письмо. Попробуй позже."), "error")
    return redirect(url_for("auth.confirm"))


# ---------- вход / выход ----------
@bp.route("/login", methods=("GET", "POST"))
@limiter.limit("5 per minute", methods=["POST"])
def login():
    if g.user:
        return redirect(url_for("home"))

    email = ""
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        conn = get_db()
        user = conn.execute(
            "SELECT id, name, password_hash, email_verified, two_step FROM users WHERE email = ?", (email,)
        ).fetchone()

        if user is None or not check_password_hash(user["password_hash"], password):
            flash(_("Неверный email или пароль."), "error")
        elif not user["email_verified"]:
            # аккаунт, созданный до появления кодов: сначала подтверждение.
            # Свежий код не перевыпускаем — иначе каждый вход слал бы новое письмо.
            pending = conn.execute("SELECT sent_at FROM signup_codes WHERE email = ?", (email,)).fetchone()
            fresh = pending and datetime.strptime(pending["sent_at"], TS) + RESEND_AFTER > _now()
            if not fresh:
                issue_code(conn, email, user["name"], user["password_hash"])
            reset_session()
            session["signup_email"] = email
            flash(_("Подтверди почту: код отправлен на {email}.", email=email), "success")
            return redirect(url_for("auth.confirm"))
        elif not (user["two_step"] and two_step_available()):  # по умолчанию выключено: код просят только тех, кто включил
            start_session(user["id"])
            return redirect(url_for("home"))
        else:
            # Второй шаг: пароль верный, но войти можно только с кодом из письма.
            # Пока код не введён, сессии пользователя нет: в session лежит лишь «ожидающий» id.
            # Свежий код не перевыпускаем: иначе каждый ввод пароля слал бы новое письмо.
            pending = conn.execute("SELECT sent_at FROM login_codes WHERE user_id = ?",
                                   (user["id"],)).fetchone()
            fresh = pending and datetime.strptime(pending["sent_at"], TS) + RESEND_AFTER > _now()
            sent = fresh or issue_login_code(conn, user["id"], email, user["name"])
            reset_session()
            session["login_user_id"] = user["id"]
            if sent:
                flash(_("Мы отправили код для входа на {email}.", email=email), "success")
            else:
                flash(_("Не удалось отправить письмо. Нажми «Отправить код ещё раз»."), "error")
            return redirect(url_for("auth.login_verify"))

    return render_template("login.html", email=email)


@bp.route("/login/verify", methods=("GET", "POST"))
@limiter.limit("20 per 10 minutes", methods=["POST"])
def login_verify():
    if g.user:
        return redirect(url_for("home"))
    row = _pending_login()
    if row is None:
        reset_session()
        flash(_("Сессия входа устарела. Войди заново."), "error")
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        conn = get_db()
        user_id = row["user_id"]
        code = re.sub(r"\D", "", request.form.get("code", ""))
        if row["expires_at"] < _now().strftime(TS):
            flash(_("Код устарел. Нажми «Отправить код ещё раз»."), "error")
        else:
            # попытка списывается одним атомарным запросом ДО проверки кода:
            # параллельными запросами больше MAX_ATTEMPTS догадок не сделать
            used = conn.execute(
                "UPDATE login_codes SET attempts = attempts + 1 WHERE user_id = ? AND attempts < ?",
                (user_id, MAX_ATTEMPTS))
            if used.rowcount == 0:
                flash(_("Слишком много попыток. Запроси новый код."), "error")
            elif len(code) != 6 or not hmac.compare_digest(_login_code_hash(user_id, code), row["code_hash"]):
                left = MAX_ATTEMPTS - row["attempts"] - 1
                flash(_("Неверный код. Осталось попыток: {n}.", n=left) if left > 0
                      else _("Неверный код. Попытки закончились — запроси новый."), "error")
            else:
                conn.execute("DELETE FROM login_codes WHERE user_id = ?", (user_id,))  # код одноразовый
                start_session(user_id)
                return redirect(url_for("home"))

    left = (datetime.strptime(row["sent_at"], TS) + RESEND_AFTER - _now()).total_seconds()
    return render_template("login_verify.html", email=row["email"], wait=int(left) + 1 if left > 0 else 0,
                           minutes=int(CODE_TTL.total_seconds() // 60))


@bp.route("/login/resend", methods=("POST",))
@limiter.limit("5 per hour")
def login_resend():
    row = _pending_login()
    if row is None:
        reset_session()
        flash(_("Сессия входа устарела. Войди заново."), "error")
        return redirect(url_for("auth.login"))
    left = (datetime.strptime(row["sent_at"], TS) + RESEND_AFTER - _now()).total_seconds()
    if left > 0:
        flash(_("Новый код можно запросить через {n} с. "
                "Прошлое письмо может ещё идти, проверь «Нежелательную почту».", n=int(left) + 1), "error")
    elif issue_login_code(get_db(), row["user_id"], row["email"], row["name"]):
        flash(_("Новый код отправлен на {email}.", email=row["email"]), "success")
    else:
        flash(_("Не удалось отправить письмо. Попробуй позже."), "error")
    return redirect(url_for("auth.login_verify"))


@bp.route("/logout", methods=("POST",))
def logout():
    reset_session()
    return redirect(url_for("auth.login"))


# ---------- двухэтапный вход: включение и выключение в профиле ----------
def two_step_available():
    """Общий рубильник TWO_STEP_LOGIN=0: функция скрыта, код при входе не просят никого."""
    return bool(current_app.config.get("TWO_STEP_LOGIN", True))


def two_step_state(conn, user):
    """Что показать в разделе «Безопасность входа» профиля."""
    on = bool(user["two_step"])
    pending, wait = False, 0
    if not on:
        row = conn.execute("SELECT sent_at, expires_at FROM two_step_codes WHERE user_id = ?",
                           (user["id"],)).fetchone()
        if row is not None and row["expires_at"] >= _now().strftime(TS):
            pending = True
            left = (datetime.strptime(row["sent_at"], TS) + RESEND_AFTER - _now()).total_seconds()
            wait = int(left) + 1 if left > 0 else 0
    return {"available": two_step_available(), "on": on, "pending": pending, "wait": wait,
            "email": user["email"], "minutes": int(CODE_TTL.total_seconds() // 60)}


def _to_security():
    return redirect(url_for("profile.profile") + "#security")


@bp.route("/profile/two-step/start", methods=("POST",))
@login_required
@verified_required
@limiter.limit("10 per hour")
def two_step_start():
    """Шаг 1 включения: шлём код на почту. Включаем только после ввода кода, чтобы человек
    не заблокировал себя, если письма до него не доходят."""
    if not two_step_available():
        abort(404)
    if g.user["two_step"]:
        return _to_security()
    conn = get_db()
    row = conn.execute("SELECT sent_at FROM two_step_codes WHERE user_id = ?", (g.user["id"],)).fetchone()
    left = (datetime.strptime(row["sent_at"], TS) + RESEND_AFTER - _now()).total_seconds() if row else 0
    if left > 0:
        flash(_("Новый код можно запросить через {n} с. "
                "Прошлое письмо может ещё идти, проверь «Нежелательную почту».", n=int(left) + 1), "error")
    elif issue_setup_code(conn, g.user["id"], g.user["email"], g.user["name"]):
        flash(_("Мы отправили код на {email}. Введи его ниже, чтобы включить двухэтапный вход.",
                email=g.user["email"]), "success")
    else:
        flash(_("Не удалось отправить письмо. Попробуй позже."), "error")
    return _to_security()


@bp.route("/profile/two-step/confirm", methods=("POST",))
@login_required
@verified_required
@limiter.limit("20 per 10 minutes")
def two_step_confirm():
    """Шаг 2 включения: верный код из письма включает защиту."""
    if not two_step_available():
        abort(404)
    conn, user_id = get_db(), g.user["id"]
    row = conn.execute("SELECT * FROM two_step_codes WHERE user_id = ?", (user_id,)).fetchone()
    code = re.sub(r"\D", "", request.form.get("code", ""))
    if row is None:
        flash(_("Сначала запроси код."), "error")
    elif row["expires_at"] < _now().strftime(TS):
        flash(_("Код устарел. Нажми «Отправить код ещё раз»."), "error")
    else:
        # попытка списывается атомарно до проверки кода (см. login_verify)
        used = conn.execute("UPDATE two_step_codes SET attempts = attempts + 1 "
                            "WHERE user_id = ? AND attempts < ?", (user_id, MAX_ATTEMPTS))
        if used.rowcount == 0:
            flash(_("Слишком много попыток. Запроси новый код."), "error")
        elif len(code) != 6 or not hmac.compare_digest(_setup_code_hash(user_id, code), row["code_hash"]):
            left = MAX_ATTEMPTS - row["attempts"] - 1
            flash(_("Неверный код. Осталось попыток: {n}.", n=left) if left > 0
                  else _("Неверный код. Попытки закончились — запроси новый."), "error")
        else:
            batch(conn, [("UPDATE users SET two_step = 1 WHERE id = ?", (user_id,)),
                         ("DELETE FROM two_step_codes WHERE user_id = ?", (user_id,))])
            flash(_("Двухэтапный вход включён ✅"), "success")
    return _to_security()


@bp.route("/profile/two-step/disable", methods=("POST",))
@login_required
@verified_required
@limiter.limit("10 per hour")
def two_step_disable():
    """Выключить можно только с паролем: чужая открытая вкладка не снимет защиту."""
    conn, user_id = get_db(), g.user["id"]
    row = conn.execute("SELECT password_hash FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None or not check_password_hash(row["password_hash"], request.form.get("password", "")):
        flash(_("Неверный пароль."), "error")
    else:
        batch(conn, [("UPDATE users SET two_step = 0 WHERE id = ?", (user_id,)),
                     ("DELETE FROM two_step_codes WHERE user_id = ?", (user_id,)),
                     ("DELETE FROM login_codes WHERE user_id = ?", (user_id,))])
        flash(_("Двухэтапный вход выключен."), "success")
    return _to_security()
