"""Автозапуск на Mac (launchd) из шаблонов launchd/*.plist.tmpl.

  akyl launchd list                         какие шаблоны есть и какие уже стоят
  akyl launchd render <имя> [--out файл]    собрать plist и напечатать (или записать в файл) — ничего не запускает
  akyl launchd install <имя> [--dry-run]    положить в ~/Library/LaunchAgents и включить (launchctl bootstrap)
  akyl launchd uninstall <имя>              выключить и убрать

Подстановки в шаблонах: {{HOME}}, {{PYTHON}} (Python окружения akyl), {{AKYL}} (папка кода, ~/.akyl/core),
{{AKYL_HOME}} (~/.akyl), {{LABEL}} (launchd.prefix + имя, по умолчанию com.akyl.<имя>), {{LOGS}} (~/.akyl/logs),
{{SLUH_PYTHON}} (Python слуха). Свой шаблон: положи <имя>.plist.tmpl в launchd/ — и `akyl launchd install <имя>`.
"""
from __future__ import annotations

import os
import plistlib
import re
import subprocess
import sys
from pathlib import Path
from xml.sax.saxutils import escape

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from akyl import config  # noqa: E402

PH = re.compile(r"\{\{([A-Z_]+)\}\}")


def templates_dir() -> Path:
    return config.core_dir() / "launchd"


def agents_dir() -> Path:
    return Path.home() / "Library" / "LaunchAgents"


def label(name: str) -> str:
    return f"{config.get('launchd.prefix', 'com.akyl')}.{name}"


def python_path() -> str:
    v = config.home() / "venv" / "bin" / "python3"
    return str(v) if v.exists() else (sys.executable or "/usr/bin/python3")


def values(name: str) -> dict:
    h = config.home()
    return {
        "HOME": str(Path.home()),
        "PYTHON": python_path(),
        "AKYL": str(config.core_dir()),
        "AKYL_HOME": str(h),
        "LABEL": label(name),
        "LOGS": str(h / "logs"),
        "SLUH_PYTHON": str(h / "sluh" / "venv" / "bin" / "python"),
    }


def render(name: str) -> str:
    t = templates_dir() / f"{name}.plist.tmpl"
    if not t.exists():
        sys.exit(f"нет шаблона {t.name}. Есть: " + ", ".join(names()))
    vals = values(name)
    text = t.read_text(encoding="utf-8")
    unknown = sorted(set(PH.findall(text)) - set(vals))
    if unknown:
        sys.exit(f"{t.name}: неизвестные подстановки {unknown}")
    out = PH.sub(lambda m: escape(vals[m.group(1)]), text)
    plistlib.loads(out.encode())  # проверка: битый plist launchd молча не запустит
    return out


def names() -> list:
    return sorted(p.name[: -len(".plist.tmpl")] for p in templates_dir().glob("*.plist.tmpl"))


def target(name: str) -> Path:
    return agents_dir() / f"{label(name)}.plist"


def launchctl(*args) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True)


def install(name: str, dry_run: bool = False):
    text = render(name)
    dst = target(name)
    if dry_run:
        print(f"[dry-run] записал бы {dst} и включил: launchctl bootstrap gui/{os.getuid()} {dst}")
        return
    (config.home() / "logs").mkdir(parents=True, exist_ok=True)
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        launchctl("bootout", f"gui/{os.getuid()}", str(dst))
    dst.write_text(text, encoding="utf-8")
    r = launchctl("bootstrap", f"gui/{os.getuid()}", str(dst))
    if r.returncode != 0:
        sys.exit(f"launchctl не включил {dst.name}: {r.stderr.strip()}")
    print(f"✓ включено: {label(name)} ({dst})")


def uninstall(name: str):
    dst = target(name)
    if not dst.exists():
        sys.exit(f"не стоит: {dst}")
    launchctl("bootout", f"gui/{os.getuid()}", str(dst))
    dst.unlink()
    print(f"✓ выключено и убрано: {label(name)}")


def main():
    a = sys.argv[1:]
    if not a or a[0] not in ("list", "render", "install", "uninstall"):
        print(__doc__)
        return
    if a[0] == "list":
        for n in names():
            print(f"{n:12} {'стоит' if target(n).exists() else '—'}  ({label(n)})")
        return
    if len(a) < 2:
        sys.exit("нужно имя шаблона: akyl launchd list")
    name = a[1]
    if a[0] == "render":
        text = render(name)
        if "--out" in a:
            out = Path(a[a.index("--out") + 1]).expanduser()
            out.write_text(text, encoding="utf-8")
            print(out)
        else:
            print(text)
    elif a[0] == "install":
        install(name, "--dry-run" in a)
    else:
        uninstall(name)


if __name__ == "__main__":
    main()
