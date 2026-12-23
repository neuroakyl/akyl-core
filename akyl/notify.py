"""Уведомить хозяина: звук на Mac и сообщение в Telegram (текст, картинка, звук, видео или файл).

  akyl notify "Ролик готов" [--tag задача] [--file путь] [--no-mac] [--no-tg] [--silent] [--dry-run]

--tag      короткое имя задачи: сообщение уходит как «🎬 задача · текст», а в журнал исходящих
           (notify.outbox, по умолчанию ~/.akyl/data/outbox.jsonl) пишется id сообщения, тег и адрес чата Claude,
           из которого вызвали. По журналу пульт в Telegram понимает, какому чату отдать ответ.
--file     .jpg/.png — фото, .mp3/.m4a — аудио, .mp4/.mov — видео, остальное — документом.
           Видео больше notify.max_file_mb (бот принимает до 50 МБ) сжимается до превью через ffmpeg.
--silent   без звука и пуша. Тихо и само: тихие часы, `akyl quiet on N`, намаз (если плагин включён).
--dry-run  ничего не отправляет и не играет: печатает, что сделал бы. Для проверки настроек.

Ключ бота — TELEGRAM_BOT_TOKEN в ~/.akyl/.env. Куда слать — telegram.chat_id в config.yaml
(или TELEGRAM_CHAT_ID в .env). Как их получить — README.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import uuid
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from akyl import config, quiet  # noqa: E402

PHOTO = {".jpg", ".jpeg", ".png", ".webp"}
AUDIO = {".mp3": "audio/mpeg", ".m4a": "audio/mp4"}
VIDEO = {".mp4", ".mov", ".m4v"}


def chat_id() -> str:
    return str(config.get("telegram.chat_id", "") or config.secret("TELEGRAM_CHAT_ID", "")).strip()


def token() -> str:
    return config.secret("TELEGRAM_BOT_TOKEN", "").strip()


def outbox() -> Path:
    p = config.get("notify.outbox", "")
    return config.expand(p) if p else config.data_dir() / "outbox.jsonl"


def _mask(s: str) -> str:
    s = str(s)
    return ("…" + s[-3:]) if len(s) > 3 else ("задан" if s else "не задан")


def session_addr() -> str | None:
    """Адрес чата Claude Code, из которого вызван скрипт: первый предок с сокетом <sock_dir>/<pid>.sock."""
    if os.environ.get("AKYL_NO_ADDR"):
        return None
    sock_dir = Path(config.get("notify.sock_dir", "/tmp/cc-socks"))
    pid = os.getppid()
    for _ in range(64):
        if pid <= 1:
            break
        sock = sock_dir / f"{pid}.sock"
        if sock.exists():
            return f"uds:{sock}"
        out = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
        pid = int(out or 1)
    return None


def remember(res: dict, tag: str | None):
    if not (tag and res.get("ok")):
        return
    p = outbox()
    p.parent.mkdir(parents=True, exist_ok=True)
    rec = {"id": res["result"]["message_id"], "tag": tag, "addr": session_addr(),
           "ts": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _kind(f: Path):
    suf = f.suffix.lower()
    if suf in PHOTO:
        return "photo", "sendPhoto", "image/jpeg"
    if suf in AUDIO:
        return "audio", "sendAudio", AUDIO[suf]
    if suf in VIDEO:
        return "video", "sendVideo", "video/mp4"
    return "document", "sendDocument", "application/octet-stream"


def preview(f: Path, limit_mb: float) -> Path:
    """Сжатая копия видео под лимит бота (2 прохода, по размеру). Нет ffmpeg — ошибка с подсказкой."""
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise RuntimeError(f"{f.name} больше {limit_mb:.0f} МБ, а ffmpeg нет: brew install ffmpeg или akyl tg-send")
    out = config.data_dir() / "preview" / (f.stem + "-preview.mp4")
    out.parent.mkdir(parents=True, exist_ok=True)
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(f)],
                               capture_output=True, text=True).stdout.strip() or 60)
    target = limit_mb * 0.9 * 1024 * 1024
    vk = max(300, int(target * 8 / dur / 1000) - 128)
    log = out.parent / ".2pass"
    base = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(f), "-vf", "scale=-2:'min(720,ih)'", "-c:v", "libx264",
            "-b:v", f"{vk}k", "-preset", "medium", "-passlogfile", str(log)]
    subprocess.run(base + ["-pass", "1", "-an", "-f", "mp4", "/dev/null"], check=True)
    subprocess.run(base + ["-pass", "2", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(out)], check=True)
    for x in out.parent.glob(".2pass*"):
        x.unlink()
    return out


def _post(url: str, data: bytes, ctype: str, timeout: int) -> dict:
    req = urllib.request.Request(url, data=data, headers={"Content-Type": ctype})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            return json.load(e)
        except Exception:
            return {"ok": False, "description": f"HTTP {e.code}"}


def tg_send(text: str, file=None, tag=None, silent: bool = False, dry_run: bool = False) -> bool:
    if tag:
        text = str(config.get("notify.tag_format", "🎬 {tag} · {text}")).format(tag=tag, text=text)
    tok, chat = token(), chat_id()
    f = Path(file).expanduser() if file else None
    if dry_run:
        method = _kind(f)[1] if f else "sendMessage"
        print(f"[dry-run] telegram {method} → chat_id {_mask(chat)}, ключ бота: {'есть' if tok else 'НЕТ'}"
              f", без звука: {'да' if silent else 'нет'}")
        print(f"[dry-run] текст: {text}")
        if f:
            print(f"[dry-run] файл: {f} ({f.stat().st_size / 1e6:.1f} МБ)" if f.exists() else f"[dry-run] файла нет: {f}")
        if tag:
            print(f"[dry-run] журнал исходящих: {outbox()} (тег «{tag}»)")
        return bool(tok and chat)
    if not tok or not chat:
        print("✗ Telegram не настроен: нужен TELEGRAM_BOT_TOKEN в ~/.akyl/.env и telegram.chat_id в config.yaml",
              file=sys.stderr)
        return False
    api = f"https://api.telegram.org/bot{tok}/"
    if not f:
        body = {"chat_id": chat, "text": text}
        if silent:
            body["disable_notification"] = True
        res = _post(api + "sendMessage", json.dumps(body).encode(), "application/json", 60)
    else:
        if not f.is_file():
            print(f"✗ нет файла: {f}", file=sys.stderr)
            return False
        limit = float(config.get("notify.max_file_mb", 48))
        if f.stat().st_size > limit * 1024 * 1024:
            if f.suffix.lower() not in VIDEO:
                print(f"✗ {f.name} больше {limit:.0f} МБ: бот не примет. Большие файлы — akyl tg-send (до 2 ГБ)",
                      file=sys.stderr)
                return False
            f, text = preview(f, limit), text + "\n(превью, сжато)"
        field, method, ctype = _kind(f)
        b = uuid.uuid4().hex
        fields = [("chat_id", chat), ("caption", text[:1024])]
        if field == "video":
            fields.append(("supports_streaming", "true"))
        if silent:
            fields.append(("disable_notification", "true"))
        parts = [f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode() for k, v in fields]
        parts.append(f"--{b}\r\nContent-Disposition: form-data; name=\"{field}\"; filename=\"{f.name}\"\r\n"
                     f"Content-Type: {ctype}\r\n\r\n".encode())
        body = b"".join(parts) + f.read_bytes() + f"\r\n--{b}--\r\n".encode()
        res = _post(api + method, body, f"multipart/form-data; boundary={b}", 300)
    if not res.get("ok"):
        print(f"✗ Telegram ответил: {res.get('description', res)}", file=sys.stderr)
        return False
    remember(res, tag)
    return True


def mac_sound(dry_run: bool = False):
    snd = str(config.get("notify.sound", ""))
    n = int(config.get("notify.repeat", 2) or 0)
    if not snd or n <= 0:
        return
    if dry_run:
        print(f"[dry-run] mac: звук {snd} ×{n}")
        return
    if sys.platform != "darwin" or not Path(snd).exists():
        return
    cmd = "; ".join(["afplay " + _sh(snd)] * n)
    subprocess.Popen(["/bin/sh", "-c", cmd], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _sh(s: str) -> str:
    return "'" + s.replace("'", "'\"'\"'") + "'"


def send(text: str, file=None, tag=None, mac: bool = True, tg: bool = True, silent: bool = False,
         dry_run: bool = False) -> bool:
    """Отправить уведомление. True — Telegram принял (или Telegram не просили)."""
    why = None if silent else quiet.reason()
    silent = silent or bool(why)
    if dry_run and why:
        print(f"[dry-run] тихо: {why}")
    if mac and not silent:
        mac_sound(dry_run)
    elif mac and dry_run:
        print("[dry-run] mac: без звука")
    return tg_send(text, file, tag, silent=silent, dry_run=dry_run) if tg else True


def main():
    ap = argparse.ArgumentParser(description="Уведомление: звук на Mac + Telegram")
    ap.add_argument("text")
    ap.add_argument("--file")
    ap.add_argument("--tag")
    ap.add_argument("--no-mac", action="store_true")
    ap.add_argument("--no-tg", action="store_true")
    ap.add_argument("--silent", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    ok = send(a.text, a.file, a.tag, mac=not a.no_mac, tg=not a.no_tg, silent=a.silent, dry_run=a.dry_run)
    if not a.no_tg:
        if a.dry_run:
            print("telegram:", "настроен, ушло бы" if ok else "не настроен (нужны TELEGRAM_BOT_TOKEN и telegram.chat_id)")
        else:
            print("telegram:", "отправлено" if ok else "не ушло")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
