from datetime import datetime, timedelta

from flask import (Blueprint, flash, g, redirect, render_template, request,
                   url_for)

import booking
from db import batch, get_db
from i18n import _
from roles import roles_required

bp = Blueprint("staff", __name__)


def slots_with_people(where="", params=(), extra=()):
    """Предстоящие занятия со списком записавшихся — одним обращением к базе.
    extra — дополнительные запросы в тот же пакет (справочники для админки); их курсоры возвращаются вторыми."""
    conn = get_db()
    now = booking.now_str()
    slots, people, *rest = batch(conn, [
        (f"""SELECT s.id, s.starts_at, s.ends_at, s.capacity, s.status, ct.name AS class_name,
                    u.name AS trainer_name, h.name AS hall_name
             FROM slots s JOIN class_types ct ON ct.id = s.class_type_id
             JOIN users u ON u.id = s.trainer_id
             LEFT JOIN halls h ON h.id = s.hall_id
             WHERE s.starts_at > ? {where} ORDER BY s.starts_at""", (now, *params)),
        (f"""SELECT b.slot_id, u.id, u.name, u.email, u.handle, u.avatar_v FROM bookings b
             JOIN users u ON u.id = b.user_id JOIN slots s ON s.id = b.slot_id
             WHERE b.status = 'booked' AND s.starts_at > ? {where} ORDER BY u.name""", (now, *params)),
        *extra,
    ])
    by_slot = {}
    for p in people.fetchall():
        by_slot.setdefault(p["slot_id"], []).append(p)
    out = []
    for s in slots.fetchall():
        ppl = by_slot.get(s["id"], [])
        out.append({**dict(s), "people": ppl,
                    "fill": min(100, int(len(ppl) / s["capacity"] * 100)) if s["capacity"] else 0})
    return out, rest


def _group_by_day(slots):
    days = []
    for s in slots:
        d = s["starts_at"][:10]
        if not days or days[-1]["date"] != d:
            dt = datetime.strptime(d, "%Y-%m-%d")
            days.append({"date": d, "label": dt.strftime("%d.%m"), "weekday": dt.weekday(), "slots": []})
        days[-1]["slots"].append(s)
    return days


@bp.route("/trainer")
@roles_required("trainer")
def trainer():
    slots, _rest = slots_with_people("AND s.trainer_id = ?", (g.user["id"],))
    return render_template("staff_slots.html", title=_("Мои занятия"), days=_group_by_day(slots),
                           total=len(slots), people=sum(len(s["people"]) for s in slots), admin=False)


@bp.route("/admin")
@roles_required("admin")
def admin():
    slots, (types, trainers, halls) = slots_with_people(extra=[
        ("SELECT * FROM class_types ORDER BY name", ()),
        ("SELECT id, name FROM users WHERE role = 'trainer' ORDER BY name", ()),
        ("SELECT id, name FROM halls ORDER BY name", ()),
    ])
    return render_template(
        "staff_slots.html", title=_("Управление расписанием"), admin=True,
        days=_group_by_day(slots), total=len(slots), people=sum(len(s["people"]) for s in slots),
        types=types.fetchall(), trainers=trainers.fetchall(), halls=halls.fetchall(),
    )


@bp.route("/admin/slots", methods=("POST",))
@roles_required("admin")
def create_slot():
    conn = get_db()
    try:
        type_id = int(request.form.get("class_type_id", ""))
        trainer_id = int(request.form.get("trainer_id", ""))
        hall_id = int(request.form.get("hall_id", ""))
        start = datetime.strptime(
            f"{request.form.get('date', '')} {request.form.get('time', '')}", booking.FMT
        )
        ct, trainer, hall = batch(conn, [
            ("SELECT * FROM class_types WHERE id = ?", (type_id,)),
            ("SELECT id FROM users WHERE id = ? AND role = 'trainer'", (trainer_id,)),
            ("SELECT id FROM halls WHERE id = ?", (hall_id,)),
        ])
        ct, trainer, hall = ct.fetchone(), trainer.fetchone(), hall.fetchone()
        raw_cap = request.form.get("capacity", "").strip()
        capacity = int(raw_cap) if raw_cap else (ct["default_capacity"] if ct else 0)
    except (ValueError, TypeError):
        flash(_("Проверьте поля формы."), "error")
        return redirect(url_for("staff.admin"))

    end = start + timedelta(minutes=ct["duration_min"]) if ct else None
    if ct is None or trainer is None or hall is None or not 0 < capacity <= 200:
        flash(_("Проверьте тип занятия, тренера, зал и вместимость."), "error")
        return redirect(url_for("staff.admin"))
    if start <= datetime.now():
        flash(_("Нельзя создать занятие в прошлом."), "error")
        return redirect(url_for("staff.admin"))
    s, e = start.strftime(booking.FMT), end.strftime(booking.FMT)
    busy_trainer, busy_hall = batch(conn, [
        ("SELECT 1 FROM slots WHERE trainer_id = ? AND status = 'active' AND starts_at < ? AND ends_at > ?",
         (trainer_id, e, s)),
        ("SELECT 1 FROM slots WHERE hall_id = ? AND status = 'active' AND starts_at < ? AND ends_at > ?",
         (hall_id, e, s)),
    ])
    if busy_trainer.fetchone():
        flash(_("У тренера уже есть занятие в это время."), "error")
    elif busy_hall.fetchone():
        flash(_("Этот зал уже занят в это время."), "error")
    else:
        conn.execute(
            "INSERT INTO slots (class_type_id, trainer_id, hall_id, starts_at, ends_at, capacity) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (type_id, trainer_id, hall_id, s, e, capacity),
        )
        flash(_("Занятие создано."), "success")
    return redirect(url_for("staff.admin"))


@bp.route("/admin/slots/<int:slot_id>/cancel", methods=("POST",))
@roles_required("admin")
def cancel_slot(slot_id):
    cur = get_db().execute("UPDATE slots SET status = 'cancelled' WHERE id = ? AND status = 'active'",
                           (slot_id,))
    if cur.rowcount:
        flash(_("Занятие отменено."), "success")
    else:
        flash(_("Занятие не найдено или уже отменено."), "error")
    return redirect(url_for("staff.admin"))
