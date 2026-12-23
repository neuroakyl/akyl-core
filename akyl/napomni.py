"""Напоминания в Telegram со звуком на Mac.

  akyl napomni add "2027-01-14 18:30" "текст" [--repeat day|week] [--until 2027-02-01]
  akyl napomni add "18:30" "текст"              # сегодня, а если время прошло — завтра
  akyl napomni add "завтра 10:00" "текст"       # или «tomorrow 10:00», «сегодня 21:00»
  akyl napomni add "12:00" "текст" --every 5 --until-time 18:00   # настойчивое: каждые 5 минут, пока не done
  akyl napomni list
  akyl napomni remove N                         # номер из list
  akyl napomni done                             # «сделал» — настойчивое замолкает
  akyl napomni tick [--dry-run]                 # раз в минуту из launchd: отправить то, чему пришло время

Старые имена команд тоже работают: dobav, spisok, ubrat, sdelal, tik (--povtor den|nedelya, --do, --kazhdye, --do-chasa).
Время — по tz из config.yaml. Список — ~/.akyl/data/reminders.json. Шлёт через notify (тег reminders.tag).
Тишина: во время намаза (если плагин включён) напоминания ждут и приходят сразу после окна; в ручную тишину
настойчивые ждут, разовые приходят без звука; в тихие часы — без звука.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from akyl import config, namaz, notify, quiet  # noqa: E402

FMT = "%Y-%m-%d %H:%M"
STEP = {"day": timedelta(days=1), "week": timedelta(days=7)}
ALIAS = {"den": "day", "nedelya": "week", "день": "day", "неделя": "week"}


def _file() -> Path:
    return config.data_dir() / "reminders.json"


def read() -> list:
    try:
        return json.loads(_file().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []


def write(items: list):
    f = _file()
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, f)


def parse_when(s: str, now: datetime | None = None) -> datetime:
    s = s.strip().lower()
    now = now or config.now_local()
    for fmt in (FMT, "%d.%m.%Y %H:%M"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    day = now
    for w in ("завтра", "tomorrow", "эртең"):
        if s.startswith(w):
            day, s = now + timedelta(days=1), s[len(w):].strip()
            break
    for w in ("сегодня", "today", "бүгүн"):
        if s.startswith(w):
            s = s[len(w):].strip()
            break
    try:
        hm = datetime.strptime(s.replace(".", ":"), "%H:%M")
    except ValueError:
        sys.exit(f"не понял время «{s}»: нужно «2027-01-14 18:30», «18:30» или «завтра 10:00»")
    t = day.replace(hour=hm.hour, minute=hm.minute, second=0, microsecond=0)
    if t <= now and day.date() == now.date():
        t += timedelta(days=1)
    return t


def active(items: list) -> list:
    return sorted((x for x in items if not x.get("done")), key=lambda x: x["when"])


def _desc(x: dict) -> str:
    rep = {"day": " · каждый день", "week": " · каждую неделю"}.get(x.get("repeat"), "")
    if x.get("until"):
        rep += f" до {x['until']}"
    if x.get("every"):
        rep = f" · каждые {x['every']} мин до {x['end'][-5:]}, пока не done"
    return f"{x['when']}{rep}"


def cmd_add(a):
    t = parse_when(a.when)
    rep = ALIAS.get(a.repeat, a.repeat) if a.repeat else None
    x = {"when": t.strftime(FMT), "text": a.text}
    if rep:
        x["repeat"] = rep
    if a.until:
        x["until"] = a.until
    if a.every:
        if rep:
            sys.exit("--every и --repeat вместе не работают")
        end = datetime.strptime(a.until_time, "%H:%M")
        end = t.replace(hour=end.hour, minute=end.minute)
        if end <= t:
            sys.exit(f"--until-time {a.until_time} раньше начала")
        x.update(every=a.every, end=end.strftime(FMT), count=0)
    items = read()
    items.append(x)
    write(items)
    print(f"напомню {_desc(x)}: {a.text}")


def cmd_list(_):
    act = active(read())
    if not act:
        print("напоминаний нет")
    for i, x in enumerate(act, 1):
        print(f"{i}. {_desc(x)} — {x['text']}")


def cmd_remove(a):
    items = read()
    act = active(items)
    if not 1 <= a.n <= len(act):
        sys.exit(f"нет номера {a.n}, всего {len(act)}")
    x = act[a.n - 1]
    items.remove(x)
    write(items)
    print(f"убрал: {x['when']} — {x['text']}")


def cmd_done(_):
    """Глушит настойчивые, которые уже начали звонить. Ещё не начавшиеся не трогает."""
    items = read()
    ring = [x for x in items if x.get("every") and x.get("count") and not x.get("done")]
    if not ring:
        sys.exit("сейчас ничего не звонит")
    for x in ring:
        x["done"] = config.now_local().strftime(FMT)
        print("замолчал:", x["text"].split("\n")[0])
    write(items)


def cmd_tick(a):
    items = read()
    now = config.now_local()
    dry = getattr(a, "dry_run", False)
    try:
        if namaz.window_now(now):
            if dry:
                print("[dry-run] сейчас окно намаза — ждём")
            return
    except Exception:
        pass
    late = timedelta(hours=float(config.get("reminders.late_limit_hours", 6)))
    tag = config.get("reminders.tag", "напоминание")
    changed = False
    for x in items:
        if x.get("done"):
            continue
        t = datetime.strptime(x["when"], FMT)
        if t > now:
            continue
        if x.get("every") and quiet.manual_until(now):
            continue
        if now - t <= late:  # Mac спал дольше — задним числом не шлём
            text = "⏰ " + x["text"]
            if x.get("every"):
                nxt = now + timedelta(minutes=x["every"])
                last = nxt > datetime.strptime(x["end"], FMT)
                text = ("⏰" * 3 + " " + x["text"] + (f"\n\nНапоминаю {x['count'] + 1}-й раз." if x["count"] else "")
                        + ("\n\nНа сегодня это последнее." if last else "\n\nОтветь «сделал» — замолчу."))
            if dry:
                print(f"[dry-run] отправил бы: {text.splitlines()[0]}")
                continue
            try:
                ok = notify.send(text, tag=tag)
            except Exception as e:  # сеть упала — попробуем через минуту
                ok = False
                print(now.strftime(FMT), "сбой:", repr(e)[:200], flush=True)
            if not ok:
                print(now.strftime(FMT), "не ушло, повторю через минуту:", x["text"][:80], flush=True)
                continue
            print(now.strftime(FMT), "ушло:", x["text"][:80], flush=True)
        elif dry:
            continue
        step = STEP.get(x.get("repeat"))
        if x.get("every"):
            x["count"] += 1
            nt = now + timedelta(minutes=x["every"])
            if nt <= datetime.strptime(x["end"], FMT):
                x["when"] = nt.strftime(FMT)
            else:
                x["done"] = now.strftime(FMT)
        elif step:
            nt = t + step
            while nt <= now:
                nt += step
            if not x.get("until") or nt.strftime("%Y-%m-%d") <= x["until"]:
                x["when"] = nt.strftime(FMT)
            else:
                x["done"] = now.strftime(FMT)
        else:
            x["done"] = now.strftime(FMT)
        changed = True
    if changed and not dry:
        border = (now - timedelta(days=3)).strftime(FMT)
        write([x for x in items if not x.get("done") or x["done"] >= border])


def main():
    p = argparse.ArgumentParser(description="Напоминания в Telegram")
    sub = p.add_subparsers(dest="cmd")
    d = sub.add_parser("add", aliases=["dobav"])
    d.add_argument("when")
    d.add_argument("text")
    d.add_argument("--repeat", "--povtor", choices=sorted(list(STEP) + list(ALIAS)))
    d.add_argument("--until", "--do", help="последний день повтора, ГГГГ-ММ-ДД")
    d.add_argument("--every", "--kazhdye", type=int, help="настойчивое: каждые N минут, пока не done")
    d.add_argument("--until-time", "--do-chasa", default="18:00", help="когда настойчивое замолкает само, ЧЧ:ММ")
    d.set_defaults(f=cmd_add)
    sub.add_parser("list", aliases=["spisok"]).set_defaults(f=cmd_list)
    r = sub.add_parser("remove", aliases=["ubrat"])
    r.add_argument("n", type=int)
    r.set_defaults(f=cmd_remove)
    sub.add_parser("done", aliases=["sdelal"]).set_defaults(f=cmd_done)
    t = sub.add_parser("tick", aliases=["tik"])
    t.add_argument("--dry-run", action="store_true")
    t.set_defaults(f=cmd_tick)
    a = p.parse_args()
    if not getattr(a, "f", None):
        print(__doc__)
        return
    with open(config.data_dir() / ".reminders.lock", "w") as lock:  # чтобы done не затёрся идущей отправкой
        fcntl.flock(lock, fcntl.LOCK_EX)
        a.f(a)


if __name__ == "__main__":
    main()
