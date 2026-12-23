"""Отправка файлов до 2 ГБ с твоего Telegram-аккаунта (Telethon — официальный API для аккаунтов), когда бот
(лимит 50 МБ) не тянет: ролик в 1080p, урок, архив.

  akyl tg-send login                      один раз: вход (номер, код из Telegram, пароль 2FA). Делаешь сам, в Терминале.
  akyl tg-send chats [поиск]              список чатов, чтобы найти нужный
  akyl tg-send send <чат> <файл> [...] [--caption "текст"] [--video] [--cover обложка.jpg] [--topic "тема"] [--at "ГГГГ-ММ-ДД ЧЧ:ММ"]
  akyl tg-send text <чат> "текст" [--topic "тема"] [--at …]
      <чат>: me (Избранное) | @username | часть названия чата (несколько совпадений — покажет и остановится)
      --video  как видео (плеер в чате); без него — файлом, без пережатия
      --cover  своя обложка видео, только с --video и одним файлом
      --topic  тема в группе с темами
      --at     отложенная отправка средствами Telegram, местное время

Ключи приложения: TG_API_ID и TG_API_HASH в ~/.akyl/.env (берутся на my.telegram.org → API development tools).
Сессия: ~/.akyl/data/tg-account.session — это ПОЛНЫЙ доступ к аккаунту: не показывать, не коммитить, не заливать.
Только свои файлы в свои чаты, без рассылок — за массовые рассылки Telegram банит.
Нужен пакет telethon: install.sh ставит его в ~/.akyl/venv.
"""
from __future__ import annotations

import argparse
import asyncio
import datetime
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from akyl import config  # noqa: E402

LIMIT = 2000 * 1024 * 1024


def session_path() -> Path:
    return config.data_dir() / "tg-account"


def keys():
    api_id, api_hash = config.secret("TG_API_ID"), config.secret("TG_API_HASH")
    if not api_id or not api_hash:
        sys.exit("нет TG_API_ID / TG_API_HASH в ~/.akyl/.env — возьми на my.telegram.org (API development tools)")
    return int(api_id), api_hash


def client():
    try:
        from telethon import TelegramClient
    except ImportError:
        sys.exit("нет пакета telethon: запусти install.sh (поставит в ~/.akyl/venv) или ~/.akyl/venv/bin/pip install telethon")
    api_id, api_hash = keys()
    return TelegramClient(str(session_path()), api_id, api_hash, device_model="akyl", app_version="akyl tg-send")


async def find_chat(c, q, forum=False):
    if q in ("me", "избранное"):
        return "me"
    if q.startswith("@") or q.startswith("+"):
        return await c.get_entity(q)
    hits = [d async for d in c.iter_dialogs() if q.lower() in (d.name or "").lower()]
    exact = [d for d in hits if (d.name or "").lower() == q.lower()]
    if forum:
        exact = [d for d in exact if getattr(d.entity, "forum", False)] or exact
        hits = [d for d in hits if getattr(d.entity, "forum", False)] or hits
    if len(exact) > 1:
        exact.sort(key=lambda d: d.date, reverse=True)
        print(f"Одноимённых чатов {len(exact)}, беру самый свежий ({exact[0].date:%d.%m.%Y})")
        return exact[0].entity
    if len(exact) == 1:
        return exact[0].entity
    if len(hits) == 1:
        return hits[0].entity
    if not hits:
        sys.exit(f"Чат «{q}» не найден. Посмотри список: akyl tg-send chats {q[:4]}")
    print(f"Под «{q}» подходит несколько чатов, уточни:")
    for d in hits[:15]:
        print("  ", d.name)
    sys.exit(2)


def video_meta(f: Path) -> dict:
    """Длительность, размер и превью видео — без них плеер в Telegram показывает 0:00."""
    from telethon.tl.types import DocumentAttributeVideo
    r = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                   "stream=width,height:format=duration", "-of", "json", str(f)],
                                  capture_output=True, text=True).stdout or "{}")
    if not r.get("streams"):
        return {}
    w, h = r["streams"][0]["width"], r["streams"][0]["height"]
    dur = float(r["format"]["duration"])
    thumb = Path(tempfile.gettempdir()) / (f.stem + "-thumb.jpg")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "1", "-i", str(f), "-frames:v", "1", "-vf", "scale=320:-2", str(thumb)])
    out = {"attributes": [DocumentAttributeVideo(duration=dur, w=w, h=h, supports_streaming=True)]}
    if thumb.exists():
        out["thumb"] = str(thumb)
    return out


async def find_topic(c, chat, q):
    from telethon.tl.functions.messages import GetForumTopicsRequest
    r = await c(GetForumTopicsRequest(peer=chat, offset_date=None, offset_id=0, offset_topic=0, limit=100, q=q))
    ts = [t for t in r.topics if getattr(t, "title", None)]
    exact = [t for t in ts if t.title.lower() == q.lower()]
    pick = exact or [t for t in ts if q.lower() in t.title.lower()]
    if len(pick) != 1:
        sys.exit(f"Тема «{q}»: найдено {len(pick)}. Есть: " + ", ".join(t.title for t in ts))
    return pick[0].id


