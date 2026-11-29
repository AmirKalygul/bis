"""Расширенная статистика (Premium): тепловая карта посещений, графики, рекорды, итоги месяца.

Free видит ту же страницу, но размытой — с предложением открыть Premium.
Всё считается из уже загруженной истории (game.hud), лишних запросов к базе нет.
"""
from collections import Counter
from datetime import date, datetime, timedelta

from flask import Blueprint, g, render_template

import booking
import game
from auth import login_required
from roles import roles_required

bp = Blueprint("insights", __name__)

HEAT_WEEKS = 26
TREND_WEEKS = 12
HOURS = range(7, 22)
WEEKDAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]


def _parse(s):
    return datetime.strptime(s, booking.FMT)


def _monday(d):
    return d - timedelta(days=d.weekday())


def _scaled(items, key="n"):
    peak = max([i[key] for i in items] + [1])
    for i in items:
        i["pct"] = round(i[key] / peak * 100)
        i["peak"] = i[key] == peak and i[key] > 0
    return items


def build(stats, today=None):
    today = today or date.today()
    done = stats["done"]
    starts = [_parse(r["starts_at"]) for r in done]
    per_day = Counter(d.date() for d in starts)
    per_week = Counter(_monday(d.date()) for d in starts)

    # тепловая карта: колонки — недели, строки — дни недели
    first = _monday(today) - timedelta(weeks=HEAT_WEEKS - 1)
    heat, months = [], []
    for w in range(HEAT_WEEKS):
        mon = first + timedelta(weeks=w)
        col = []
        for i in range(7):
            d = mon + timedelta(days=i)
            n = per_day.get(d, 0)
            col.append({"date": d, "n": n, "lvl": min(n, 3), "future": d > today})
        heat.append(col)
        if w == 0 or mon.month != (mon - timedelta(weeks=1)).month:
            months.append({"col": w, "month": mon.month})

    trend = _scaled([{"mon": _monday(today) - timedelta(weeks=i), "n": per_week.get(_monday(today) - timedelta(weeks=i), 0),
                      "now": i == 0} for i in range(TREND_WEEKS - 1, -1, -1)])
    by_type = _scaled([{"name": k, "n": v} for k, v in Counter(r["class_name"] for r in done).most_common(6)])
    hours = Counter(d.hour for d in starts)
    by_hour = _scaled([{"h": h, "n": hours.get(h, 0)} for h in HOURS])
    wd = Counter(d.weekday() for d in starts)
    by_wd = _scaled([{"wd": WEEKDAYS[i], "n": wd.get(i, 0)} for i in range(7)])

    # итоги месяца: этот против прошлого
    m0 = today.replace(day=1)
    m_prev = (m0 - timedelta(days=1)).replace(day=1)

    def month_sum(lo, hi):
        rows = [r for r in done if lo.isoformat() <= r["starts_at"][:10] < hi.isoformat()]
        mins = sum(int((_parse(r["ends_at"]) - _parse(r["starts_at"])).total_seconds() // 60) for r in rows)
        return {"n": len(rows), "hours": round(mins / 60, 1), "types": len({r["class_name"] for r in rows})}
    this_m, last_m = month_sum(m0, today + timedelta(days=1)), month_sum(m_prev, m0)

    fav_hour = hours.most_common(1)[0][0] if hours else None
    records = {
        "best_week": max(per_week.values(), default=0),
        "best_day": max(per_day.values(), default=0),
        "best_streak": stats["best_streak"],
        "hours": stats["hours"],
        "fav_hour": f"{fav_hour:02d}:00" if fav_hour is not None else None,
        "first": min(starts).date() if starts else None,
        "active_days": len(per_day),
    }
    return {"heat": heat, "months": months, "trend": trend, "by_type": by_type, "by_hour": by_hour,
            "by_wd": by_wd, "month": {"this": this_m, "last": last_m}, "records": records,
            "total": len(done)}


@bp.route("/stats")
@login_required
@roles_required("client")
def stats():
    h = game.hud()
    data = build(h["data"]["stats"])
    return render_template("stats.html", d=data, locked=not h["premium"], s=h["data"]["stats"])
