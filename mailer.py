"""Отправка писем.

Порядок: Brevo (HTTPS API, если задан BREVO_API_KEY) → SMTP (по умолчанию Gmail).
Если Brevo не принял письмо, пробуем SMTP. Без настроек письмо печатается в консоль.
Brevo работает по HTTPS, поэтому подходит для бесплатного PythonAnywhere (api.brevo.com в белом списке).
"""
import smtplib
import ssl
import sys
from email.message import EmailMessage
from email.utils import formataddr

import requests
from flask import current_app, render_template

BREVO_URL = "https://api.brevo.com/v3/smtp/email"

outbox = []  # в тестах сюда складываются «отправленные» письма


def _safe_stdout():
    """Консоль Windows может не уметь печатать кириллицу/эмодзи — не падаем из-за этого."""
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass


def _sender(cfg):
    """Адрес отправителя: MAIL_FROM (подтверждённый в Brevo), иначе логин SMTP."""
    return cfg.get("MAIL_FROM") or cfg.get("MAIL_USERNAME")


def _brevo_ready(cfg):
    return bool(cfg.get("BREVO_API_KEY") and _sender(cfg))


def _smtp_ready(cfg):
    return bool(cfg.get("MAIL_USERNAME") and cfg.get("MAIL_PASSWORD"))


def configured():
    cfg = current_app.config
    return _brevo_ready(cfg) or _smtp_ready(cfg)


def describe():
    """Для консоли при запуске: какими способами уходят письма."""
    cfg = current_app.config
    ways = []
    if _brevo_ready(cfg):
        ways.append(f"Brevo ({_sender(cfg)})")
    if _smtp_ready(cfg):
        ways.append(f"SMTP {cfg.get('MAIL_SERVER')} ({cfg['MAIL_USERNAME']})")
    if not ways:
        return "не настроена — письма печатаются здесь, в консоли"
    return ", запасной: ".join(ways)


def send(to, subject, template, **ctx):
    """Отправляет письмо из шаблона templates/email/<template>.html (+ .txt). Возвращает True/False."""
    cfg = current_app.config
    html = render_template(f"email/{template}.html", **ctx)
    text = render_template(f"email/{template}.txt", **ctx)

    if cfg.get("TESTING"):
        outbox.append({"to": to, "subject": subject, "text": text, "html": html})
        return True

    if not configured():
        _safe_stdout()
        print("\n" + "=" * 60)
        print(f"✉  Почта не настроена (BREVO_API_KEY или MAIL_USERNAME/MAIL_PASSWORD в .env). Письмо для {to}:")
        print(f"   {subject}\n{text}")
        print("=" * 60 + "\n")
        return False

    return deliver(cfg, to, subject, text, html)


def deliver(cfg, to, subject, text, html):
    """Пробует Brevo, при ошибке — SMTP. True, если письмо принял хотя бы один способ."""
    if _brevo_ready(cfg):
        try:
            _send_brevo(cfg, to, subject, text, html)
            return True
        except (requests.RequestException, RuntimeError) as e:
            current_app.logger.error("Не удалось отправить письмо на %s через Brevo: %s", to, e)
    if _smtp_ready(cfg):
        try:
            _send_smtp(cfg, to, subject, text, html)
            return True
        except (smtplib.SMTPException, OSError) as e:
            current_app.logger.error("Не удалось отправить письмо на %s через SMTP: %s", to, e)
    return False


def _send_brevo(cfg, to, subject, text, html):
    r = requests.post(
        BREVO_URL, timeout=20,
        headers={"api-key": cfg["BREVO_API_KEY"], "accept": "application/json"},
        json={
            "sender": {"name": cfg.get("MAIL_SENDER_NAME") or "FitnessIT KBTU", "email": _sender(cfg)},
            "to": [{"email": to}],
            "subject": subject,
            "textContent": text,
            "htmlContent": html,
        },
    )
    if r.status_code >= 300:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:300]}")


def _send_smtp(cfg, to, subject, text, html):
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = formataddr((cfg.get("MAIL_SENDER_NAME") or "FitnessIT KBTU", cfg["MAIL_USERNAME"]))
    msg["To"] = to
    msg.set_content(text)
    msg.add_alternative(html, subtype="html")

    server = cfg.get("MAIL_SERVER") or "smtp.gmail.com"
    port = int(cfg.get("MAIL_PORT") or 587)
    if port == 465:
        with smtplib.SMTP_SSL(server, port, timeout=20, context=ssl.create_default_context()) as s:
            s.login(cfg["MAIL_USERNAME"], cfg["MAIL_PASSWORD"])
            s.send_message(msg)
    else:
        with smtplib.SMTP(server, port, timeout=20) as s:
            s.starttls(context=ssl.create_default_context())
            s.login(cfg["MAIL_USERNAME"], cfg["MAIL_PASSWORD"])
            s.send_message(msg)
