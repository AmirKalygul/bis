import os
import secrets
import time
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv
from flask import Flask, render_template
from werkzeug.middleware.proxy_fix import ProxyFix

import auth
import db
import game
import i18n
import insights
import premium
import schedule
import social
import staff
import userpage
from extensions import csrf, limiter
from i18n import _

load_dotenv()
BASE_DIR = Path(__file__).resolve().parent

# Сервер PythonAnywhere живёт по UTC, а расписание и «сегодня» — по времени Алматы (UTC+5).
# Без этого занятие в 08:00 считалось бы «ещё не начавшимся» до 13:00.
# POSIX-строка не зависит от версии базы часовых поясов на сервере. На Windows (tzset нет) не трогаем.
if hasattr(time, "tzset"):
    os.environ["TZ"] = os.environ.get("APP_TZ") or "<+05>-5"
    time.tzset()

# Иконка и цвет (оттенок HSL) каждого типа занятий
ICONS = {"Йога": "🧘", "Кроссфит": "🔥", "Силовая тренировка": "🏋️", "Кардио": "🏃",
         "Пилатес": "🤸", "Стретчинг": "🌿", "Бокс": "🥊", "Зумба": "💃", "HIIT": "⚡"}
HUES = {"Йога": 160, "Кроссфит": 15, "Силовая тренировка": 265, "Кардио": 195,
        "Пилатес": 320, "Стретчинг": 130, "Бокс": 0, "Зумба": 330, "HIIT": 45}


def create_app(test_config=None):
    app = Flask(__name__)

    if os.environ.get("BEHIND_PROXY") == "1":
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    secret = os.environ.get("SECRET_KEY")
    if not secret or secret == "change-me":
        # Для разработки: временный ключ (сессии сбросятся при перезапуске).
        secret = secrets.token_hex(32)
        print("⚠ SECRET_KEY не задан — используется временный ключ. См. .env.example")

    app.config.update(
        SECRET_KEY=secret,
        DATABASE=str(BASE_DIR / "instance" / "fitnessit.db"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE") == "1",  # включить за HTTPS
        PERMANENT_SESSION_LIFETIME=timedelta(days=30),  # «запомнить меня» на телефоне
        MAX_CONTENT_LENGTH=512 * 1024,  # с запасом под фото профиля (GIF у Premium до 400 КБ)
        # облачная база Turso; пусто — локальный файл SQLite
        TURSO_DATABASE_URL=os.environ.get("TURSO_DATABASE_URL", ""),
        TURSO_AUTH_TOKEN=os.environ.get("TURSO_AUTH_TOKEN", ""),
        # почта (Gmail: smtp.gmail.com, 587, логин — адрес Gmail, пароль — «пароль приложения»)
        MAIL_SERVER=os.environ.get("MAIL_SERVER", "smtp.gmail.com"),
        MAIL_PORT=int(os.environ.get("MAIL_PORT", 587)),
        MAIL_USERNAME=os.environ.get("MAIL_USERNAME", ""),
        MAIL_PASSWORD=os.environ.get("MAIL_PASSWORD", "").replace(" ", ""),
        MAIL_SENDER_NAME=os.environ.get("MAIL_SENDER_NAME", "FitnessIT KBTU"),
        # Brevo (HTTPS API): если задан ключ, письма идут через него, а SMTP остаётся запасным
        BREVO_API_KEY=os.environ.get("BREVO_API_KEY", "").strip(),
        MAIL_FROM=os.environ.get("MAIL_FROM", "").strip(),  # отправитель, подтверждённый в Brevo
        PREFERRED_URL_SCHEME=os.environ.get("URL_SCHEME", "http"),
        # двухэтапный вход — по желанию человека (включается в профиле). TWO_STEP_LOGIN=0 — общий
        # рубильник: функция скрыта и код при входе не просят никого (на случай сбоя почты)
        TWO_STEP_LOGIN=os.environ.get("TWO_STEP_LOGIN", "1") != "0",
    )

    if test_config:
        app.config.update(test_config)

    csrf.init_app(app)
    limiter.init_app(app)
    db.init_app(app)
    i18n.init_app(app)
    app.register_blueprint(auth.bp)
    app.register_blueprint(schedule.bp)
    app.register_blueprint(staff.bp)
    app.register_blueprint(userpage.bp)
    app.register_blueprint(premium.bp)
    app.register_blueprint(social.bp)
    app.register_blueprint(insights.bp)
    game.init_app(app)

    app.jinja_env.filters["cicon"] = lambda n: ICONS.get(n, "💪")
    app.jinja_env.filters["chue"] = lambda n: HUES.get(n, 270)
    app.jinja_env.filters["tenge"] = lambda n: f"{n:,}".replace(",", " ") + " ₸"
    def person_name(name):
        """«Тренер Алия» -> «Coach Алия» / «Жаттықтырушы Алия»: приставка переводится, имя остаётся."""
        if name and name.startswith("Тренер "):
            return f"{_('Тренер')} {name[7:]}"
        return name

    app.jinja_env.filters["pname"] = person_name
    app.jinja_env.globals["ava"] = userpage.avatar_url
    app.jinja_env.filters["hue"] = lambda s: sum(ord(c) * (i + 7) for i, c in enumerate(s or "")) % 360
    app.jinja_env.filters["initials"] = lambda s: "".join(w[0] for w in (s or "?").split()[:2]).upper()

    @app.route("/")
    @auth.login_required
    def home():
        return schedule.render_schedule()

    def error_page(code, text):
        return render_template("error.html", code=code, text=text), code

    @app.errorhandler(403)
    def forbidden(_e):
        return error_page(403, _("Нет доступа к этой странице."))

    @app.errorhandler(404)
    def not_found(_e):
        return error_page(404, _("Страница не найдена."))

    @app.errorhandler(429)
    def too_many(_e):
        return error_page(429, _("Слишком много попыток. Подождите минуту."))

    @app.errorhandler(400)
    def bad_request(_e):
        return error_page(400, _("Некорректный запрос или устаревшая форма."))

    @app.errorhandler(500)
    def server_error(_e):
        return error_page(500, _("Что-то пошло не так."))

    return app


app = create_app()

if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