async def send_with_cover(c, chat, f, cover, caption, topic, prog, when):
    """Видео со своей обложкой (поле video_cover API Telegram; send_file так не умеет)."""
    from telethon.tl.functions.messages import UploadMediaRequest
    from telethon.tl.types import (DocumentAttributeFilename, InputMediaUploadedDocument, InputMediaUploadedPhoto,
                                   InputPhoto)
    peer = await c.get_input_entity(chat)
    up = await c(UploadMediaRequest(peer=peer, media=InputMediaUploadedPhoto(file=await c.upload_file(str(cover)))))
    ph = up.photo
    cov = InputPhoto(id=ph.id, access_hash=ph.access_hash, file_reference=ph.file_reference)
    thumb = Path(tempfile.gettempdir()) / (f.stem + "-cover-thumb.jpg")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(cover), "-vf", "scale=320:-2", str(thumb)])
    meta = video_meta(f)
    media = InputMediaUploadedDocument(
        file=await c.upload_file(str(f), progress_callback=prog), mime_type="video/mp4",
        attributes=meta.get("attributes", []) + [DocumentAttributeFilename(f.name)],
        thumb=await c.upload_file(str(thumb)), video_cover=cov)
    return await c.send_message(chat, caption, file=media, reply_to=topic, schedule=when)


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="Файлы до 2 ГБ с твоего Telegram-аккаунта")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("login")
    p = sub.add_parser("chats")
    p.add_argument("q", nargs="?", default="")
    p = sub.add_parser("send")
    p.add_argument("chat")
    p.add_argument("files", nargs="+")
    p.add_argument("--caption", default="")
    p.add_argument("--video", action="store_true")
    p.add_argument("--topic", default="")
    p.add_argument("--cover", default="")
    p.add_argument("--at", default="")
    p = sub.add_parser("text")
    p.add_argument("chat")
    p.add_argument("text")
    p.add_argument("--topic", default="")
    p.add_argument("--at", default="")
    return ap.parse_args(argv)


async def run(a):
    c = client()
    if a.cmd == "login":
        await c.start()  # спросит номер, код и пароль 2FA в терминале
        me = await c.get_me()
        os.chmod(str(session_path()) + ".session", 0o600)
        print(f"Вход выполнен: {me.first_name}. Сессия: {session_path()}.session (никому не показывать).")
        await c.disconnect()
        return
    await c.connect()
    if not await c.is_user_authorized():
        sys.exit("Нет входа. Сначала: akyl tg-send login (в Терминале, сам).")
    when = datetime.datetime.strptime(a.at, "%Y-%m-%d %H:%M").astimezone() if getattr(a, "at", "") else None
    if a.cmd == "chats":
        async for d in c.iter_dialogs(limit=300):
            if a.q.lower() in (d.name or "").lower():
                print(d.name)
    elif a.cmd == "text":
        chat = await find_chat(c, a.chat, forum=bool(a.topic))
        topic = await find_topic(c, chat, a.topic) if a.topic else None
        await c.send_message(chat, a.text, reply_to=topic, schedule=when)
        print(f"{'Запланировано на ' + when.strftime('%d.%m %H:%M') if when else 'Отправлено'}: текст")
    else:
        files = [Path(f).expanduser() for f in a.files]
        for f in files:
            if not f.is_file():
                sys.exit(f"Нет файла: {f}")
            if f.stat().st_size > LIMIT:
                sys.exit(f"Больше 2 ГБ, Telegram не примет: {f.name}")
        chat = await find_chat(c, a.chat, forum=bool(a.topic))
        topic = await find_topic(c, chat, a.topic) if a.topic else None
        for i, f in enumerate(files):
            last = [-1]

            def prog(done, total, name=f.name):
                pct = int(done * 100 / max(1, total))
                if pct >= last[0] + 10:
                    last[0] = pct
                    print(f"  {name}: {pct}%", flush=True)

            cap = a.caption if i == 0 else ""
            if a.video and a.cover:
                m = await send_with_cover(c, chat, f, Path(a.cover).expanduser(), cap, topic, prog, when)
            else:
                extra = video_meta(f) if a.video else {}
                m = await c.send_file(chat, str(f), caption=cap, force_document=not a.video, supports_streaming=a.video,
                                      progress_callback=prog, reply_to=topic, schedule=when, **extra)
            if not when and getattr(chat, "id", None) and m is not None:
                un = getattr(chat, "username", None)
                print("Ссылка:", f"https://t.me/{un}/{m.id}" if un else
                      f"https://t.me/c/{chat.id}/{(str(topic) + '/') if topic else ''}{m.id}")
            print(f"{'Запланировано на ' + when.strftime('%d.%m %H:%M') if when else 'Отправлено'}: "
                  f"{f.name} ({f.stat().st_size / 1e6:.1f} МБ)")
    await c.disconnect()


def main():
    asyncio.run(run(parse_args()))


if __name__ == "__main__":
    main()
