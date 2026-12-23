"""Тишина: когда уведомления приходят без звука.

Три источника, любой из них включает тишину:
  1. тихие часы из настроек  — quiet.hours: "23:00-08:00"
  2. ручная тишина на N часов — `akyl quiet on 2` (съёмка, встреча), `akyl quiet off`
  3. намаз (плагин, по умолчанию выключен) — quiet.namaz: true + координаты, см. namaz.py

  python3 -I quiet.py status | on ЧАСОВ | off
"""
from __future__ import annotations

import sys
from datetime import datetime, time, timedelta
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from akyl import config, namaz  # noqa: E402

FMT = "%Y-%m-%d %H:%M"


def _file() -> Path:
    return config.data_dir() / "quiet-until.txt"


def parse_hours(spec: str):
    """«23:00-08:00» → (time(23,0), time(8,0)). Пусто или ошибка — None."""
    try:
        a, b = [x.strip() for x in str(spec).split("-", 1)]
        ta = datetime.strptime(a, "%H:%M").time()
        tb = datetime.strptime(b, "%H:%M").time()
        return ta, tb
    except Exception:
        return None


def in_hours(t: datetime, spec: str) -> bool:
    rng = parse_hours(spec) if spec else None
    if not rng:
        return False
    a, b = rng
    x = time(t.hour, t.minute)
    return a <= x < b if a <= b else (x >= a or x < b)


def manual_until(t: datetime | None = None) -> datetime | None:
    try:
        until = datetime.strptime(_file().read_text().strip(), FMT)
    except Exception:
        return None
    t = t or config.now_local()
    return until if t < until else None


def reason(t: datetime | None = None, cfg=None) -> str | None:
    """Почему сейчас тихо (строка) или None, если можно со звуком."""
    t = t or config.now_local()
    m = manual_until(t)
    if m:
        return "тишина до " + m.strftime("%H:%M")
    if in_hours(t, config.get("quiet.hours", "", cfg)):
        return "тихие часы " + str(config.get("quiet.hours", "", cfg))
    try:
        n = namaz.window_now(t, cfg)
    except Exception:
        n = None  # сбой расчёта не должен глушить уведомления
    return "намаз: " + n if n else None


def main():
    a = sys.argv[1:] or ["status"]
    if a[0] == "on":
        h = float(a[1]) if len(a) > 1 else 1
        until = config.now_local() + timedelta(hours=h)
        _file().write_text(until.strftime(FMT))
        print("тишина до", until.strftime("%H:%M"))
    elif a[0] == "off":
        try:
            _file().unlink()
        except FileNotFoundError:
            pass
        print("тишина выключена")
    elif a[0] == "status":
        print("сейчас:", reason() or "со звуком")
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
