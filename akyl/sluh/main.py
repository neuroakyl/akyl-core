"""Слух — локальное распознавание речи (русский; с --ky ещё кыргызский). Ставится отдельно, по желанию.

  akyl sluh install          русский слух: Python 3.13 в ~/.akyl/sluh/venv + onnx-asr (модели ~0,5 ГБ при первом запуске)
  akyl sluh install --ky     плюс кыргызский: torch + GigaAM (модель ~2,3 ГБ, всего ~3 ГБ). Лучше по Wi-Fi
  akyl sluh status           что стоит и что запущено
  akyl sluh server           запустить русский слух (127.0.0.1:8791) в этом окне
  akyl sluh server-ky        запустить кыргызско-русский слух (127.0.0.1:8793)
  akyl sluh text <файл>      расшифровать файл через запущенный слух и напечатать текст

Автозапуск: akyl launchd install sluh (и sluh-ky). Нужен ffmpeg: brew install ffmpeg.
Python 3.13 ставит uv (Astral, MIT) в ~/.akyl/sluh — системный Python и Homebrew не трогаем.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from akyl import config  # noqa: E402

HERE = Path(__file__).resolve().parent
GIGAAM = "gigaam @ https://github.com/salute-developers/GigaAM/archive/7447938d791c4f3e643386ee22c33777004293a5.zip"
RU_PKGS = ["onnx-asr[cpu,hub]>=0.7", "numpy"]
KY_PKGS = ["torch==2.9.1", "torchaudio==2.9.1", GIGAAM]


def base() -> Path:
    return config.home() / "sluh"


def py() -> Path:
    return base() / "venv" / "bin" / "python"


def run(cmd, what):
    print(f"… {what}", flush=True)
    r = subprocess.run([str(c) for c in cmd])
    if r.returncode != 0:
        sys.exit(f"✗ не вышло: {what}. Проверь интернет и запусти ещё раз — уже скачанное не качается заново.")


def uv() -> str:
    u = shutil.which("uv")
    if u:
        return u
    inst = base() / "uv-pkg"
    u = inst / "bin" / "uv"
    if not u.exists():
        run([sys.executable, "-m", "pip", "install", "-q", "--disable-pip-version-check", "--target", inst, "uv"],
            "установщик uv")
    return str(u)


def install(ky: bool):
    base().mkdir(parents=True, exist_ok=True)
    if not shutil.which("ffmpeg"):
        print("! нет ffmpeg — слух без него не читает звук: brew install ffmpeg")
    if not py().exists():
        run([uv(), "venv", "-q", "--python", "3.13", base() / "venv"], "Python 3.13 в отдельной папке")
    run([uv(), "pip", "install", "-q", "--python", py(), *RU_PKGS], "русский слух (onnx-asr)")
    if ky:
        run([uv(), "pip", "install", "-q", "--python", py(), *KY_PKGS], "кыргызский слух (torch + GigaAM, ~1 ГБ)")
        run([py(), "-c", "import gigaam; gigaam.load_model('multilingual_large_ctc', device='cpu')"],
            "модель GigaAM Multilingual, ~2,3 ГБ")
    run([py(), "-c", "import onnx_asr; onnx_asr.load_model('gigaam-v3-e2e-rnnt'); onnx_asr.load_vad('silero')"],
        "модели русского слуха и детектора речи")
    print("✓ слух поставлен. Запуск: akyl sluh server" + (" и akyl sluh server-ky" if ky else "")
          + ". Автозапуск: akyl launchd install sluh" + (" && akyl launchd install sluh-ky" if ky else ""))


def health(port: int):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as r:
            return json.load(r)
    except Exception:
        return None


def status():
    print("окружение:", "есть" if py().exists() else "нет (akyl sluh install)")
    ru, ky = int(config.get("sluh.port", 8791)), int(config.get("sluh.ky_port", 8793))
    print(f"русский слух :{ru}:", "работает" if health(ru) else "не запущен")
    h = health(ky)
    print(f"ky/ru слух  :{ky}:", ("прогрет" if h.get("ready") else "греется") if h else "не запущен")


def serve(script: str):
    if not py().exists():
        sys.exit("слух не поставлен: akyl sluh install")
    env = {**os.environ, "AKYL_HOME": str(config.home())}
    os.execve(str(py()), [str(py()), str(HERE / script)], env)


def text(path: str):
    port = int(config.get("sluh.port", 8791))
    data = Path(path).expanduser().read_bytes()
    req = urllib.request.Request(f"http://127.0.0.1:{port}/stt", data=data, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            print(json.load(r).get("text", ""))
    except Exception as e:
        sys.exit(f"слух не ответил ({e}). Запусти: akyl sluh server")


def main():
    a = sys.argv[1:]
    if not a:
        print(__doc__)
    elif a[0] == "install":
        install("--ky" in a)
    elif a[0] == "status":
        status()
    elif a[0] == "server":
        serve("server.py")
    elif a[0] == "server-ky":
        serve("server_ky.py")
    elif a[0] == "text" and len(a) > 1:
        text(a[1])
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
