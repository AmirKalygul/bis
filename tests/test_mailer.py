"""Отправка писем: Brevo по HTTPS, при ошибке — запасной SMTP. Сеть подменяется, наружу ничего не уходит."""
import pytest

import mailer

BREVO = {"BREVO_API_KEY": "xkeysib-test", "MAIL_FROM": "noreply@example.kz",
         "MAIL_SENDER_NAME": "FitnessIT KBTU"}
SMTP = {"MAIL_USERNAME": "bot@gmail.com", "MAIL_PASSWORD": "app-password",
        "MAIL_SERVER": "smtp.gmail.com", "MAIL_PORT": 587}


class FakeResponse:
    def __init__(self, status, text=""):
        self.status_code, self.text = status, text


class FakeSMTP:
    sent = []

    def __init__(self, host, port, timeout=None):
        self.host = host

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, context=None):
        pass

    def login(self, user, password):
        pass

    def send_message(self, msg):
        FakeSMTP.sent.append(msg)


@pytest.fixture()
def net(monkeypatch):
    """Подменяет HTTP и SMTP. net["status"] — что ответит Brevo."""
    state = {"status": 201, "posts": []}

    def fake_post(url, **kw):
        state["posts"].append((url, kw))
        return FakeResponse(state["status"], '{"code":"unauthorized"}')

    FakeSMTP.sent = []
    monkeypatch.setattr(mailer.requests, "post", fake_post)
    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    return state


def test_brevo_sends_when_configured(app, net):
    with app.app_context():
        assert mailer.deliver({**BREVO, **SMTP}, "neo@kbtu.kz", "123456 — код", "текст", "<b>html</b>")
    url, kw = net["posts"][0]
    assert url == mailer.BREVO_URL and kw["headers"]["api-key"] == "xkeysib-test"
    body = kw["json"]
    assert body["sender"] == {"name": "FitnessIT KBTU", "email": "noreply@example.kz"}
    assert body["to"] == [{"email": "neo@kbtu.kz"}] and body["subject"] == "123456 — код"
    assert body["textContent"] == "текст" and body["htmlContent"] == "<b>html</b>"
    assert not FakeSMTP.sent  # запасной SMTP не понадобился


def test_falls_back_to_smtp_when_brevo_fails(app, net):
    net["status"] = 401
    with app.app_context():
        assert mailer.deliver({**BREVO, **SMTP}, "neo@kbtu.kz", "Тема", "текст", "<b>html</b>")
    assert len(net["posts"]) == 1 and len(FakeSMTP.sent) == 1
    assert FakeSMTP.sent[0]["To"] == "neo@kbtu.kz"


def test_returns_false_when_everything_fails(app, net):
    net["status"] = 500
    with app.app_context():
        assert mailer.deliver(BREVO, "neo@kbtu.kz", "Тема", "текст", "<b>html</b>") is False


def test_smtp_only_without_brevo_key(app, net):
    with app.app_context():
        assert mailer.deliver(SMTP, "neo@kbtu.kz", "Тема", "текст", "<b>html</b>")
    assert not net["posts"] and len(FakeSMTP.sent) == 1


def test_brevo_sender_defaults_to_smtp_login(app, net):
    with app.app_context():
        assert mailer.deliver({"BREVO_API_KEY": "k", **SMTP}, "neo@kbtu.kz", "Т", "т", "h")
    assert net["posts"][0][1]["json"]["sender"]["email"] == "bot@gmail.com"


def test_describe_lists_ways(app):
    with app.app_context():
        app.config.update(BREVO_API_KEY="", MAIL_FROM="", MAIL_USERNAME="", MAIL_PASSWORD="")
        assert "не настроена" in mailer.describe() and not mailer.configured()
        app.config.update(BREVO_API_KEY="k", MAIL_FROM="noreply@example.kz")
        assert mailer.describe().startswith("Brevo (noreply@example.kz)") and mailer.configured()
