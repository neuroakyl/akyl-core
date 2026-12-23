"""Слух для кыргызского и русского сразу: GigaAM Multilingual large CTC (Сбер, MIT), одна модель, язык не выбираем.

  POST /stt     тело — сырой звук f32le 16 кГц моно (его уже отрезал от шума server.py) → {"text", "ms"}
  GET  /health  → {"ok", "ready"}: ready — прогрев закончен, можно звать

Только процессор — 1,5–3,5 с на фразу; видеочип Mac (MPS) — около 0,3 с, но каждую НОВУЮ длину звука он сначала
компилирует (3–10 с). Поэтому звук дополняем тишиной до ступеньки (2, 4, 6 … 24 с) и прогреваем все ступеньки
при запуске (~1 мин в фоне); пока не прогрелось, server.py отвечает русским слухом.

Модель ~2,3 ГБ качается в ~/.cache/gigaam при первом запуске (с официального CDN Сбера, сверка md5).
Ставится отдельно: akyl sluh install --ky. Слушает только 127.0.0.1 (sluh.ky_port, по умолчанию 8793).
"""
from __future__ import annotations

import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from akyl import config  # noqa: E402

import gigaam  # noqa: E402
import numpy as np  # noqa: E402
import torch  # noqa: E402

PORT = int(config.get("sluh.ky_port", 8793))
SR = 16000
STEP = 2 * SR   # ступенька длины, отсчётов
MAX = 24 * SR   # длиннее — режем на куски (модель берёт до 25 с)


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


t0 = time.time()
DEV = "mps" if torch.backends.mps.is_available() else "cpu"
model = gigaam.load_model("multilingual_large_ctc", device=DEV)
lock = threading.Lock()
ready = False
log(f"модель загружена за {time.time() - t0:.1f} с на {DEV}")


@torch.inference_mode()
def recognize(audio: np.ndarray) -> str:
    parts = []
    for i in range(0, max(len(audio), 1), MAX):
        a = audio[i:i + MAX]
        if len(a) < SR * 0.2:
            continue
        n = len(a)
        step = min(MAX, ((n + STEP - 1) // STEP) * STEP)
        wav = torch.zeros(1, step, dtype=model._dtype)
        wav[0, :n] = torch.from_numpy(a)
        wav = wav.to(model._device)
        length = torch.full([1], n, device=model._device)
        enc, enc_len = model.forward(wav, length)
        parts.append(model._decode(enc, enc_len, length)[0][0])
    return " ".join(p.strip() for p in parts if p.strip())


def warmup():
    global ready
    t = time.time()
    for step in range(STEP, MAX + 1, STEP):
        with lock:
            recognize(np.random.default_rng(0).normal(0, 0.01, step - SR // 2).astype(np.float32))
    ready = True
    log(f"прогрет за {time.time() - t:.0f} с (ступеньки 2–24 с)")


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
            return self.reply(200, {"ok": True, "ready": ready})
        self.reply(404, {"error": "нет такого"})

    def do_POST(self):
        if self.path != "/stt":
            return self.reply(404, {"error": "нет такого"})
        try:
            n = int(self.headers.get("content-length") or 0)
            audio = np.frombuffer(self.rfile.read(n), dtype=np.float32).copy()
            t = time.time()
            with lock:
                text = recognize(audio)
            ms = round((time.time() - t) * 1000)
            log(f"слух ky/ru {ms} мс, звук {len(audio) / SR:.1f} с: {text[:80]}")
            self.reply(200, {"text": text, "ms": ms})
        except Exception as e:
            log("сбой:", repr(e)[:300])
            self.reply(500, {"error": str(e)[:200]})


if __name__ == "__main__":
    threading.Thread(target=warmup, daemon=True).start()
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
