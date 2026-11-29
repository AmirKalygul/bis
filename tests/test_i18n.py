"""Переводы: каждая строка интерфейса есть на английском и казахском, подстановки совпадают,
переключатель языка работает."""
import re
from pathlib import Path

import pytest

import game
import plans
import schedule
import seed
import userpage
from translations import JS_KEYS, PLURALS, TEXTS

ROOT = Path(__file__).resolve().parent.parent
TPL_CALL = re.compile(r"""_\(\s*(["'])((?:\\.|(?!\1).)*?)\1""", re.S)
PY_CALL = re.compile(r"""_\(\s*((?:"(?:\\.|[^"\\])*"\s*)+)""", re.S)
SLOT = re.compile(r"\{(\w+)\}")


def ui_strings():
    found = set()
    for f in list((ROOT / "templates").rglob("*.html")) + list((ROOT / "templates").rglob("*.txt")):
        found |= {m.group(2) for m in TPL_CALL.finditer(f.read_text(encoding="utf-8"))}
    for f in ROOT.glob("*.py"):
        if f.name == "translations.py":
            continue
        for m in PY_CALL.finditer(f.read_text(encoding="utf-8")):
            found.add("".join(re.findall(r'"((?:\\.|[^"\\])*)"', m.group(1))))
    return found


def data_strings():
    out = set()
    for _xp, name, tag in game.LEVELS:
        out |= {name, tag}
    out |= {lg[2] for lg in game.LEAGUES}
    for items in game.LOOKS.values():
        for name, how, *_ in items.values():
            out |= {name, how}
    for _h, name, _i, text in userpage.DAYPARTS:
        out |= {name, text}
    out |= set(userpage.WD_FULL) | set(schedule.WEEKDAYS)
    st = userpage.stats_from_rows([], None, (), 0)
    for a in st["ach"] + st["quests"]:
        out |= {a["title"], a["text"]}
    for name, desc, *_ in seed.CLASS_TYPES:
        out |= {name, desc}
    for name, desc in seed.HALLS:
        out |= {name, desc}
    for name, _m, _p, tag in plans.PLANS.values():
        out |= {name, tag}
    for _i, title, hint in plans.PERKS:
        out |= {title, hint}
    return out


def test_every_string_is_translated():
    missing = sorted(s for s in ui_strings() | data_strings() | set(JS_KEYS)
                     if s.strip() and not (s in TEXTS and all(TEXTS[s])))
    assert not missing, f"нет перевода: {missing[:20]}"


@pytest.mark.parametrize("ru", sorted(TEXTS))
def test_placeholders_match(ru):
    en, kk = TEXTS[ru]
    want = sorted(SLOT.findall(ru))
    assert sorted(SLOT.findall(en)) == want and sorted(SLOT.findall(kk)) == want, ru


def test_plural_forms():
    from i18n import plural
    from app import create_app
    app = create_app({"TESTING": True, "TURSO_DATABASE_URL": ""})
    for lang, n, word in [("ru", 1, "занятие"), ("ru", 3, "занятия"), ("ru", 11, "занятий"),
                          ("ru", 22, "занятия"), ("en", 1, "class"), ("en", 5, "classes"), ("kk", 5, "сабақ")]:
        with app.test_request_context(headers={"Accept-Language": lang}):
            assert plural(n, "занятие") == word, (lang, n)
    assert set(PLURALS["занятие"]) == {"ru", "en", "kk"}


def test_language_switch(as_client, app):
    html = as_client.get("/").get_data(as_text=True)
    assert '<html lang="ru"' in html and "Расписание" in html
    as_client.get("/lang/en")
    html = as_client.get("/").get_data(as_text=True)
    assert '<html lang="en"' in html and "Schedule" in html and "Book" in html
    as_client.get("/lang/kk")
    html = as_client.get("/").get_data(as_text=True)
    assert '<html lang="kk"' in html and "Кесте" in html
    from db import get_db
    with app.app_context():  # выбор запоминается в аккаунте
        assert get_db().execute("SELECT lang FROM users WHERE email='client@kbtu.kz'").fetchone()[0] == "kk"


def test_language_survives_login(client):
    client.get("/lang/en")
    assert "Log in" in client.get("/login").get_data(as_text=True)
    client.post("/login", data={"email": "client@kbtu.kz", "password": "Client12345"})
    assert "Schedule" in client.get("/").get_data(as_text=True)


def test_browser_language_is_default(client):
    html = client.get("/login", headers={"Accept-Language": "kk-KZ,kk;q=0.9"}).get_data(as_text=True)
    assert '<html lang="kk"' in html


PAGES = {
    "client": ["/", "/my", "/profile", "/leaderboard", "/leaderboard?tab=week", "/leaderboard?tab=friends",
               "/premium", "/premium/checkout/year", "/friends", "/friends?q=тр", "/friends/search?q=trainer",
               "/messages", "/messages/trainer", "/u/trainer", "/stats"],
    "trainer": ["/", "/trainer", "/profile", "/leaderboard", "/friends", "/messages", "/u/client"],
    "admin": ["/", "/admin", "/profile", "/leaderboard", "/friends", "/messages"],
}
ACCOUNTS = {"client": ("client@kbtu.kz", "Client12345"), "trainer": ("trainer@kbtu.kz", "Trainer12345"),
            "admin": ("admin@kbtu.kz", "Admin12345")}


@pytest.mark.parametrize("lang", ["ru", "kk", "en"])
@pytest.mark.parametrize("role", ["client", "premium", "trainer", "admin"])
def test_all_pages_render_in_every_language(app, client, lang, role):
    from conftest import login
    from db import get_db
    if role == "premium":
        import premium
        with app.app_context():
            uid = get_db().execute("SELECT id FROM users WHERE email = 'client@kbtu.kz'").fetchone()[0]
            premium.activate(get_db(), uid, "year", "4242")
    login(client, *ACCOUNTS["client" if role == "premium" else role])
    client.get(f"/lang/{lang}")
    for url in PAGES["client" if role == "premium" else role]:
        r = client.get(url)
        assert r.status_code == 200, (lang, role, url, r.status_code)
        assert f'lang="{lang}"' in r.get_data(as_text=True) or url.startswith("/friends/search")
    for url in ("/login", "/register"):
        anon = app.test_client()
        anon.get(f"/lang/{lang}")
        assert anon.get(url).status_code == 200


def test_lang_switch_does_not_redirect_offsite(client):
    r = client.get("/lang/en", headers={"Referer": "https://evil.example/phish"})
    assert r.status_code == 302 and "evil.example" not in r.headers["Location"]
