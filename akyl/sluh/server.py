"""Слух: локальное распознавание речи на Mac, бесплатно, без облака. Голос никуда не уходит.

  POST /stt     тело — звук фразы (webm/ogg/wav/mp3 — что угодно, что читает ffmpeg) → {"text", "ms"}
  GET  /health  → {"ok": true}

Сначала детектор речи Silero VAD (MIT): шум, кашель, стук отсекаются за ~10 мс. Потом GigaAM v3 e2e RNN-T
(Сбер, MIT) — сильный русский; фраза 6 с — около 0,3 с на свободном Mac. Если поднят server_ky.py (кыргызский
и русский одной моделью, GigaAM Multilingual) и прогрелся — речь уходит туда; не поднят — отвечает русский v3.

Модели качаются с Hugging Face при первом запуске (onnx-asr): istupakov/gigaam-v3-onnx, onnx-community/silero-vad.
Слушает только 127.0.0.1 (порт sluh.port, по умолчанию 8791). Нужен ffmpeg (brew install ffmpeg).
Ставится отдельно: akyl sluh install. Запуск: akyl sluh server (или launchd: akyl launchd install sluh).
"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from akyl import config  # noqa: E402

import numpy as np  # noqa: E402
import onnx_asr  # noqa: E402

PORT = int(config.get("sluh.port", 8791))
KY = f"http://127.0.0.1:{int(config.get('sluh.ky_port', 8793))}"
SR = 16000


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


t0 = time.time()
asr = onnx_asr.load_model("gigaam-v3-e2e-rnnt", providers=["CPUExecutionProvider"])  # CoreML с GigaAM падает
vad = onnx_asr.load_vad("silero", providers=["CPUExecutionProvider"])
heard = asr.with_vad(vad)
lock = threading.Lock()
asr.recognize(np.zeros(SR, dtype=np.float32), sample_rate=SR)  # прогрев: первый вызов заметно медленнее
list(heard.recognize(np.zeros(SR, dtype=np.float32), sample_rate=SR))
log(f"готов за {time.time() - t0:.1f} с: детектор Silero VAD + GigaAM v3, порт {PORT}")

_ky = {"t": 0.0, "ready": False}


def ky_ready() -> bool:
    """Многоязычный слух поднят и прогрет? Спрашиваем не чаще раза в 5 с."""
    if time.time() - _ky["t"] > 5:
        _ky["t"] = time.time()
        try:
            with urllib.request.urlopen(KY + "/health", timeout=0.5) as r:
                _ky["ready"] = bool(json.load(r).get("ready"))
        except Exception:
            _ky["ready"] = False
    return _ky["ready"]


def ky_recognize(audio: np.ndarray) -> str | None:
    """Речь (без шума) → многоязычный слух. Не вышло — None, тогда русский v3."""
    with lock:
        segs = list(next(vad.segment_batch(audio[None, :], np.array([len(audio)], dtype=np.int64), SR)))
    if not segs:
        return ""
    pad = SR // 10  # 0,1 с по краям, чтобы не съесть первый и последний звук
    speech = np.concatenate([audio[max(0, a - pad):b + pad] for a, b in segs]).astype(np.float32)
    try:
        req = urllib.request.Request(KY + "/stt", data=speech.tobytes(), method="POST")
        with urllib.request.urlopen(req, timeout=8) as r:
            return str(json.load(r).get("text", "")).strip()
    except Exception as e:
        log("многоязычный слух не ответил:", repr(e)[:120], "— русский v3")
        _ky["t"] = 0.0
        return None


def decode16k(raw: bytes) -> np.ndarray:
    p = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", "pipe:0", "-f", "f32le", "-ac", "1", "-ar", str(SR), "pipe:1"],
                       input=raw, capture_output=True, timeout=30)
    return np.frombuffer(p.stdout, dtype=np.float32)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, body):
        b = json.dumps(body, ensure_ascii=False).encode()
        try:
            self.send_response(code)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        if self.path == "/health":
            return self.reply(200, {"ok": True})
        self.reply(404, {"error": "нет такого"})

    def do_POST(self):
        try:
            if self.path != "/stt":
                return self.reply(404, {"error": "нет такого"})
            n = int(self.headers.get("content-length") or 0)
            if n > 25 * 1024 * 1024:
                return self.reply(413, {"error": "слишком большое тело"})
            t = time.time()
            audio = decode16k(self.rfile.read(n))
            if len(audio) < SR * 0.25:
                return self.reply(200, {"text": "", "ms": 0})
            text = ky_recognize(audio) if ky_ready() else None
            who = "ky/ru"
            if text is None:
                who = "ru"
                with lock:
                    text = " ".join(s.text.strip() for s in heard.recognize(audio, sample_rate=SR)).strip()
            ms = round((time.time() - t) * 1000)
            log(f"слух {who} {ms} мс, звук {len(audio) / SR:.1f} с: {text[:80] or '— шум, речи нет'}")
            return self.reply(200, {"text": text, "ms": ms})
        except Exception as e:
            log("сбой:", self.path, repr(e)[:300])
            self.reply(500, {"error": str(e)[:200]})


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
