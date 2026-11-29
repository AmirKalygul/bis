"""Языки интерфейса: русский (основной), казахский, английский.

Строки в коде и шаблонах пишутся по-русски и оборачиваются в _(): {{ _("Расписание") }}.
Переводы лежат в translations.py (ключ — русская строка). Подстановки: _("Ещё {n} XP", n=5).
Названия из базы (занятия, залы) переводятся фильтром: {{ s.class_name|tr }}.
"""
from urllib.parse import urlparse

from flask import Blueprint, g, has_request_context, redirect, request, session, url_for

from translations import JS_KEYS, PLURALS, TEXTS

bp = Blueprint("i18n", __name__)

LANGS = {"ru": "Русский", "kk": "Қазақша", "en": "English"}
SHORT = {"ru": "RU", "kk": "KZ", "en": "EN"}
DEFAULT = "ru"
_COL = {"en": 0, "kk": 1}


def current():
    """Язык текущего запроса: выбор в сессии → настройка аккаунта → браузер → русский."""
    if not has_request_context():
        return DEFAULT
    if "lang" in g:
        return g.lang
    lang = session.get("lang")
    user = g.get("user")
    if lang not in LANGS and user is not None:
        lang = user["lang"] if "lang" in user.keys() else None
    if lang not in LANGS:
        lang = request.accept_languages.best_match(list(LANGS)) or DEFAULT
    if "user" in g:  # пользователь уже загружен — можно запомнить до конца запроса
        g.lang = lang
    return lang


def gettext(text, **kw):
    lang = current()
    if lang != DEFAULT and text:
        tr = TEXTS.get(text)
        if tr and tr[_COL[lang]]:
            text = tr[_COL[lang]]
    return text.format(**kw) if kw else text


_ = gettext


def plural(n, key):
    """Форма слова для числа: plural(5, "занятие") -> «занятий» / «classes» / «сабақ»."""
    lang = current()
    forms = PLURALS[key][lang]
    if lang == "ru":
        n = abs(int(n))
        idx = 0 if n % 10 == 1 and n % 100 != 11 else 1 if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else 2
    elif lang == "en":
        idx = 0 if n == 1 else 1
    else:
        idx = 0  # в казахском после числа слово не меняется
    return forms[min(idx, len(forms) - 1)]


def js_texts():
    """Строки для app.js на текущем языке."""
    return {k: gettext(k) for k in JS_KEYS}


def safe_back(default):
    """Назад на страницу, откуда пришли, но только внутри сайта (без открытого редиректа)."""
    ref = request.referrer
    if ref:
        u = urlparse(ref)
        if u.netloc == request.host and u.path.startswith("/"):
            return redirect(u.path + (f"?{u.query}" if u.query else ""))
    return redirect(default)


@bp.route("/lang/<code>")
def set_lang(code):
    if code in LANGS:
        session["lang"] = code
        g.lang = code
        user = g.get("user")
        if user is not None:
            from db import get_db
            get_db().execute("UPDATE users SET lang = ? WHERE id = ?", (code, user["id"]))
    return safe_back(url_for("home"))


def init_app(app):
    app.register_blueprint(bp)
    app.jinja_env.globals.update(_=gettext, pl=plural, LANGS=LANGS, LANG_SHORT=SHORT, js_texts=js_texts,
                                  current_lang=current)
    app.jinja_env.filters["tr"] = gettext

    @app.context_processor
    def inject_lang():
        return {"lang": current()}
