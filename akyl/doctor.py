"""Проверка установки: что стоит, что заполнено, что подключить. Ничего не отправляет и не меняет.

  akyl doctor

✓ работает · ✗ сломано (рядом — как починить) · ! не подключено или совет.
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from akyl import config  # noqa: E402

bad_count = 0


def ok(m):
    print(f"✓ {m}")


def warn(m):
    print(f"! {m}")


def bad(m, how):
    global bad_count
    bad_count += 1
    print(f"✗ {m}\n    как починить: {how}")


def main():
    v = sys.version_info
    ok(f"Python {v.major}.{v.minor}") if v >= (3, 9) else bad("Python старее 3.9", "xcode-select --install")
    h = config.home()
    ok(f"папка akyl: {h}") if h.is_dir() else bad(f"нет {h}", "запусти install.sh")
    cp = config.config_path()
    if cp.exists():
        try:
            config.load(fresh=True)
            ok(f"настройки читаются: {cp}")
        except Exception as e:
            bad(f"ошибка в {cp}: {e}", "поправь строку, которую назвала ошибка")
    else:
        bad(f"нет {cp}", f"cp {config.core_dir() / 'config.example.yaml'} {cp}")
    try:
        config.tz()
        ok(f"часовой пояс: {config.get('tz')}")
    except Exception as e:
        bad(str(e), "tz в config.yaml, например Europe/Moscow")
    ep = config.env_path()
    if ep.exists():
        mode = ep.stat().st_mode & 0o777
        ok(".env на месте") if mode & 0o077 == 0 else warn(f".env открыт другим пользователям ({oct(mode)}): chmod 600 {ep}")
    else:
        warn(f"нет {ep} — ключи некуда класть: cp {config.core_dir() / '.env.example'} {ep}")
    ok("ключ Telegram-бота: есть") if config.secret("TELEGRAM_BOT_TOKEN") else \
        warn("нет TELEGRAM_BOT_TOKEN в .env — уведомления в Telegram не уйдут (README → «Ключи»)")
    from akyl import notify
    ok("telegram.chat_id: задан") if notify.chat_id() else warn("telegram.chat_id не задан в config.yaml")
    if config.get("quiet.namaz"):
        ok("тишина на намаз: включена") if config.get("quiet.lat") is not None and config.get("quiet.lon") is not None \
            else bad("quiet.namaz включён, а координат нет", "quiet.lat и quiet.lon в config.yaml")
    venv = h / "venv" / "bin" / "python3"
    ok("окружение ~/.akyl/venv") if venv.exists() else warn("нет ~/.akyl/venv — запусти install.sh")
    tel = list((h / "venv" / "lib").glob("python*/site-packages/telethon")) if venv.exists() else []
    ok("telethon для tg-send") if tel else warn("нет telethon — tg-send не работает: install.sh без --offline")
    ok("ffmpeg") if shutil.which("ffmpeg") else warn("нет ffmpeg — сжатие видео и слух не работают: brew install ffmpeg")
    from akyl import launchd
    for n in launchd.names():
        if launchd.target(n).exists():
            ok(f"автозапуск {n}: стоит")
    sl = h / "sluh" / "venv" / "bin" / "python"
    ok("слух поставлен") if sl.exists() else warn("слух не стоит (по желанию): akyl sluh install")
    print("\nВСЁ РАБОТАЕТ" if not bad_count else f"\nПоломок: {bad_count}")
    sys.exit(1 if bad_count else 0)


if __name__ == "__main__":
    main()
