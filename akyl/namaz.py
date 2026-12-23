"""Плагин тишины на время намаза: время считаем сами по солнцу, без сети. По умолчанию выключен.

Включить в ~/.akyl/config.yaml:
  quiet:
    namaz: true
    lat: 51.48      # широта твоего города
    lon: 0.00       # долгота (восток +, запад −)
Часовой пояс берётся из tz. Окно тишины: за before_min до азана и after_min после
(пятница, зухр — friday_after_min: джума). Углы по умолчанию: фаджр 18°, иша 17°; аср — hanafi (тень ×2)
или standard (тень ×1). Точность — пара минут; для своего города сверь с местным расписанием.

  python3 -I namaz.py [ГГГГ-ММ-ДД]    — времена на дату и «сейчас намаз или нет»
"""
from __future__ import annotations

import math
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from akyl import config  # noqa: E402

NAMES = {"fajr": "фаджр", "dhuhr": "зухр", "asr": "аср", "maghrib": "магриб", "isha": "иша"}


def _sun(d: date):
    n = d.timetuple().tm_yday
    g = 2 * math.pi / 365 * (n - 1)
    eqt = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                    - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    dec = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g)
           + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    return eqt, dec


def _utc_offset_hours(d: date, tzinfo) -> float:
    off = datetime(d.year, d.month, d.day, 12, tzinfo=tzinfo).utcoffset()
    return off.total_seconds() / 3600 if off else 0.0


def times(d: date, lat: float, lon: float, tzinfo, fajr_angle: float = 18, isha_angle: float = 17,
          asr: str = "hanafi") -> dict:
    """{'fajr': datetime, ...} на дату d, местное время (без tzinfo)."""
    eqt, dec = _sun(d)
    la = math.radians(lat)
    noon = 720 - 4 * lon - eqt + _utc_offset_hours(d, tzinfo) * 60  # минуты от полуночи

    def at_angle(a_deg, morning):
        c = (math.sin(math.radians(-a_deg)) - math.sin(la) * math.sin(dec)) / (math.cos(la) * math.cos(dec))
        m = 4 * math.degrees(math.acos(max(-1.0, min(1.0, c))))
        return noon - m if morning else noon + m

    shadow = 2 if str(asr).lower() == "hanafi" else 1
    asr_alt = math.degrees(math.atan(1 / (shadow + math.tan(abs(la - dec)))))
    c = (math.sin(math.radians(asr_alt)) - math.sin(la) * math.sin(dec)) / (math.cos(la) * math.cos(dec))
    asr_min = noon + 4 * math.degrees(math.acos(max(-1.0, min(1.0, c))))
    mins = {"fajr": at_angle(fajr_angle, True), "dhuhr": noon + 1, "asr": asr_min,
            "maghrib": at_angle(0.833, False), "isha": at_angle(isha_angle, False)}
    base = datetime(d.year, d.month, d.day)
    return {k: base + timedelta(minutes=v) for k, v in mins.items()}


def _params(cfg=None):
    q = config.get("quiet", {}, cfg)
    if q.get("lat") is None or q.get("lon") is None:
        return None
    return q


def times_for(d: date, cfg=None) -> dict | None:
    q = _params(cfg)
    if not q:
        return None
    return times(d, float(q["lat"]), float(q["lon"]), config.tz(cfg), q.get("fajr_angle", 18),
                 q.get("isha_angle", 17), q.get("asr", "hanafi"))


def window_now(t: datetime | None = None, cfg=None) -> str | None:
    """Название намаза, если t (местное, naive) попадает в окно тишины. Плагин выключен или нет координат — None."""
    q = _params(cfg)
    if not q or not config.get("quiet.namaz", False, cfg):
        return None
    t = t or config.now_local(cfg)
    before = timedelta(minutes=q.get("before_min", 5))
    for k, v in times_for(t.date(), cfg).items():
        after = q.get("friday_after_min", 90) if (k == "dhuhr" and t.weekday() == 4) else q.get("after_min", 30)
        if v - before <= t <= v + timedelta(minutes=after):
            return NAMES[k]
    return None


def main():
    d = date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else config.now_local().date()
    tt = times_for(d)
    if not tt:
        sys.exit("нет координат: задай quiet.lat и quiet.lon в ~/.akyl/config.yaml")
    for k, v in tt.items():
        print(f"{NAMES[k]:8} {v:%H:%M}")
    on = config.get("quiet.namaz", False)
    print("плагин:", "включён" if on else "выключен (quiet.namaz: false)")
    if on:
        print("сейчас:", window_now() or "не намаз")


if __name__ == "__main__":
    main()
