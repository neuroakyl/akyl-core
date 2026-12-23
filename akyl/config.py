"""Настройки akyl: ~/.akyl/config.yaml (или путь в AKYL_CONFIG) и ключи ~/.akyl/.env (или AKYL_ENV).

Почему свой разборщик YAML: системный Python на Mac — 3.9. В нём нет tomllib (он с 3.11) и нет PyYAML,
а ставить пакет ради настроек — лишняя точка поломки. Поэтому config.yaml — простое подмножество YAML:
  ключ: значение            # комментарий
  раздел:
    вложенный: 1
  список:
    - первый
    - второй
  короткий_список: [a, "b c"]
Строки можно в кавычках, числа, true/false, пустое значение = null. Якорей, многострочных строк и
вложенных списков словарей нет — для настроек они не нужны. Вместо YAML можно положить config.json.

Ключи и токены — только в .env (KEY=VALUE). Переменная окружения с тем же именем важнее файла.
"""
from __future__ import annotations

import copy
import json
import os
import re
from pathlib import Path

DEFAULTS: dict = {
    "owner_name": "",
    "tz": "UTC",
    "lang": "ru",
    "projects_dir": "~/Projects",
    "data_dir": "",  # пусто = ~/.akyl/data
    "telegram": {"chat_id": ""},
    "notify": {
        "sound": "/System/Library/Sounds/Glass.aiff",
        "repeat": 2,
        "outbox": "",  # пусто = <data_dir>/outbox.jsonl
        "tag_format": "🎬 {tag} · {text}",
        "sock_dir": "/tmp/cc-socks",  # сокеты чатов Claude Code: адрес, куда вернуть ответ
        "max_file_mb": 48,
    },
    "quiet": {
        "hours": "",  # «23:00-08:00»: ночью без звука на Mac и без пуша в Telegram
        "namaz": False,
        "lat": None,
        "lon": None,
        "before_min": 5,
        "after_min": 30,
        "friday_after_min": 90,
        "fajr_angle": 18,
        "isha_angle": 17,
        "asr": "hanafi",  # hanafi (тень ×2) или standard (тень ×1)
    },
    "reminders": {"tag": "напоминание", "late_limit_hours": 6},
    "cleanup": {
        "root": "",  # пусто = projects_dir
        "min_depth": 2,
        "protected_names": [],
        "protected_paths": [],
        "raw_names": ["сырьё", "raw"],
        "cache_ok": [],
        "heavy_dirs": [],
        "deleted_list": "_удалено.txt",
    },
    "secrets": {"stop_words": [], "allow": [], "skip_paths": []},
    "launchd": {"prefix": "com.akyl"},
    "sluh": {"port": 8791, "ky_port": 8793},
}


class ConfigError(ValueError):
    pass


# ---------------------------------------------------------------- пути

def home() -> Path:
    return Path(os.environ.get("AKYL_HOME") or Path.home() / ".akyl").expanduser()


def config_path() -> Path:
    if os.environ.get("AKYL_CONFIG"):
        return Path(os.environ["AKYL_CONFIG"]).expanduser()
    y = home() / "config.yaml"
    j = home() / "config.json"
    return j if (not y.exists() and j.exists()) else y


def env_path() -> Path:
    return Path(os.environ.get("AKYL_ENV") or home() / ".env").expanduser()


def expand(p) -> Path:
    return Path(os.path.expandvars(str(p))).expanduser()


# ---------------------------------------------------------------- YAML-подмножество

_KEY = re.compile(r"""^(?P<k>"[^"]*"|'[^']*'|[^\s"'#][^:]*?)\s*:(?:\s+(?P<v>.*))?$""")
_NUM_INT = re.compile(r"^[-+]?\d+$")
_NUM_FLOAT = re.compile(r"^[-+]?(\d+\.\d*|\.\d+|\d+[eE][-+]?\d+|\d+\.\d*[eE][-+]?\d+)$")


def _strip_comment(line: str) -> str:
    q = None
    for i, ch in enumerate(line):
        if q:
            if ch == q:
                q = None
        elif ch in "\"'" and (i == 0 or line[i - 1] in " \t[,:-"):
            q = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i]
    return line


def _split_inline(s: str) -> list:
    out, cur, q = [], "", None
    for ch in s:
        if q:
            cur += ch
            if ch == q:
                q = None
        elif ch in "\"'":
            q = ch
            cur += ch
        elif ch == ",":
            out.append(cur)
            cur = ""
        else:
            cur += ch
    if cur.strip() or out:
        out.append(cur)
    return [x.strip() for x in out if x.strip()]


def _scalar(s: str):
    s = s.strip()
    if s == "" or s in ("~", "null", "Null", "NULL"):
        return None
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
        body = s[1:-1]
        if s[0] == '"':
            body = body.replace('\\"', '"').replace("\\n", "\n").replace("\\\\", "\\")
        return body
    if s.startswith("[") and s.endswith("]"):
        return [_scalar(x) for x in _split_inline(s[1:-1])]
    if s == "{}":
        return {}
    low = s.lower()
    if low in ("true", "yes", "on"):
        return True
    if low in ("false", "no", "off"):
        return False
    if _NUM_INT.match(s):
        return int(s)
    if _NUM_FLOAT.match(s):
        return float(s)
    return s


