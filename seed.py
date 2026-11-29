"""Тестовые данные: пользователи, 5 залов, 9 типов занятий, 7 тренеров,
расписание на неделю вперёд.

Запуск вручную:
  python seed.py           — заполнить пустую базу
  python seed.py --extend  — добавить залы, тренеров и занятия в уже существующую
                             базу (записи и аккаунты не трогаются)
"""
import sys
from datetime import date, datetime, timedelta

from werkzeug.security import generate_password_hash

import booking
from db import assign_handles, batch, batch_chunks, transaction

USERS = [
    ("Админ", "admin@kbtu.kz", "Admin12345", "admin"),
    ("Тренер Алия", "trainer@kbtu.kz", "Trainer12345", "trainer"),
    ("Клиент Данияр", "client@kbtu.kz", "Client12345", "client"),
    ("Тренер Мадина", "trainer2@kbtu.kz", "Trainer12345", "trainer"),
    ("Тренер Ерлан", "trainer3@kbtu.kz", "Trainer12345", "trainer"),
    ("Тренер Арман", "trainer4@kbtu.kz", "Trainer12345", "trainer"),
    ("Тренер Нурлан", "trainer5@kbtu.kz", "Trainer12345", "trainer"),
    ("Тренер Дана", "trainer6@kbtu.kz", "Trainer12345", "trainer"),
    ("Тренер Тимур", "trainer7@kbtu.kz", "Trainer12345", "trainer"),
]

# (название, описание, длительность в минутах, вместимость по умолчанию)
# Первые четыре остаются на своих местах: на них ссылаются тесты (id 1 = Йога).
CLASS_TYPES = [
    ("Йога", "Растяжка, дыхание, баланс", 60, 12),
    ("Кроссфит", "Функциональная тренировка высокой интенсивности", 60, 10),
    ("Силовая тренировка", "Работа со свободными весами", 75, 8),
    ("Кардио", "Бег, велотренажёры, интервалы", 45, 15),
    ("Пилатес", "Контроль корпуса, осанка, гибкость", 55, 12),
    ("Стретчинг", "Мягкая растяжка всего тела", 40, 15),
    ("Бокс", "Техника ударов и работа на мешках", 60, 10),
    ("Зумба", "Танцевальная кардио-программа", 50, 20),
    ("HIIT", "Короткие интервальные тренировки", 40, 12),
]

HALLS = [
    ("Студия йоги", "Тихий зал с зеркалами и матами"),
    ("Функциональный зал", "Петли, гири, канаты, площадка для кроссфита"),
    ("Тренажёрный зал", "Свободные веса и силовые тренажёры"),
    ("Кардио-зона", "Беговые дорожки, велотренажёры, эллипсы"),
    ("Зал единоборств", "Ринг, груши и лапы"),
    ("Зал групповых программ", "Большой зал для танцев и групповых занятий"),
]

# Где проходит какое занятие
CLASS_HALL = {
    "Йога": "Студия йоги",
    "Пилатес": "Студия йоги",
    "Стретчинг": "Студия йоги",
    "Кроссфит": "Функциональный зал",
    "HIIT": "Функциональный зал",
    "Силовая тренировка": "Тренажёрный зал",
    "Кардио": "Кардио-зона",
    "Бокс": "Зал единоборств",
    "Зумба": "Зал групповых программ",
}

# Кто что ведёт (по email)
TRAINER_SKILLS = {
    "trainer@kbtu.kz": ["Йога", "Пилатес", "Стретчинг"],
    "trainer2@kbtu.kz": ["Йога", "Стретчинг", "Зумба", "Пилатес"],
    "trainer3@kbtu.kz": ["Кроссфит", "HIIT", "Силовая тренировка"],
    "trainer4@kbtu.kz": ["Силовая тренировка", "Кроссфит", "Кардио"],
    "trainer5@kbtu.kz": ["Бокс", "HIIT", "Кардио"],
    "trainer6@kbtu.kz": ["Зумба", "Кардио", "Пилатес"],
    "trainer7@kbtu.kz": ["Бокс", "Силовая тренировка", "Кроссфит"],
}

# Ежедневный шаблон: (час, минута, занятие). Зал берётся из CLASS_HALL.
DAY_PLAN = [
    # Студия йоги
    (8, 0, "Йога"), (9, 30, "Пилатес"), (12, 0, "Стретчинг"),
    (17, 30, "Йога"), (19, 0, "Пилатес"),
    # Функциональный зал
    (7, 30, "HIIT"), (12, 0, "Кроссфит"), (18, 0, "Кроссфит"), (19, 30, "HIIT"),
    # Тренажёрный зал
    (9, 0, "Силовая тренировка"), (13, 30, "Силовая тренировка"),
    (17, 0, "Силовая тренировка"), (20, 0, "Силовая тренировка"),
    # Кардио-зона
    (8, 0, "Кардио"), (11, 0, "Кардио"), (15, 0, "Кардио"), (18, 30, "Кардио"),
    # Зал единоборств
    (16, 0, "Бокс"), (18, 0, "Бокс"), (19, 30, "Бокс"),
    # Зал групповых программ
    (10, 30, "Зумба"), (14, 0, "Зумба"), (19, 0, "Зумба"),
]
SUNDAY_FROM, SUNDAY_TO = 10, 18  # в воскресенье зал работает короче


def _overlaps(intervals, start, end):
    return any(s < end and e > start for s, e in intervals)


SCHEDULE_DAYS = 10   # расписание всегда есть минимум на столько дней вперёд
_extended = {}       # (база, день) -> уже проверяли сегодня в этом процессе