def parse_yaml(text: str) -> dict:
    """Разбор YAML-подмножества (см. описание модуля). Ошибка — ConfigError с номером строки."""
    root: dict = {}
    stack: list = [(-1, root)]  # (отступ ключа-владельца, контейнер)
    rows = []
    for n, raw in enumerate(text.splitlines(), 1):
        line = _strip_comment(raw.rstrip("\n")).rstrip()
        if not line.strip() or line.strip() == "---":
            continue
        lead = line[: len(line) - len(line.lstrip())]
        if "\t" in lead:
            raise ConfigError(f"строка {n}: отступ табуляцией — нужны пробелы")
        rows.append((n, len(lead), line.strip()))

    for i, (n, ind, s) in enumerate(rows):
        dash = s == "-" or s.startswith("- ")
        while len(stack) > 1:
            top_ind, top = stack[-1]
            if top_ind > ind or (top_ind == ind and not (dash and isinstance(top, list))):
                stack.pop()
            else:
                break
        parent = stack[-1][1]
        if dash:
            if not isinstance(parent, list):
                raise ConfigError(f"строка {n}: «- …» без списка над ним")
            item = s[1:].strip()
            if _KEY.match(item) and not item.startswith(("\"", "'")) and ": " in item:
                raise ConfigError(f"строка {n}: списки словарей не поддерживаются — используй простые значения")
            parent.append(_scalar(item))
            continue
        m = _KEY.match(s)
        if not m:
            raise ConfigError(f"строка {n}: не понял «{s}» — нужно «ключ: значение»")
        if not isinstance(parent, dict):
            raise ConfigError(f"строка {n}: ключ внутри списка не поддерживается")
        key = m.group("k").strip()
        if key[:1] in "\"'":
            key = key[1:-1]
        val = m.group("v")
        if val is not None and val.strip() != "":
            parent[key] = _scalar(val)
            continue
        nxt = rows[i + 1] if i + 1 < len(rows) else None
        if nxt and (nxt[2] == "-" or nxt[2].startswith("- ")) and nxt[1] >= ind:
            parent[key] = []
            stack.append((ind, parent[key]))
        elif nxt and nxt[1] > ind:
            parent[key] = {}
            stack.append((ind, parent[key]))
        else:
            parent[key] = None
    return root


def parse_env(text: str) -> dict:
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        elif " #" in v:
            v = v.split(" #", 1)[0].strip()
        out[k] = v
    return out


# ---------------------------------------------------------------- загрузка

def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        elif v is None and isinstance(out.get(k), (dict, list)):
            continue  # «раздел:» без содержимого — оставить умолчания
        else:
            out[k] = v
    return out


_cache: dict = {}


def load(path=None, fresh: bool = False) -> dict:
    p = expand(path) if path else config_path()
    key = str(p)
    if key in _cache and not fresh:
        return _cache[key]
    user = {}
    if p.exists():
        text = p.read_text(encoding="utf-8")
        user = json.loads(text) if p.suffix == ".json" else parse_yaml(text)
    cfg = _merge(DEFAULTS, user)
    _cache[key] = cfg
    return cfg


def get(dotted: str, default=None, cfg=None):
    cur = cfg if cfg is not None else load()
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return default if cur is None else cur


def env(fresh: bool = False) -> dict:
    p = env_path()
    k = "env:" + str(p)
    if k not in _cache or fresh:
        _cache[k] = parse_env(p.read_text(encoding="utf-8")) if p.exists() else {}
    return _cache[k]


def secret(name: str, default: str = "") -> str:
    """Ключ из окружения или ~/.akyl/.env. Значение не печатать и не писать в журналы."""
    return os.environ.get(name) or env().get(name) or default


def data_dir() -> Path:
    d = get("data_dir")
    p = expand(d) if d else home() / "data"
    p.mkdir(parents=True, exist_ok=True)
    return p


def logs_dir() -> Path:
    p = home() / "logs"
    p.mkdir(parents=True, exist_ok=True)
    return p


def core_dir() -> Path:
    return Path(__file__).resolve().parent.parent


def tz(cfg=None):
    from zoneinfo import ZoneInfo
    name = get("tz", "UTC", cfg)
    try:
        return ZoneInfo(name)
    except Exception as e:
        raise ConfigError(f"tz «{name}» не найден — нужен вид «Europe/Moscow», «Asia/Almaty»") from e


def now_local(cfg=None):
    """Текущее местное время (по tz из настроек), без часового пояса, с точностью до минуты."""
    from datetime import datetime
    return datetime.now(tz(cfg)).replace(tzinfo=None, second=0, microsecond=0)


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "path":
        print(config_path())
    else:
        print(json.dumps(load(), ensure_ascii=False, indent=2))