def plan_slots(conn, day_from, day_to, all_statuses=False):
    """Занятия по шаблону DAY_PLAN на дни [day_from, day_to] без пересечений по залу и тренеру.

    Возвращает список INSERT-ов. Уже существующие занятия (в т. ч. созданные админом) не дублируются.
    all_statuses=True: отменённые занятия тоже считаются занятыми — чтобы автопродление
    не воскрешало то, что админ отменил.
    """
    status = "" if all_statuses else "AND status = 'active'"
    types, halls, trainers, existing = batch(conn, [
        ("SELECT * FROM class_types", ()),
        ("SELECT id, name FROM halls", ()),
        ("SELECT id, email FROM users WHERE role = 'trainer'", ()),
        (f"SELECT trainer_id, hall_id, starts_at, ends_at FROM slots "
         f"WHERE starts_at >= ? AND starts_at < ? {status}",
         (day_from.isoformat(), (day_to + timedelta(days=2)).isoformat())),
    ])
    types = {r["name"]: r for r in types.fetchall()}
    halls = {r["name"]: r["id"] for r in halls.fetchall()}
    trainers = {r["email"]: r["id"] for r in trainers.fetchall()}
    busy_trainer, busy_hall = {}, {}
    for r in existing.fetchall():
        busy_trainer.setdefault(r["trainer_id"], []).append((r["starts_at"], r["ends_at"]))
        busy_hall.setdefault(r["hall_id"], []).append((r["starts_at"], r["ends_at"]))

    now_s = booking.now_str()
    out = []
    day = day_from
    while day <= day_to:
        for i, (hour, minute, class_name) in enumerate(DAY_PLAN):
            if day.weekday() == 6 and not SUNDAY_FROM <= hour < SUNDAY_TO:
                continue
            ct, hall_id = types.get(class_name), halls.get(CLASS_HALL[class_name])
            if ct is None or hall_id is None:
                continue
            start = datetime.combine(day, datetime.min.time()).replace(hour=hour, minute=minute)
            end = start + timedelta(minutes=ct["duration_min"])
            s, e = start.strftime(booking.FMT), end.strftime(booking.FMT)
            if s <= now_s or _overlaps(busy_hall.get(hall_id, []), s, e):
                continue
            # тренеры, которые ведут это занятие; по кругу, чтобы нагрузка делилась
            pool = [trainers[em] for em, skills in TRAINER_SKILLS.items()
                    if class_name in skills and em in trainers]
            if not pool:
                continue
            shift = (day.toordinal() + i) % len(pool)
            pool = pool[shift:] + pool[:shift]
            trainer_id = next(
                (t for t in pool if not _overlaps(busy_trainer.get(t, []), s, e)), None)
            if trainer_id is None:
                continue
            out.append((
                "INSERT INTO slots (class_type_id, trainer_id, hall_id, starts_at, ends_at, capacity) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (ct["id"], trainer_id, hall_id, s, e, ct["default_capacity"])))
            busy_hall.setdefault(hall_id, []).append((s, e))
            busy_trainer.setdefault(trainer_id, []).append((s, e))
        day += timedelta(days=1)
    return out


def seed(conn, days=7):
    """Идемпотентно добавляет пользователей, залы, типы и занятия на days дней вперёд."""
    # хеш считается долго (scrypt), поэтому по одному на каждый разный пароль
    hashes = {pwd: generate_password_hash(pwd) for pwd in {u[2] for u in USERS}}
    with transaction(conn):
        _seed(conn, hashes, days)


def _seed(conn, hashes, days):
    batch_chunks(conn, [
        *[("INSERT OR IGNORE INTO users (name, email, password_hash, role, email_verified) "
           "VALUES (?, ?, ?, ?, 1)", (name, email, hashes[pwd], role))
          for name, email, pwd, role in USERS],
        *[("INSERT OR IGNORE INTO class_types (name, description, duration_min, default_capacity) "
           "VALUES (?, ?, ?, ?)", row) for row in CLASS_TYPES],
        *[("INSERT OR IGNORE INTO halls (name, description) VALUES (?, ?)", row) for row in HALLS],
    ])
    assign_handles(conn)

    # Старые занятия без зала привязываем к залу по типу занятия
    types = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM class_types")}
    halls = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM halls")}
    batch(conn, [("UPDATE slots SET hall_id = ? WHERE hall_id IS NULL AND class_type_id = ?",
                  (halls[hall], types[name])) for name, hall in CLASS_HALL.items()])

    today = date.today()
    batch_chunks(conn, plan_slots(conn, today + timedelta(days=1), today + timedelta(days=days)))


def ensure_schedule(conn, key="", days=SCHEDULE_DAYS):
    """Продлевает расписание так, чтобы занятия были на days дней вперёд.

    Вызывается при открытии расписания; реально ходит в базу один раз в день на процесс.
    Без этого расписание, созданное seed.py, заканчивалось бы через неделю.
    """
    today = date.today()
    if _extended.get(key) == today:
        return 0
    stmts = plan_slots(conn, today + timedelta(days=1), today + timedelta(days=days), all_statuses=True)
    if stmts:
        with transaction(conn):
            batch_chunks(conn, stmts)
    _extended[key] = today
    return len(stmts)


def seed_if_empty(conn):
    if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        seed(conn)
        return True
    return False


if __name__ == "__main__":
    from app import app
    from db import get_db
    with app.app_context():
        if "--extend" in sys.argv:
            seed(get_db(), days=SCHEDULE_DAYS)
            print("Залы, тренеры и занятия добавлены")
        else:
            print("Данные добавлены" if seed_if_empty(get_db()) else
                  "База не пуста — пропуск (для добавления: python seed.py --extend)")
